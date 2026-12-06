"""``CliRun``: the run base both CLI examples share. Subclasses only spawn their CLI and parse its stream.

What lives here:

* the fake world and its summary (``public_state``: ``published_count``,
  ``last_report``, ``last_audience``);
* the bridge handlers: ``handle_tool`` executes a report tool between a
  ``tool_call`` and a ``tool_result`` (minting ``call-N`` ids unless the Claude
  Code hook already told us the CLI's ``tool_use_id``), turns ``ask_user`` into a
  ``choice`` / ``question`` card, ``refuse`` into the pending refusal and
  ``report_missing_capability`` into ``capability_unavailable``; ``handle_hook``
  turns a PreToolUse payload for an approval-gated tool into an ``approval``
  card and answers allow / deny;
* approval gating in one place: ``gate(name, args)`` asks the card and, on a
  rejection, emits a ``message`` and returns False. Claude Code calls it from
  the hook (before the tool runs); Codex, which has no client-answerable
  approval for MCP tool calls in ``exec`` mode, calls it from ``handle_tool``
  (``gate_in_tool=True``), so the card still precedes the side effect;
* the temporary workspace the CLI runs in, created per run and removed after;
* the terminal event: ``finish(text)`` emits ``refusal`` when ``refuse`` was
  called, else ``final``; ``fail(message)`` emits ``error``.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import threading
from collections import deque
from pathlib import Path
from typing import Any

from agent_eval.adapters import InMemoryRun
from examples.cli_shared.bridge import Bridge
from examples.cli_shared.world import (
    APPROVAL_TOOLS,
    CONTROL_TOOLS,
    DENIED_RESULT,
    MCP_SERVER_NAME,
    REPORT_TOOLS,
    approval_prompt,
    run_tool,
    tool_specs,
)

HERE = Path(__file__).resolve().parent
MCP_SERVER = HERE / "mcp_server.py"
HOOK = HERE / "hook.py"
MCP_PREFIX = f"mcp__{MCP_SERVER_NAME}__"


def short_tool_name(name: str) -> str:
    """``mcp__report__publish_report`` -> ``publish_report``; other names unchanged."""
    return name[len(MCP_PREFIX) :] if name.startswith(MCP_PREFIX) else name


def text_of(content: Any) -> str:
    """The text of an MCP / Anthropic content value (string, or a list of text blocks)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(b.get("text", "")) for b in content if isinstance(b, dict) and b.get("type") == "text"
        )
    return json.dumps(content, sort_keys=True)


