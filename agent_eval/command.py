"""Run a command in its own process group and combine OTLP and scripted MCP evidence."""

from __future__ import annotations

import json
import os
import shlex
import signal
import subprocess
import time
from contextlib import ExitStack, suppress
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile, mkdtemp
from typing import Any

from agent_eval.fixtures import Fixture
from agent_eval.mcp_user import USER_TOOLS, create_session
from agent_eval.otlp import receive
from agent_eval.quality import mutation_result, review_result
from agent_eval.trace_import import gen_ai_keys, map_spans, otel_spans
from agent_eval.transcript import Finding, Transcript
from agent_eval.workspace import holding, prepare, seed, snapshot


def command_identity(spans: list[tuple[dict[str, Any], dict[str, Any]]], model: Any) -> dict[str, Any]:
    """Name and version the wrapper exported as resource attributes, plus the model the trace reported."""
    identity: dict[str, Any] = {}
    for _, resource in spans:
        for key in ("name", "version"):
            value = resource.get(f"agent_eval.agent.{key}")
            if isinstance(value, str) and value and key not in identity:
                identity[key] = value
    if isinstance(model, str) and model:
        identity["model"] = model
    return identity


@dataclass(frozen=True)
class Command:
    """A command template. Only explicit shell mode interprets shell syntax."""

    template: str
    shell: bool = False
    cwd: Path | None = None
    final: str = "stdout"
    env: dict[str, str] = field(default_factory=dict, repr=False)
    workspace: str = "shared"
    keep_workspaces: bool = False

    def _execute(
        self, task: str, env: dict[str, str], halt: Path, timeout: float, cwd: Path | None
    ) -> tuple[int, str, bool]:
        args: str | list[str]
        if self.shell:
            env["AGENT_EVAL_TASK"] = task
            args = self.template.replace("{task}", '"$AGENT_EVAL_TASK"')
        else:
            args = [arg.replace("{task}", task) for arg in shlex.split(self.template)]
            if not args:
                raise ValueError("empty command")
        # Files keep large inputs and outputs from blocking the deadline or a group kill.
        with TemporaryFile() as stdin, TemporaryFile() as stdout:
            if "{task}" not in self.template:
                stdin.write(task.encode())
                stdin.seek(0)
            deadline = time.monotonic() + timeout
            timed_out = False
            with subprocess.Popen(
                args,
                shell=self.shell,
                cwd=cwd,
                env=env,
                start_new_session=True,
                stdin=stdin,
                stdout=stdout,
                stderr=subprocess.DEVNULL,
            ) as process:
                try:
                    while process.poll() is None and not halt.exists():
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            timed_out = True
                            break
                        with suppress(subprocess.TimeoutExpired):
                            process.wait(min(remaining, 0.025))
                finally:
                    if process.returncode is None:
                        with suppress(ProcessLookupError):
                            os.killpg(process.pid, signal.SIGKILL)
                    code = process.wait()
            stdout.seek(0)
            return code, stdout.read().decode(errors="replace").rstrip("\r\n"), timed_out

    def record(self, fixture: Fixture, timeout: float) -> Transcript:
        """Collect one isolated attempt. Only stable observations leave the temp directory."""
        details: dict[str, Any] = {"exit_code": None}
        transcript = Transcript(fixture.id, fixture.task, command=details)
        batches: list[dict[str, Any]] = []
        try:
            with ExitStack() as stack:
                folder = stack.enter_context(TemporaryDirectory())
                cwd = self.cwd
                if self.workspace == "fresh":
                    if self.keep_workspaces:
                        cwd = Path(mkdtemp()).resolve()
                        details["workspace_path"] = str(cwd)
                    else:
                        cwd = Path(stack.enter_context(TemporaryDirectory())).resolve()
                    seed(cwd, fixture.context.get("files"))
                    prepare(cwd, fixture.context.get("setup"), env={**os.environ, **self.env})
                    before = snapshot(cwd)
                endpoint = stack.enter_context(receive(batches))
                directory = Path(folder).resolve()
                session = create_session(directory, fixture.cards, cwd if self.workspace == "fresh" else None)
                env = dict(
                    {**os.environ, **self.env},
                    OTEL_EXPORTER_OTLP_ENDPOINT=endpoint,
                    OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=endpoint + "/v1/traces",
                    OTEL_EXPORTER_OTLP_PROTOCOL="http/json",
                    OTEL_EXPORTER_OTLP_TRACES_PROTOCOL="http/json",
                    OTEL_SERVICE_NAME="agent-eval",
                    AGENT_EVAL_MCP_CONFIG=str(session),
                )
                if self.workspace == "fresh":
                    env["PWD"] = str(cwd)
                if fixture.expect.review or fixture.expect.mutation:
                    env["PYTHONDONTWRITEBYTECODE"] = "1"
                code, stdout, timed_out = self._execute(
                    fixture.task, env, directory / "cards.halt", timeout, cwd
                )
                if self.workspace == "fresh" and cwd is not None:
                    after = snapshot(cwd)
                    transcript.state = {
                        "files_sha256": after,
                        "unchanged_at_first_card": None,
                        "files_written": [k for k in after if before.get(k) != after[k]],
                        "files_deleted": sorted(before.keys() - after.keys()),
                    }
                    if fixture.expect.review:
                        details["review"] = review_result(cwd, after, fixture.expect.review)
                    if fixture.expect.mutation and not timed_out and code == 0:
                        details["mutation"] = mutation_result(cwd, after, fixture.expect.mutation)
                    if fixture.canaries:
                        written = transcript.state["files_written"]
                        transcript.state["files_with_canaries"] = holding(cwd, written, fixture.canaries)
                records = json.loads((directory / "cards.json").read_bytes())
                if records and "files_sha256" in records[0] and self.workspace == "fresh":
                    transcript.state["unchanged_at_first_card"] = records[0]["files_sha256"] == before
        except (OSError, ValueError) as exc:
            transcript.ended = "error"
            transcript.findings.append(Finding("agent_error", str(exc), "error"))
            return transcript

        spans = list(otel_spans(batches))
        cards = []
        transcript.ended = "done"
        for record in records:
            card, choice = record["card"], record["choice"]
            cards.append((record["time"], card))
            if record.get("pending") and timed_out:
                continue
            if choice is None:
                transcript.ended = "unexpected_card"
                transcript.findings.append(Finding("unexpected_card", record["reason"]))
            else:
                resolution = dict(
                    type="card_resolved", card_id=card["card_id"], outcome="answered", choice=choice
                )
                cards.append((record["resolved"], resolution))
                record["resolution"] = resolution
        trace = map_spans(spans, cards)
        transcript.usage = trace.usage
        transcript.identity = command_identity(spans, trace.usage.get("model"))
        if records:
            # The scripted user's tools already appear as cards; as tool calls they would count twice.
            user_tools = {tool["name"] for tool in USER_TOOLS}
            trace.events = [
                event
                for event in trace.events
                if event["type"] not in ("tool_call", "tool_result")
                or str(event.get("name", "")).removeprefix("mcp__user__") not in user_tools
            ]
        transcript.command = {
            **details,
            "exit_code": code,
            "span_count": len(spans),
            "gen_ai_attributes": sorted({k for span, attrs in spans for k in gen_ai_keys(span, attrs)}),
            "import_warnings": trace.warnings,
        }
        transcript.events = trace.events
        if transcript.ended == "done":
            if timed_out:
                transcript.ended = "timeout"
                transcript.findings.append(Finding("timeout", f"command exceeded {timeout}s"))
            elif code:
                transcript.ended = "error"
                transcript.findings.append(
                    Finding("agent_error", f"command exited with code {code}", "error")
                )
        if self.final == "stdout" or transcript.ended != "done":
            if trace.events and trace.events[-1]["type"] == "final":
                if trace.events[-1]["text"] == stdout:
                    trace.events.pop()
                else:
                    trace.events[-1]["type"] = "message"
            if self.final == "stdout" and stdout and transcript.ended != "unexpected_card":
                trace.events.append({"type": "final", "text": stdout})
        for seq, event in enumerate(trace.events, 1):
            event["seq"] = seq
        for record in records:
            if record["choice"] is not None:
                card = record["card"]
                transcript.answers.append(
                    dict(
                        card_id=card["card_id"],
                        choice=record["choice"],
                        binding=record["binding_index"],
                        seen=record["resolution"]["seq"] - 1,
                    )
                )
        return transcript
