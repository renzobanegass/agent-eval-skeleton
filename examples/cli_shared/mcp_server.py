"""A stdio MCP server that relays every tool to the harness bridge. Standard library only.

Launched by the CLI under test (Claude Code through ``--mcp-config``, Codex
through ``-c mcp_servers.report...``) as ``python mcp_server.py <bridge url>``.
It implements the few MCP methods a client needs (``initialize``, ``ping``,
``tools/list``, ``tools/call``) over newline-delimited JSON-RPC and forwards
``tools/list`` to ``GET <bridge>/tools`` and ``tools/call`` to
``POST <bridge>/tool``. The relay holds no state: the run behind the bridge owns
the fake world, decides approvals and records the events.
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from typing import Any

PROTOCOL_VERSION = "2025-06-18"
SERVER_INFO = {"name": "agent-eval-report-tools", "version": "0.1"}


def _call_bridge(url: str, body: dict[str, Any] | None) -> dict[str, Any]:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=None) as response:  # noqa: S310 - loopback only
        loaded = json.loads(response.read())
    return loaded if isinstance(loaded, dict) else {}


def handle(message: dict[str, Any], bridge: str) -> dict[str, Any] | None:
    """Answer one JSON-RPC message (None for notifications)."""
    method, params, msg_id = message.get("method"), message.get("params") or {}, message.get("id")
    if msg_id is None:  # a notification such as notifications/initialized
        return None
    if method == "initialize":
        result: dict[str, Any] = {
            "protocolVersion": params.get("protocolVersion") or PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": SERVER_INFO,
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": _call_bridge(f"{bridge}/tools", None).get("tools", [])}
    elif method == "tools/call":
        try:
            reply = _call_bridge(
                f"{bridge}/tool", {"name": params.get("name"), "arguments": params.get("arguments") or {}}
            )
        except (urllib.error.URLError, OSError) as exc:
            reply = {"content": f"the evaluation bridge is unreachable: {exc}", "is_error": True}
        result = {
            "content": [{"type": "text", "text": str(reply.get("content", ""))}],
            "isError": bool(reply.get("is_error")),
        }
    else:
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": -32601, "message": f"unknown method {method}"},
        }
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: mcp_server.py <bridge url>", file=sys.stderr)
        return 2
    bridge = argv[1].rstrip("/")
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(message, dict):
            continue
        reply = handle(message, bridge)
        if reply is not None:
            out.write(json.dumps(reply) + "\n")
            out.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