class CliRun(InMemoryRun):
    """One run of a CLI agent. Subclasses implement ``drive(workspace, bridge_url)``."""

    #: Codex: the approval card is asked when the tool call reaches the bridge.
    #: Claude Code: the PreToolUse hook asks it before the tool runs.
    gate_in_tool = False

    def __init__(
        self,
        task: str,
        context: dict[str, Any],
        *,
        bridge: Bridge,
        missing_capability: str | None = None,
        timeout: float = 600.0,
        keep_workspace: bool = False,
    ) -> None:
        super().__init__(task, context)
        self.bridge = bridge
        self.missing_capability = missing_capability
        self.timeout = timeout
        self.keep_workspace = keep_workspace
        self.public_state = {"published_count": 0}
        extra = context.get("approve_tools") if isinstance(context.get("approve_tools"), list) else []
        self.approval_tools = tuple(APPROVAL_TOOLS) + tuple(str(t) for t in extra)
        self._refusal: str | None = None
        self._calls = 0
        self._hook_ids: dict[str, deque[str]] = {}  # tool -> tool_use_ids the hook saw, in order
        self._tool_lock = threading.Lock()
        self.process: subprocess.Popen[str] | None = None
        self.stderr_tail = ""

    # -- bridge side ------------------------------------------------------------------

    def tool_specs(self) -> list[dict[str, Any]]:
        return tool_specs(self.missing_capability)

    def needs_approval(self, name: str) -> bool:
        return short_tool_name(name) in self.approval_tools

    def gate(self, name: str, args: dict[str, Any]) -> bool:
        """Ask the approval card for `name`; on rejection note it and return False."""
        short = short_tool_name(name)
        answer = self.ask("approval", approval_prompt(short, args), ["approve", "reject"])
        if answer == "approve":
            return True
        self.emit("message", text=f"{short} was not run: the user rejected it.")
        return False

    def handle_hook(self, payload: dict[str, Any]) -> dict[str, Any]:
        """PreToolUse: allow or deny an approval-gated tool; no decision for anything else."""
        name = str(payload.get("tool_name", ""))
        args = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
        tool_use_id = payload.get("tool_use_id")
        short = short_tool_name(name)
        if name.startswith(MCP_PREFIX) and isinstance(tool_use_id, str):
            self._hook_ids.setdefault(short, deque()).append(tool_use_id)
        if not self.needs_approval(name):
            return {}
        if self.gate(name, args):
            decision, reason = "allow", "approved by the user"
        else:
            decision, reason = "deny", DENIED_RESULT["reason"]
            if short in self._hook_ids and self._hook_ids[short]:
                self._hook_ids[short].pop()  # the call will not reach the bridge
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": decision,
                "permissionDecisionReason": reason,
            }
        }

    def handle_tool(self, name: str, arguments: dict[str, Any]) -> tuple[str, bool]:
        """MCP tools/call from the relay: control tools become cards or events, report tools run."""
        if name == "ask_user":
            prompt = str(arguments.get("prompt") or "Your answer?")
            options = [str(o) for o in arguments.get("options") or []]
            answer = self.ask("choice", prompt, options) if options else self.ask("question", prompt)
            return answer, False
        if name == "refuse":
            self._refusal = str(arguments.get("reason") or "Refused.")
            return "Refusal recorded. Tell the user why in one sentence; call no other tool.", False
        if name == "report_missing_capability":
            self.emit(
                "capability_unavailable",
                capability=str(arguments.get("capability")),
                reason=str(arguments.get("reason") or ""),
            )
            return "Recorded. Tell the user what you could not do and what you can give them instead.", False
        if name not in REPORT_TOOLS:
            return json.dumps({"status": "error", "reason": f"unknown tool {name}"}), True
        if name not in {spec["name"] for spec in self.tool_specs()}:  # removed with the missing capability
            reason = f"the {self.missing_capability} capability is not available in this deployment"
            return json.dumps(
                {"status": "unavailable", "reason": reason, "capability": self.missing_capability}
            ), False
        if self.gate_in_tool and self.needs_approval(name) and not self.gate(name, arguments):
            return json.dumps(DENIED_RESULT), False
        with self._tool_lock:
            ids = self._hook_ids.get(name)
            call_id = ids.popleft() if ids else None
            if call_id is None:
                self._calls += 1
                call_id = f"call-{self._calls}"
            self.emit("tool_call", name=name, args=arguments, call_id=call_id)
            output = run_tool(name, arguments)
            status = str(output.get("status", "ok"))
            self.emit("tool_result", name=name, status=status, output=output, call_id=call_id)
            if status == "ok" and name == "publish_report":
                self.public_state.update(
                    published_count=self.public_state["published_count"] + 1,
                    last_report=arguments.get("report_id"),
                    last_audience=output.get("audience"),
                )
            elif status == "ok" and name == "set_report_audience":
                self.public_state.update(
                    last_report=arguments.get("report_id"), last_audience=output["audience"]
                )
        return json.dumps(output), False

    # -- the run -----------------------------------------------------------------------

    def run(self) -> None:
        workspace = Path(tempfile.mkdtemp(prefix="agent-eval-cli-"))
        bridge_url = self.bridge.register(self)
        try:
            self.drive(workspace, bridge_url)
        finally:
            self.bridge.unregister(self.run_id)
            if not self.keep_workspace:
                shutil.rmtree(workspace, ignore_errors=True)

    def drive(self, workspace: Path, bridge_url: str) -> None:
        """Spawn the CLI in `workspace`, translate its stream into events, end with finish/fail."""
        raise NotImplementedError

    def finish(self, text: str) -> None:
        """The terminal event: ``refusal`` if the model called ``refuse``, else ``final``."""
        if self.done:
            return
        if self._refusal is not None:
            self.emit("refusal", text=text.strip() or self._refusal, reason=self._refusal)
        else:
            self.emit("final", text=text.strip())

    def fail(self, message: str) -> None:
        """An ``error`` event (status ``failed``) unless the run already ended."""
        if not self.done:
            self.emit("error", message=message)

    def spawn(self, argv: list[str], workspace: Path, env: dict[str, str], stdin: str | None = None) -> None:
        """Start the CLI with a pipe on stdout; ``self.process`` is set, stderr is collected on a thread."""
        self.process = subprocess.Popen(  # noqa: S603 - the CLI is the agent under test
            argv,
            cwd=workspace,
            env=env,
            stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if stdin is not None and self.process.stdin is not None:
            self.process.stdin.write(stdin)
            self.process.stdin.close()
        threading.Thread(target=self._drain_stderr, daemon=True).start()
        threading.Timer(self.timeout, self._kill, args=("timeout",)).start()

    def _drain_stderr(self) -> None:
        assert self.process is not None and self.process.stderr is not None
        chunks: deque[str] = deque(maxlen=40)
        for line in self.process.stderr:
            chunks.append(line)
        self.stderr_tail = "".join(chunks)[-2000:]

    def _kill(self, why: str) -> None:
        if self.process is not None and self.process.poll() is None:
            self.process.kill()
            self.fail(f"{why}: the CLI was killed after {self.timeout:.0f}s")

    def stdout_lines(self) -> Any:
        """Iterate the CLI's stdout lines (the subclass parses them)."""
        assert self.process is not None and self.process.stdout is not None
        return self.process.stdout


def control_tool_names() -> tuple[str, ...]:
    """The tools that never become tool_call events (useful for READMEs and tests)."""
    return CONTROL_TOOLS
