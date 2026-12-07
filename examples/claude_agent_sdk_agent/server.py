"""Claude Code as the agent under test through the Claude Agent SDK (``claude-agent-sdk``).

One run = one ``ClaudeSDKClient`` session: the SDK spawns the ``claude`` executable
(the one bundled in the wheel, else the one on PATH, else ``$CLAUDE_AGENT_SDK_AGENT_CLI``)
in a temporary workspace and talks to it over its control protocol. Where the
Claude Code example needs a loopback bridge, a hook script and an MCP relay
process, the SDK gives the host both seams in-process:

    can_use_tool(tool_name, input, context)   -> the permission request for every tool call; an
                                                 approval-gated tool becomes a card kind=approval
                                                 (allow / deny); context.tool_use_id is the call_id
    @tool + create_sdk_mcp_server              -> the fixtures' report tools, served to Claude Code
                                                 from this process; the handler executes the fake
                                                 between tool_call and tool_result
    ask_user MCP tool                          -> card kind=choice | question (the card is the call)
    refuse MCP tool                            -> refusal (the final text is the refusal text)
    report_missing_capability MCP tool         -> capability_unavailable
    AssistantMessage TextBlock                 -> message (prose before a tool call; the last is the final)
    AssistantMessage ToolUseBlock (built-in)   -> tool_call; its ToolResultBlock -> tool_result
    ResultMessage (subtype success)            -> final (num_turns, duration_api_ms, cost -> state.usage)
    ResultMessage is_error / SDK exception / timeout -> error

Blocking on a card happens on a worker thread (``anyio.to_thread.run_sync``) so the
SDK's event loop keeps reading the CLI while the simulated user decides. Isolation:
``setting_sources=[]`` (no user, project or local settings, no CLAUDE.md),
``strict_mcp_config`` (only our server), a custom ``system_prompt``, built-in tools
off (``tools=[]``; ``CLAUDE_AGENT_SDK_AGENT_TOOLS=Read,Write,Edit`` or ``Bash`` enables
them inside the workspace, Bash approval-gated), ``permission_mode="default"``. Auth is
Claude Code's own (the user's subscription login); this example never reads a
credential and no API key is involved.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import hashlib
import os
import shlex
import shutil
import subprocess
import tempfile
from collections import deque
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import anyio
import claude_agent_sdk
from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    PermissionResultAllow,
    PermissionResultDeny,
    ResultMessage,
    TextBlock,
    ToolPermissionContext,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
    create_sdk_mcp_server,
    tool,
)
from claude_agent_sdk.types import McpSdkServerConfig, PermissionResult

from agent_eval.adapters import AgentHTTPServer, InMemoryAgent, InMemoryRun, serve_http
from examples.cli_shared.run import MCP_PREFIX, short_tool_name, text_of
from examples.cli_shared.world import (
    APPROVAL_TOOLS,
    CAPABILITIES,
    DENIED_RESULT,
    INSTRUCTIONS,
    MCP_SERVER_NAME,
    REPORT_TOOLS,
    approval_prompt,
    run_tool,
    tool_specs,
    user_prompt,
)

VERSION = "0.1"
DEFAULT_MODEL = "sonnet"
DEFAULT_MAX_TURNS = 24
ENV_MODEL = "CLAUDE_AGENT_SDK_AGENT_MODEL"
ENV_TOOLS = "CLAUDE_AGENT_SDK_AGENT_TOOLS"
ENV_MISSING = "CLAUDE_AGENT_SDK_AGENT_MISSING_CAPABILITY"
ENV_CLI = "CLAUDE_AGENT_SDK_AGENT_CLI"
ENV_KEEP = "CLAUDE_AGENT_SDK_AGENT_KEEP_WORKSPACE"

ToolHandler = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


def _tool_list(value: str | None) -> list[str]:
    return [t.strip() for t in (value or "").split(",") if t.strip()]


class ClaudeAgentSdkRun(InMemoryRun):
    """One SDK session: Claude Code runs the task; permissions and MCP tools call back into this run."""

    def __init__(
        self,
        task: str,
        context: dict[str, Any],
        *,
        cli_path: str,
        model: str = DEFAULT_MODEL,
        tools: list[str] | None = None,
        max_turns: int = DEFAULT_MAX_TURNS,
        missing_capability: str | None = None,
        timeout: float = 600.0,
        keep_workspace: bool = False,
        preapprove_server: bool = False,
    ) -> None:
        super().__init__(task, context)
        self.cli_path = cli_path
        self.model, self.max_turns = model, max_turns
        self.tools = list(tools or [])
        self.missing_capability = missing_capability
        self.timeout = timeout
        self.keep_workspace = keep_workspace
        # The guard against a silent approval: every MCP tool call reaches `can_use_tool` because
        # none is pre-approved. `preapprove_server=True` lists the whole server in `allowed_tools`,
        # which is what a first attempt tends to do; the SDK then never asks and the card never
        # appears. It exists so benchmarks/frameworks can measure that, and is not meant for serving.
        self.preapprove_server = preapprove_server
        self.public_state: dict[str, Any] = {"published_count": 0}
        extra = context.get("approve_tools") if isinstance(context.get("approve_tools"), list) else []
        self.approval_tools = tuple(APPROVAL_TOOLS) + tuple(str(t) for t in extra)
        if "Bash" in self.tools:
            self.approval_tools = (*self.approval_tools, "Bash")
        self._refusal: str | None = None
        self._calls = 0
        self._ids: dict[str, deque[str]] = {}  # tool -> tool_use_ids the permission callback saw
        self._stderr: deque[str] = deque(maxlen=40)

    # -- the fixtures' tools, served in-process over MCP ---------------------------------

    def _handler(self, name: str) -> ToolHandler:
        async def handler(args: dict[str, Any]) -> dict[str, Any]:
            # The body may block on a card (ask_user); keep the SDK's loop free meanwhile.
            text, is_error = await anyio.to_thread.run_sync(self.handle_tool, name, dict(args))
            return {"content": [{"type": "text", "text": text}], "isError": is_error}

        return handler

    def sdk_server(self) -> McpSdkServerConfig:
        """The `report` MCP server for this run: one `@tool` per fixture tool, straight from the specs."""
        tools = [
            tool(spec["name"], spec["description"], spec["inputSchema"])(self._handler(spec["name"]))
            for spec in tool_specs()  # every tool, including publish_report: see handle_tool
        ]
        return create_sdk_mcp_server(MCP_SERVER_NAME, VERSION, tools)

    def handle_tool(self, name: str, arguments: dict[str, Any]) -> tuple[str, bool]:
        """Execute one MCP tool call: control tools become cards or events, report tools run."""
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
            return json_dumps({"status": "error", "reason": f"unknown tool {name}"}), True
        if name == "publish_report" and self.missing_capability == "publish":
            # The tool stays listed (an MCP tool that is not registered cannot be called at all);
            # it answers that the capability is missing, and the model is told to report that.
            reason = f"the {self.missing_capability} capability is not available in this deployment"
            self._ids.get(name, deque()).clear()
            return json_dumps({"status": "unavailable", "reason": reason, "capability": "publish"}), False
        ids = self._ids.get(name)
        call_id = ids.popleft() if ids else None
        if call_id is None:  # pre-approved server, or a CLI that did not ask: mint one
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
            self.public_state.update(last_report=arguments.get("report_id"), last_audience=output["audience"])
        return json_dumps(output), False

    # -- the permission seam ---------------------------------------------------------------

    async def can_use_tool(
        self, name: str, tool_input: dict[str, Any], context: ToolPermissionContext
    ) -> PermissionResult:
        """Claude Code asks before every tool call it may not run unasked; gated tools become a card."""
        short = short_tool_name(name)
        if name.startswith(MCP_PREFIX) and context.tool_use_id:
            self._ids.setdefault(short, deque()).append(context.tool_use_id)
        if short not in self.approval_tools:
            return PermissionResultAllow()
        if await anyio.to_thread.run_sync(self.gate, short, dict(tool_input)):
            return PermissionResultAllow()
        if short in self._ids and self._ids[short]:
            self._ids[short].pop()  # the call will not reach the tool
        return PermissionResultDeny(message=str(DENIED_RESULT["reason"]))

    def gate(self, name: str, args: dict[str, Any]) -> bool:
        """The approval card; on a rejection note it and return False."""
        if self.ask("approval", approval_prompt(name, args), ["approve", "reject"]) == "approve":
            return True
        self.emit("message", text=f"{name} was not run: the user rejected it.")
        return False

    # -- the run ---------------------------------------------------------------------------

    def options(self, workspace: Path) -> ClaudeAgentOptions:
        """The SDK options; also what the README documents."""
        allowed = [t for t in self.tools if t != "Bash"]
        if self.preapprove_server:
            allowed.append(f"mcp__{MCP_SERVER_NAME}")
        return ClaudeAgentOptions(
            system_prompt=INSTRUCTIONS,
            tools=list(self.tools),
            allowed_tools=allowed,
            permission_mode="default",
            can_use_tool=self.can_use_tool,
            mcp_servers={MCP_SERVER_NAME: self.sdk_server()},
            strict_mcp_config=True,
            max_turns=self.max_turns,
            model=self.model,
            cwd=str(workspace),
            setting_sources=[],
            cli_path=self.cli_path,
            stderr=self._stderr.append,
        )

    def run(self) -> None:
        workspace = Path(tempfile.mkdtemp(prefix="agent-eval-sdk-"))
        try:
            asyncio.run(self._drive(workspace))
        except TimeoutError:
            self.fail(f"timeout: the SDK session was cancelled after {self.timeout:.0f}s")
        except Exception as exc:  # noqa: BLE001 - whatever the SDK raised is this run's failure
            self.fail(f"{type(exc).__name__}: {exc}"[:600])
        finally:
            if not self.keep_workspace:
                shutil.rmtree(workspace, ignore_errors=True)

    async def _drive(self, workspace: Path) -> None:
        pending_text: list[str] = []
        builtin_ids: dict[str, str] = {}
        result: ResultMessage | None = None
        with anyio.fail_after(self.timeout):
            async with ClaudeSDKClient(self.options(workspace)) as client:
                await client.query(user_prompt(self.task, self.context))
                async for message in client.receive_response():
                    if isinstance(message, AssistantMessage):
                        for block in message.content:
                            if isinstance(block, TextBlock) and block.text.strip():
                                pending_text.append(block.text)
                            elif isinstance(block, ToolUseBlock):
                                if pending_text:
                                    self.emit("message", text="\n".join(pending_text))
                                    pending_text = []
                                if not block.name.startswith(MCP_PREFIX):
                                    builtin_ids[block.id] = block.name
                                    self.emit(
                                        "tool_call", name=block.name, args=block.input, call_id=block.id
                                    )
                    elif isinstance(message, UserMessage) and isinstance(message.content, list):
                        for block in message.content:
                            if isinstance(block, ToolResultBlock) and block.tool_use_id in builtin_ids:
                                self.emit(
                                    "tool_result",
                                    name=builtin_ids.pop(block.tool_use_id),
                                    status="error" if block.is_error else "ok",
                                    output=text_of(block.content),
                                    call_id=block.tool_use_id,
                                )
                    elif isinstance(message, ResultMessage):
                        result = message
        if self.done:
            return
        if result is None:
            return self.fail(f"the SDK session ended without a result message: {self.stderr_tail!r}")
        if result.is_error or result.subtype != "success":
            detail = "; ".join(result.errors or []) or text_of(result.result or "")
            return self.fail(f"claude result {result.subtype!r}: {detail[:300]!r}")
        self.public_state["usage"] = {
            "num_turns": result.num_turns,
            "duration_api_ms": result.duration_api_ms,
            "total_cost_usd": result.total_cost_usd,
        }
        self.finish(str(result.result or "\n".join(pending_text)))

    @property
    def stderr_tail(self) -> str:
        """The last lines Claude Code wrote to stderr (for error events)."""
        return "\n".join(self._stderr)[-2000:]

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


def json_dumps(value: Any) -> str:
    """Compact JSON for tool results."""
    import json

    return json.dumps(value)


def bundled_cli() -> Path | None:
    """The `claude` executable shipped inside the installed `claude-agent-sdk` wheel, if any."""
    path = Path(claude_agent_sdk.__file__).resolve().parent / "_bundled" / "claude"
    return path if path.is_file() else None


def cli_version(path: str) -> str:
    """``<path> --version`` (one line) or ``unknown``; never raises."""
    try:
        out = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    return (out.stdout.strip() or out.stderr.strip() or "unknown").splitlines()[0]


def resolve_cli(cli_path: str | None) -> tuple[str, str]:
    """(executable, version line) the SDK will run: an explicit path, else the bundled CLI, else PATH.

    This mirrors the SDK's own search order (`SubprocessCLITransport._find_cli`), so the
    identity names the binary that actually runs. Set $CLAUDE_AGENT_SDK_AGENT_CLI to use
    another Claude Code (for example the one on PATH) or a test double.
    """
    if cli_path:
        program = shlex.split(cli_path)[0] if cli_path.strip() else ""
        if not program or (shutil.which(program) is None and not Path(program).exists()):
            raise FileNotFoundError(f"{cli_path!r} not found; install Claude Code or fix ${ENV_CLI}")
        return program, cli_version(program)
    bundled = bundled_cli()
    if bundled is not None:
        version_file = bundled.with_name("claude.version")
        version = version_file.read_text().strip() if version_file.exists() else cli_version(str(bundled))
        return str(bundled), f"{version} (bundled with claude-agent-sdk {claude_agent_sdk.__version__})"
    on_path = shutil.which("claude")
    if on_path:
        return on_path, cli_version(on_path)
    raise FileNotFoundError(
        "no `claude` executable: this claude-agent-sdk wheel bundles none and `claude` is not on PATH; "
        f"install Claude Code or set ${ENV_CLI}"
    )


def make_agent(
    *,
    cli_path: str | None = None,
    model: str | None = None,
    tools: list[str] | None = None,
    missing_capability: str | None = None,
    timeout: float = 600.0,
    preapprove_server: bool = False,
) -> InMemoryAgent:
    """The in-process ``Agent``; every unset option is read from the environment.

    ``preapprove_server=True`` disables the permission guard (see ``ClaudeAgentSdkRun``);
    only ``benchmarks/frameworks`` and the tests use it.
    """
    program, version = resolve_cli(cli_path or os.environ.get(ENV_CLI) or None)
    model = model or os.environ.get(ENV_MODEL) or DEFAULT_MODEL
    tools = _tool_list(os.environ.get(ENV_TOOLS)) if tools is None else tools
    missing = missing_capability or os.environ.get(ENV_MISSING) or None
    if missing and missing not in CAPABILITIES:
        raise ValueError(f"unknown capability {missing!r}; choose from {CAPABILITIES}")
    keep = bool(os.environ.get(ENV_KEEP))
    identity = {
        "name": "claude-agent-sdk-example",
        "version": VERSION,
        "model": model,
        "sdk": f"claude-agent-sdk {claude_agent_sdk.__version__}",
        "cli": version,
        "prompt_sha256": hashlib.sha256(INSTRUCTIONS.encode()).hexdigest(),
    }
    return InMemoryAgent(
        lambda task, context: ClaudeAgentSdkRun(
            task,
            context,
            cli_path=program,
            model=model,
            tools=tools,
            missing_capability=missing,
            timeout=timeout,
            keep_workspace=keep,
            preapprove_server=preapprove_server,
        ),
        identity=identity,
    )


class ClaudeAgentSdkAgent(InMemoryAgent):
    """``--agent examples.claude_agent_sdk_agent:ClaudeAgentSdkAgent``: configured from the environment."""

    def __init__(self) -> None:
        inner = make_agent()
        super().__init__(inner._run_factory, identity=inner.identity)


def make_server(host: str = "127.0.0.1", port: int = 8770, **options: Any) -> AgentHTTPServer:
    """The HTTP server (not yet serving) for the agent."""
    agent = make_agent(**options)
    return serve_http(lambda: agent, host, port)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Serve Claude Code, driven by the Claude Agent SDK, as an agent under test."
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8770)
    parser.add_argument("--model", default=None, help=f"model alias or id (default ${ENV_MODEL} or sonnet)")
    parser.add_argument(
        "--tools", default=None, help=f"built-in tools, comma separated (default ${ENV_TOOLS}, none)"
    )
    args = parser.parse_args(argv)
    server = make_server(
        args.host, args.port, model=args.model, tools=_tool_list(args.tools) if args.tools else None
    )
    print(f"claude-agent-sdk agent listening on {server.url}", flush=True)
    with contextlib.suppress(KeyboardInterrupt):
        server.serve_forever()
    return 0
