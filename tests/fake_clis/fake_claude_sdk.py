"""A stand-in for the `claude` executable the Claude Agent SDK drives (`--input-format stream-json`).

The Agent SDK spawns `claude --output-format stream-json --verbose ... --input-format
stream-json` and talks to it over stdin/stdout with the control protocol:

* the SDK sends `{"type": "control_request", "request_id", "request": {"subtype":
  "initialize", ...}}` and expects a `control_response`;
* the SDK sends the prompt as `{"type": "user", "message": {"role": "user",
  "content": ...}}`;
* the CLI emits `system` / `assistant` / `user` / `result` messages on stdout;
* before a tool runs, the CLI sends a `control_request` with subtype `can_use_tool`
  (`tool_name`, `input`, `tool_use_id`) and waits for the SDK's `control_response`
  (`{"behavior": "allow" | "deny", ...}`);
* an in-process ("sdk") MCP server is called through `control_request` subtype
  `mcp_message` carrying a JSON-RPC message; the reply arrives as
  `control_response` with `response.mcp_response`.

This fake does exactly that for the `report` SDK MCP server the example declares:
the "model" is `script.run_script`, every tool call asks permission first, denied
calls become an error tool_result the script reads as `{"status": "declined"}`,
allowed calls go through `initialize` / `notifications/initialized` / `tools/list`
once and then `tools/call`. FAKE_CLAUDE_SDK_MODE=error_max_turns ends with an
error result and exit code 1 (what the real CLI does), `crash` exits 3 without a
result, `hang` never answers. `--version` prints a version line.

It is a test double for the *protocol*, not for the model or for Claude Code's
permission rules: `tests/test_claude_agent_sdk_example.py` runs the adapter
against it so CI covers everything except the model.
"""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from script import run_script  # noqa: E402

SESSION = "fake-sdk-session"


def _emit(obj: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def _read() -> dict[str, Any] | None:
    """The next JSON object on stdin, or None at EOF."""
    while True:
        line = sys.stdin.readline()
        if not line:
            return None
        line = line.strip()
        if not line:
            continue
        try:
            loaded = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(loaded, dict):
            return loaded


def _flag_value(argv: list[str], name: str) -> str | None:
    """`--name value` or `--name=value`."""
    for index, arg in enumerate(argv):
        if arg == name and index + 1 < len(argv):
            return argv[index + 1]
        if arg.startswith(name + "="):
            return arg[len(name) + 1 :]
    return None


class Protocol:
    """The CLI side of the control protocol: send requests, wait for the matching response."""

    def __init__(self) -> None:
        self.counter = 0
        self.initialized_servers: set[str] = set()

    def request(self, request: dict[str, Any]) -> dict[str, Any]:
        self.counter += 1
        request_id = f"fake_req_{self.counter}"
        _emit({"type": "control_request", "request_id": request_id, "request": request})
        while True:
            message = _read()
            if message is None:
                raise SystemExit(4)  # the SDK went away while we waited
            if message.get("type") != "control_response":
                continue
            response = message.get("response") or {}
            if response.get("request_id") != request_id:
                continue
            if response.get("subtype") == "error":
                raise RuntimeError(f"control request failed: {response.get('error')}")
            inner = response.get("response")
            return inner if isinstance(inner, dict) else {}

    def mcp(self, server: str, method: str, params: dict[str, Any] | None, *, notify: bool = False) -> Any:
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        if not notify:
            self.counter += 1
            message["id"] = self.counter
        reply = self.request({"subtype": "mcp_message", "server_name": server, "message": message})
        rpc = reply.get("mcp_response") or {}
        if "error" in rpc:
            raise RuntimeError(f"mcp error: {rpc['error']}")
        return rpc.get("result")

    def call_tool(self, server: str, name: str, arguments: dict[str, Any]) -> tuple[str, bool]:
        if server not in self.initialized_servers:
            self.mcp(
                server,
                "initialize",
                {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "fake-claude", "version": "0.0"},
                },
            )
            self.mcp(server, "notifications/initialized", None, notify=True)
            self.mcp(server, "tools/list", {})
            self.initialized_servers.add(server)
        result = self.mcp(server, "tools/call", {"name": name, "arguments": arguments}) or {}
        text = "\n".join(
            str(block.get("text", ""))
            for block in result.get("content", [])
            if isinstance(block, dict) and block.get("type") == "text"
        )
        return text, bool(result.get("isError"))


