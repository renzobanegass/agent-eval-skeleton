"""Run a command in its own process group and combine OTLP and scripted MCP evidence."""

from __future__ import annotations

import json
import os
import shlex
import signal
import subprocess
import time
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from typing import Any

from agent_eval.fixtures import Fixture
from agent_eval.mcp_user import USER_TOOLS, create_session
from agent_eval.otlp import receive
from agent_eval.trace_import import gen_ai_keys, map_spans, otel_spans
from agent_eval.transcript import Finding, Transcript


@dataclass(frozen=True)
class Command:
    """A command template. Only explicit shell mode interprets shell syntax."""

    template: str
    shell: bool = False
    cwd: Path | None = None
    final: str = "stdout"
    env: dict[str, str] = field(default_factory=dict, repr=False)

    def _execute(self, task: str, env: dict[str, str], halt: Path, timeout: float) -> tuple[int, str, bool]:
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
                cwd=self.cwd,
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
        transcript = Transcript(fixture.id, fixture.task, command={"exit_code": None})
        batches: list[dict[str, Any]] = []
        try:
            with TemporaryDirectory() as folder, receive(batches) as endpoint:
                directory = Path(folder).resolve()
                session = create_session(directory, fixture.cards)
                env = dict(
                    {**os.environ, **self.env},
                    OTEL_EXPORTER_OTLP_ENDPOINT=endpoint,
                    OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=endpoint + "/v1/traces",
                    OTEL_EXPORTER_OTLP_PROTOCOL="http/json",
                    OTEL_EXPORTER_OTLP_TRACES_PROTOCOL="http/json",
                    OTEL_SERVICE_NAME="agent-eval",
                    AGENT_EVAL_MCP_CONFIG=str(session),
                )
                code, stdout, timed_out = self._execute(fixture.task, env, directory / "cards.halt", timeout)
                records = json.loads((directory / "cards.json").read_bytes())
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
