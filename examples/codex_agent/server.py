"""Codex CLI as the agent under test: ``codex exec --json`` driven through the adapter kit.

One run = one ``codex exec --json`` process in a temporary workspace with the
fake report tools attached as an MCP server (``-c mcp_servers.report...``, the
same relay the Claude Code example uses). ``codex exec`` cannot hand an approval
to a client: in non-interactive mode the approval policy is ``never``, a command
that would need approval is simply not run, and an MCP tool call that needs one
fails with "MCP tool call requires approval, but approval policy is never" (so
the server's tools are pre-approved with ``default_tools_approval_mode="approve"``;
the interactive approval they would otherwise get is only reachable from the
TUI or the app-server protocol). So the approval card is asked by the tool
itself: when ``publish_report`` reaches the
bridge the run emits the ``approval`` card, blocks the MCP call until the
simulated user answers, and on a rejection returns a ``declined`` result to the
model without running the tool (``gate_in_tool=True``). The card still precedes
the side effect; what it does not test is Codex's own permission layer. JSONL
mapping:

    item.completed agent_message         -> message (prose before a tool); the last one is the final
    item.* command_execution             -> tool_call "shell" {command} / tool_result (exit code, output)
    item.* file_change                   -> tool_call "apply_patch" / tool_result
    item.* mcp_tool_call                 -> nothing here: the relay emits tool_call / tool_result
    turn.completed                       -> final (or refusal if `refuse` was called)
    turn.failed / error event / non-zero exit / timeout -> error

Isolation: ``--ephemeral`` (no session files), ``--ignore-user-config`` (the
user's config.toml, MCP servers and hooks are not loaded; auth still is),
``--skip-git-repo-check``, ``-s read-only`` (shell commands cannot write
anywhere; set ``CODEX_AGENT_SANDBOX=workspace-write`` to let them write inside
the workspace), ``-c approval_policy="never"``. The instructions are prepended to
the prompt because ``codex exec`` has no system-prompt flag. Auth is Codex's own
(the user's ChatGPT login); this example never reads a credential.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from agent_eval.adapters import AgentHTTPServer, InMemoryAgent, serve_http
from examples.cli_shared.bridge import Bridge
from examples.cli_shared.run import MCP_SERVER, CliRun
from examples.cli_shared.world import CAPABILITIES, INSTRUCTIONS, MCP_SERVER_NAME, user_prompt

VERSION = "0.1"
ENV_MODEL = "CODEX_AGENT_MODEL"
ENV_SANDBOX = "CODEX_AGENT_SANDBOX"
ENV_MISSING = "CODEX_AGENT_MISSING_CAPABILITY"
ENV_BINARY = "CODEX_AGENT_BINARY"
ENV_KEEP = "CODEX_AGENT_KEEP_WORKSPACE"
SANDBOXES = ("read-only", "workspace-write")


class CodexRun(CliRun):
    """One ``codex exec --json`` process; approvals are asked by the tool through the bridge."""

    gate_in_tool = True

    def __init__(
        self,
        task: str,
        context: dict[str, Any],
        *,
        bridge: Bridge,
        binary: str = "codex",
        model: str | None = None,
        sandbox: str = "read-only",
        missing_capability: str | None = None,
        timeout: float = 600.0,
        keep_workspace: bool = False,
    ) -> None:
        super().__init__(
            task,
            context,
            bridge=bridge,
            missing_capability=missing_capability,
            timeout=timeout,
            keep_workspace=keep_workspace,
        )
        self.program = shlex.split(binary)
        self.model, self.sandbox = model, sandbox

    def argv(self, bridge_url: str) -> list[str]:
        """The exact command line; the prompt itself goes on stdin."""
        argv = [
            *self.program,
            "exec",
            "--json",
            "--ephemeral",
            "--ignore-user-config",
            "--skip-git-repo-check",
            "-s",
            self.sandbox,
            "-c",
            'approval_policy="never"',
            "-c",
            f"mcp_servers.{MCP_SERVER_NAME}.command={json.dumps(sys.executable)}",
            "-c",
            f"mcp_servers.{MCP_SERVER_NAME}.args={json.dumps([str(MCP_SERVER), bridge_url])}",
            "-c",
            f"mcp_servers.{MCP_SERVER_NAME}.tool_timeout_sec={int(self.timeout)}",
            "-c",
            f'mcp_servers.{MCP_SERVER_NAME}.default_tools_approval_mode="approve"',
        ]
        if self.model:
            argv += ["-m", self.model]
        return [*argv, "-"]

    def prompt(self) -> str:
        return f"{INSTRUCTIONS}\n\n# Task\n\n{user_prompt(self.task, self.context)}"

    def drive(self, workspace: Path, bridge_url: str) -> None:
        self.spawn(self.argv(bridge_url), workspace, dict(os.environ), stdin=self.prompt())
        pending_text: list[str] = []
        open_calls: dict[str, str] = {}
        finished = False
        for raw in self.stdout_lines():
            try:
                event = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(event, dict):
                continue
            kind = event.get("type")
            item = event.get("item") if isinstance(event.get("item"), dict) else {}
            item_type = item.get("type")
            if kind == "item.completed" and item_type == "agent_message":
                if str(item.get("text", "")).strip():
                    pending_text.append(str(item["text"]))
            elif item_type in ("command_execution", "file_change"):
                call_id = str(item.get("id"))
                name = "shell" if item_type == "command_execution" else "apply_patch"
                if call_id not in open_calls and kind in ("item.started", "item.completed"):
                    if pending_text:
                        self.emit("message", text="\n".join(pending_text))
                        pending_text = []
                    args = (
                        {"command": item.get("command")}
                        if item_type == "command_execution"
                        else {"changes": item.get("changes")}
                    )
                    open_calls[call_id] = name
                    self.emit("tool_call", name=name, args=args, call_id=call_id)
                if kind == "item.completed":
                    open_calls.pop(call_id, None)
                    if item_type == "command_execution":
                        status = "ok" if item.get("exit_code") == 0 else "error"
                        output: Any = {
                            "exit_code": item.get("exit_code"),
                            "output": item.get("aggregated_output"),
                        }
                    else:
                        status = "ok" if item.get("status") == "completed" else "error"
                        output = {"status": item.get("status"), "changes": item.get("changes")}
                    self.emit("tool_result", name=name, status=status, output=output, call_id=call_id)
            elif item_type == "mcp_tool_call" and kind == "item.started" and pending_text:
                self.emit("message", text="\n".join(pending_text))
                pending_text = []
            elif kind == "turn.completed":
                finished = True
                self.public_state["usage"] = event.get("usage")
            elif kind in ("turn.failed", "error"):
                message = event.get("error") or event.get("message") or event
                return self.fail(f"codex {kind}: {json.dumps(message, default=str)[:300]}")
        assert self.process is not None
        code = self.process.wait()
        if self.done:
            return
        if not finished:
            return self.fail(f"codex exited with code {code} before turn.completed: {self.stderr_tail!r}")
        self.finish(pending_text[-1] if pending_text else "")


def cli_version(binary: str) -> str:
    """``codex --version`` (one line) or ``unknown``; never raises."""
    try:
        out = subprocess.run(
            [*shlex.split(binary), "--version"], capture_output=True, text=True, timeout=30, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    return (out.stdout.strip() or out.stderr.strip() or "unknown").splitlines()[0]


def make_agent(
    *,
    binary: str | None = None,
    model: str | None = None,
    sandbox: str | None = None,
    missing_capability: str | None = None,
    timeout: float = 600.0,
    bridge: Bridge | None = None,
) -> InMemoryAgent:
    """The in-process ``Agent``; every unset option is read from the environment."""
    binary = binary or os.environ.get(ENV_BINARY) or "codex"
    model = model or os.environ.get(ENV_MODEL) or None
    sandbox = sandbox or os.environ.get(ENV_SANDBOX) or "read-only"
    if sandbox not in SANDBOXES:
        raise ValueError(f"unknown sandbox {sandbox!r}; choose from {SANDBOXES}")
    missing = missing_capability or os.environ.get(ENV_MISSING) or None
    if missing and missing not in CAPABILITIES:
        raise ValueError(f"unknown capability {missing!r}; choose from {CAPABILITIES}")
    program = shlex.split(binary)[0] if binary.strip() else ""
    if not program or (shutil.which(program) is None and not Path(program).exists()):
        raise FileNotFoundError(f"{binary!r} not found; install Codex CLI or set ${ENV_BINARY}")
    bridge = bridge or Bridge()
    keep = bool(os.environ.get(ENV_KEEP))
    identity = {
        "name": "codex-example",
        "version": VERSION,
        "model": model or "account default",
        "cli": cli_version(binary),
        "prompt_sha256": hashlib.sha256(INSTRUCTIONS.encode()).hexdigest(),
    }
    return InMemoryAgent(
        lambda task, context: CodexRun(
            task,
            context,
            bridge=bridge,
            binary=binary,
            model=model,
            sandbox=sandbox,
            missing_capability=missing,
            timeout=timeout,
            keep_workspace=keep,
        ),
        identity=identity,
    )


class CodexAgent(InMemoryAgent):
    """``--agent examples.codex_agent:CodexAgent``: configured from the environment."""

    def __init__(self) -> None:
        inner = make_agent()
        super().__init__(inner._run_factory, identity=inner.identity)


def make_server(host: str = "127.0.0.1", port: int = 8769, **options: Any) -> AgentHTTPServer:
    """The HTTP server (not yet serving) for the agent."""
    agent = make_agent(**options)
    return serve_http(lambda: agent, host, port)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Serve Codex CLI as an agent under test.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8769)
    parser.add_argument(
        "--model", default=None, help=f"codex -m value (default ${ENV_MODEL} or the account default)"
    )
    parser.add_argument(
        "--sandbox", default=None, choices=SANDBOXES, help=f"default ${ENV_SANDBOX} or read-only"
    )
    args = parser.parse_args(argv)
    server = make_server(args.host, args.port, model=args.model, sandbox=args.sandbox)
    print(f"codex agent listening on {server.url}", flush=True)
    with contextlib.suppress(KeyboardInterrupt):
        server.serve_forever()
    return 0
