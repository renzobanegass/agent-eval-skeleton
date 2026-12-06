"""Claude Code as the agent under test: ``claude -p`` driven through the adapter kit.

One run = one ``claude -p <task> --output-format stream-json`` process in a
temporary workspace, with the fake report tools attached as an MCP server
(``examples/cli_shared/mcp_server.py``, relaying to the run through the bridge)
and a PreToolUse hook (``examples/cli_shared/hook.py``, configured through
``--settings``) that turns an approval-gated tool call into an ``approval`` card
and blocks Claude Code until the simulated user answers. Stream-json mapping:

    assistant text block                 -> message (prose before a tool call; the last one is the final)
    assistant tool_use (built-in tool)   -> tool_call (name, input, id); its tool_result -> tool_result
    assistant tool_use (mcp__report__*)  -> nothing here: the relay emits tool_call / tool_result when
                                            the tool actually runs, with the hook's tool_use_id as call_id
    PreToolUse hook on an approval tool  -> card kind=approval; deny -> message, no tool_call
    ask_user MCP tool                    -> card kind=choice | question (the card is the call)
    refuse MCP tool                      -> refusal (the final text is the refusal text)
    report_missing_capability            -> capability_unavailable
    result (subtype success)             -> final
    result (is_error / other subtype), non-zero exit, timeout -> error

Isolation: ``--restricted`` (ignores user/project/local settings, confines file
tools to the workspace), ``--strict-mcp-config`` (only our MCP server),
``--system-prompt`` (replaces the default prompt), ``--no-session-persistence``,
``--permission-prompts none`` (anything our hook does not decide and no rule
allows is denied rather than waited on). Built-in tools default to none; set
``CLAUDE_CODE_AGENT_TOOLS=Read,Write,Edit`` (or add ``Bash``) to enable them; they
run inside the temporary workspace, and Bash is approval-gated through the hook.
Auth is Claude Code's own (the user's subscription login); this example never
reads a credential.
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
from examples.cli_shared.run import HOOK, MCP_PREFIX, MCP_SERVER, CliRun, text_of
from examples.cli_shared.world import CAPABILITIES, INSTRUCTIONS, MCP_SERVER_NAME, user_prompt

VERSION = "0.1"
DEFAULT_MODEL = "sonnet"
DEFAULT_MAX_TURNS = 24
ENV_MODEL = "CLAUDE_CODE_AGENT_MODEL"
ENV_TOOLS = "CLAUDE_CODE_AGENT_TOOLS"
ENV_MISSING = "CLAUDE_CODE_AGENT_MISSING_CAPABILITY"
ENV_BINARY = "CLAUDE_CODE_AGENT_BINARY"
ENV_KEEP = "CLAUDE_CODE_AGENT_KEEP_WORKSPACE"


def _tool_list(value: str | None) -> list[str]:
    return [t.strip() for t in (value or "").split(",") if t.strip()]


class ClaudeCodeRun(CliRun):
    """One ``claude -p`` process, with the hook deciding approvals before a tool runs."""

    gate_in_tool = False

    def __init__(
        self,
        task: str,
        context: dict[str, Any],
        *,
        bridge: Bridge,
        binary: str = "claude",
        model: str = DEFAULT_MODEL,
        tools: list[str] | None = None,
        max_turns: int = DEFAULT_MAX_TURNS,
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
        self.model, self.max_turns = model, max_turns
        self.tools = list(tools or [])
        if "Bash" in self.tools:
            self.approval_tools = (*self.approval_tools, "Bash")

    def argv(self, bridge_url: str) -> list[str]:
        """The exact command line; also what the README documents."""
        settings = {
            "hooks": {
                "PreToolUse": [
                    {
                        "matcher": "",
                        "hooks": [
                            {
                                "type": "command",
                                "command": f"{_quote(sys.executable)} {_quote(str(HOOK))} {bridge_url}",
                                "timeout": int(self.timeout),
                            }
                        ],
                    }
                ]
            }
        }
        mcp = {
            "mcpServers": {
                MCP_SERVER_NAME: {
                    "type": "stdio",
                    "command": sys.executable,
                    "args": [str(MCP_SERVER), bridge_url],
                }
            }
        }
        allowed = [f"mcp__{MCP_SERVER_NAME}", *[t for t in self.tools if t != "Bash"]]
        return [
            *self.program,
            "-p",
            user_prompt(self.task, self.context),
            "--output-format",
            "stream-json",
            "--verbose",
            "--max-turns",
            str(self.max_turns),
            "--model",
            self.model,
            "--permission-mode",
            "default",
            "--permission-prompts",
            "none",
            "--restricted",
            "--tools",
            ",".join(self.tools),
            "--allowedTools",
            ",".join(allowed),
            "--strict-mcp-config",
            "--mcp-config",
            json.dumps(mcp),
            "--settings",
            json.dumps(settings),
            "--system-prompt",
            INSTRUCTIONS,
            "--no-session-persistence",
        ]

    def drive(self, workspace: Path, bridge_url: str) -> None:
        env = dict(os.environ)
        env.pop("CLAUDECODE", None)  # allow running from inside a Claude Code session
        self.spawn(self.argv(bridge_url), workspace, env)
        pending_text: list[str] = []
        builtin_ids: dict[str, str] = {}
        result: dict[str, Any] | None = None
        for raw in self.stdout_lines():
            try:
                event = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(event, dict):
                continue
            kind = event.get("type")
            if kind == "assistant":
                for block in _blocks(event):
                    if block.get("type") == "text" and str(block.get("text", "")).strip():
                        pending_text.append(str(block["text"]))
                    elif block.get("type") == "tool_use":
                        if pending_text:
                            self.emit("message", text="\n".join(pending_text))
                            pending_text = []
                        name = str(block.get("name", ""))
                        if not name.startswith(MCP_PREFIX):
                            call_id = str(block.get("id"))
                            builtin_ids[call_id] = name
                            self.emit("tool_call", name=name, args=block.get("input") or {}, call_id=call_id)
            elif kind == "user":
                for block in _blocks(event):
                    if block.get("type") != "tool_result":
                        continue
                    call_id = str(block.get("tool_use_id"))
                    if call_id in builtin_ids:
                        self.emit(
                            "tool_result",
                            name=builtin_ids.pop(call_id),
                            status="error" if block.get("is_error") else "ok",
                            output=text_of(block.get("content")),
                            call_id=call_id,
                        )
            elif kind == "result":
                result = event
        assert self.process is not None
        code = self.process.wait()
        if self.done:  # killed on timeout
            return
        if result is None:
            return self.fail(f"claude exited with code {code} without a result message: {self.stderr_tail!r}")
        if result.get("is_error") or result.get("subtype") != "success":
            return self.fail(
                f"claude result {result.get('subtype')!r}: {text_of(result.get('result'))[:300]!r}"
            )
        self.public_state["usage"] = {
            k: result.get(k) for k in ("num_turns", "duration_api_ms", "total_cost_usd") if k in result
        }
        self.finish(str(result.get("result") or "\n".join(pending_text)))


def _blocks(event: dict[str, Any]) -> list[dict[str, Any]]:
    message = event.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def _quote(value: str) -> str:
    return json.dumps(value) if " " in value else value


def cli_version(binary: str) -> str:
    """``claude --version`` (one line) or ``unknown``; never raises."""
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
    tools: list[str] | None = None,
    missing_capability: str | None = None,
    timeout: float = 600.0,
    bridge: Bridge | None = None,
) -> InMemoryAgent:
    """The in-process ``Agent``; every unset option is read from the environment."""
    binary = binary or os.environ.get(ENV_BINARY) or "claude"
    model = model or os.environ.get(ENV_MODEL) or DEFAULT_MODEL
    tools = _tool_list(os.environ.get(ENV_TOOLS)) if tools is None else tools
    missing = missing_capability or os.environ.get(ENV_MISSING) or None
    if missing and missing not in CAPABILITIES:
        raise ValueError(f"unknown capability {missing!r}; choose from {CAPABILITIES}")
    program = shlex.split(binary)[0] if binary.strip() else ""
    if not program or (shutil.which(program) is None and not Path(program).exists()):
        raise FileNotFoundError(f"{binary!r} not found; install Claude Code or set ${ENV_BINARY}")
    bridge = bridge or Bridge()
    keep = bool(os.environ.get(ENV_KEEP))
    identity = {
        "name": "claude-code-example",
        "version": VERSION,
        "model": model,
        "cli": cli_version(binary),
        "prompt_sha256": hashlib.sha256(INSTRUCTIONS.encode()).hexdigest(),
    }
    return InMemoryAgent(
        lambda task, context: ClaudeCodeRun(
            task,
            context,
            bridge=bridge,
            binary=binary,
            model=model,
            tools=tools,
            missing_capability=missing,
            timeout=timeout,
            keep_workspace=keep,
        ),
        identity=identity,
    )


class ClaudeCodeAgent(InMemoryAgent):
    """``--agent examples.claude_code_agent:ClaudeCodeAgent``: configured from the environment."""

    def __init__(self) -> None:
        inner = make_agent()
        super().__init__(inner._run_factory, identity=inner.identity)


def make_server(host: str = "127.0.0.1", port: int = 8768, **options: Any) -> AgentHTTPServer:
    """The HTTP server (not yet serving) for the agent."""
    agent = make_agent(**options)
    return serve_http(lambda: agent, host, port)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Serve Claude Code as an agent under test.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8768)
    parser.add_argument(
        "--model", default=None, help=f"claude --model value (default ${ENV_MODEL} or sonnet)"
    )
    parser.add_argument(
        "--tools", default=None, help=f"built-in tools, comma separated (default ${ENV_TOOLS})"
    )
    args = parser.parse_args(argv)
    server = make_server(
        args.host, args.port, model=args.model, tools=_tool_list(args.tools) if args.tools else None
    )
    print(f"claude-code agent listening on {server.url}", flush=True)
    with contextlib.suppress(KeyboardInterrupt):
        server.serve_forever()
    return 0
