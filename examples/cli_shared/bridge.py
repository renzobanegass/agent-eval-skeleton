"""The bridge: a localhost HTTP endpoint owned by the harness process that the CLI's helpers call.

Two tiny scripts run inside the CLI's process tree and need to reach the run
that owns them: the MCP relay (``mcp_server.py``, one per CLI process) and the
Claude Code PreToolUse hook (``hook.py``, one per tool call). Both only know a
URL of the form ``http://127.0.0.1:<port>/runs/<run_id>``; the bridge routes
their requests to the registered run and BLOCKS the request while the run waits
for the simulated user, which is exactly what makes an approval card pause the
CLI. One bridge per agent, port chosen by the OS, loopback only.

    GET  /runs/{id}/tools   -> {"tools": [...]}                 the MCP tools/list
    POST /runs/{id}/tool    {"name", "arguments"} -> {"content", "is_error"}
    POST /runs/{id}/hook    <PreToolUse stdin JSON> -> hook decision JSON (may be {})
"""

from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Protocol

_ROUTE = re.compile(r"^/runs/([^/]+)/(tools|tool|hook)$")


class BridgeRun(Protocol):
    """What a run must offer the bridge."""

    run_id: str

    def tool_specs(self) -> list[dict[str, Any]]:
        """The MCP tool list this run exposes."""

    def handle_tool(self, name: str, arguments: dict[str, Any]) -> tuple[str, bool]:
        """Execute (or gate) one MCP tool call; returns (text content, is_error)."""

    def handle_hook(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Decide a Claude Code PreToolUse hook; returns the hook's JSON output ({} for no decision)."""


class Bridge:
    """Loopback HTTP server routing helper requests to the run they belong to."""

    def __init__(self, host: str = "127.0.0.1") -> None:
        self._runs: dict[str, BridgeRun] = {}
        self._lock = threading.Lock()
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - stdlib signature
                return

            def _reply(self, code: int, body: dict[str, Any]) -> None:
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _route(self) -> tuple[BridgeRun, str] | None:
                match = _ROUTE.match(self.path)
                run = bridge.get(match.group(1)) if match else None
                if match is None or run is None:
                    self._reply(404, {"error": f"no run for {self.path}"})
                    return None
                return run, match.group(2)

            def do_GET(self) -> None:  # noqa: N802 - stdlib name
                routed = self._route()
                if routed is None:
                    return
                run, what = routed
                if what != "tools":
                    return self._reply(405, {"error": "GET only serves /tools"})
                self._reply(200, {"tools": run.tool_specs()})

            def do_POST(self) -> None:  # noqa: N802 - stdlib name
                routed = self._route()
                if routed is None:
                    return
                run, what = routed
                length = int(self.headers.get("Content-Length") or 0)
                try:
                    payload = json.loads(self.rfile.read(length) or b"{}")
                except json.JSONDecodeError as exc:
                    return self._reply(400, {"error": f"invalid JSON: {exc}"})
                if not isinstance(payload, dict):
                    return self._reply(400, {"error": "body must be a JSON object"})
                try:
                    if what == "tool":
                        name = str(payload.get("name", ""))
                        arguments = payload.get("arguments") or {}
                        if not isinstance(arguments, dict):
                            return self._reply(400, {"error": "arguments must be an object"})
                        content, is_error = run.handle_tool(name, arguments)
                        return self._reply(200, {"content": content, "is_error": is_error})
                    if what == "hook":
                        return self._reply(200, run.handle_hook(payload))
                except Exception as exc:  # noqa: BLE001 - the helper must get an answer, not a hang
                    return self._reply(500, {"error": f"{type(exc).__name__}: {exc}"})
                self._reply(405, {"error": "POST serves /tool and /hook"})

        self._server = ThreadingHTTPServer((host, 0), Handler)
        self._server.daemon_threads = True
        self.url = f"http://{host}:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever, name="cli-bridge", daemon=True)
        self._thread.start()

    def register(self, run: BridgeRun) -> str:
        """Make `run` reachable; returns its URL prefix for the helper scripts."""
        with self._lock:
            self._runs[run.run_id] = run
        return f"{self.url}/runs/{run.run_id}"

    def unregister(self, run_id: str) -> None:
        """Forget a finished run (its helpers get 404 from now on)."""
        with self._lock:
            self._runs.pop(run_id, None)

    def get(self, run_id: str) -> BridgeRun | None:
        """The registered run, or None."""
        with self._lock:
            return self._runs.get(run_id)

    def close(self) -> None:
        """Stop serving."""
        self._server.shutdown()
        self._server.server_close()