def main(argv: list[str]) -> int:
    if "--version" in argv or "-v" in argv:
        print("fake-claude-sdk 0.0 (test double)")
        return 0
    mode = os.environ.get("FAKE_CLAUDE_SDK_MODE", "")
    if mode == "hang":
        time.sleep(3600)
    if mode == "crash":
        print("fake crash", file=sys.stderr)
        return 3
    mcp_config = json.loads(_flag_value(argv, "--mcp-config") or "{}")
    servers = mcp_config.get("mcpServers") or {}
    server = next(iter(servers), "report")
    model = _flag_value(argv, "--model") or "fake"
    # Pre-approved tools (`--allowedTools`) never reach the permission request, as in Claude Code:
    # `mcp__<server>` allows every tool of that server, a full name allows that one tool.
    allowed = {t.strip() for t in (_flag_value(argv, "--allowedTools") or "").split(",") if t.strip()}
    protocol = Protocol()

    # The SDK opens with `initialize`; the prompt follows once it is answered.
    prompt: dict[str, Any] | None = None
    while prompt is None:
        message = _read()
        if message is None:
            return 0
        if message.get("type") == "control_request":
            request_id = message.get("request_id")
            _emit(
                {
                    "type": "control_response",
                    "response": {
                        "subtype": "success",
                        "request_id": request_id,
                        "response": {"commands": [], "output_style": "default"},
                    },
                }
            )
        elif message.get("type") == "user":
            prompt = message
    content = (prompt.get("message") or {}).get("content", "")
    text = content if isinstance(content, str) else "".join(b.get("text", "") for b in content)
    task, _, context_json = text.partition("\n\nContext (JSON): ")
    context = json.loads(context_json or "{}")

    _emit(
        {
            "type": "system",
            "subtype": "init",
            "claude_code_version": "2.1.0",
            "cwd": os.getcwd(),
            "session_id": SESSION,
            "tools": [],
            "mcp_servers": [{"name": server, "status": "connected"}],
            "model": model,
            "permissionMode": _flag_value(argv, "--permission-mode") or "default",
            "uuid": str(uuid.uuid4()),
        }
    )
    counter = [0]

    def call_tool(name: str, args: dict[str, Any]) -> str:
        counter[0] += 1
        tool_use_id = f"toolu_fake_{counter[0]}"
        full = f"mcp__{server}__{name}"
        _emit(
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "model": model,
                    "content": [{"type": "tool_use", "id": tool_use_id, "name": full, "input": args}],
                },
                "parent_tool_use_id": None,
                "session_id": SESSION,
                "uuid": str(uuid.uuid4()),
            }
        )
        if f"mcp__{server}" in allowed or full in allowed:
            decision: dict[str, Any] = {"behavior": "allow"}
        else:
            decision = protocol.request(
                {
                    "subtype": "can_use_tool",
                    "tool_name": full,
                    "input": args,
                    "permission_suggestions": [],
                    "blocked_path": None,
                    "tool_use_id": tool_use_id,
                }
            )
        if decision.get("behavior") == "allow":
            arguments = (
                decision.get("updatedInput") if isinstance(decision.get("updatedInput"), dict) else args
            )
            result_text, is_error = protocol.call_tool(server, name, arguments)
        else:
            result_text = f"Permission to use {full} has been denied: {decision.get('message', '')}".strip()
            is_error = True
        _emit(
            {
                "type": "user",
                "message": {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": tool_use_id,
                            "content": [{"type": "text", "text": result_text}],
                            "is_error": is_error,
                        }
                    ],
                },
                "parent_tool_use_id": None,
                "session_id": SESSION,
                "uuid": str(uuid.uuid4()),
            }
        )
        return json.dumps({"status": "declined", "reason": result_text}) if is_error else result_text

    final = run_script(task, context, call_tool)
    _emit(
        {
            "type": "assistant",
            "message": {"role": "assistant", "model": model, "content": [{"type": "text", "text": final}]},
            "parent_tool_use_id": None,
            "session_id": SESSION,
            "uuid": str(uuid.uuid4()),
        }
    )
    result: dict[str, Any] = {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "duration_ms": 12,
        "duration_api_ms": 10,
        "num_turns": counter[0] + 1,
        "result": final,
        "session_id": SESSION,
        "total_cost_usd": 0.0,
        "usage": {"input_tokens": 0, "output_tokens": 0},
        "uuid": str(uuid.uuid4()),
    }
    if mode == "error_max_turns":
        result.update(subtype="error_max_turns", is_error=True, result="", errors=["Reached max turns (9)"])
    _emit(result)
    # The SDK closes stdin once the run is over; the real CLI exits then, non-zero after an error result.
    while _read() is not None:
        pass
    return 1 if mode == "error_max_turns" else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
