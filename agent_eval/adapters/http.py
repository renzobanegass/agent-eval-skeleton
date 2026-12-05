"""A reusable HTTP router that exposes any `Agent` over the evaluation contract.

`serve_http(agent_factory, host, port)` returns a `ThreadingHTTPServer` (not yet
serving) whose handler maps the contract one-to-one onto the protocol:

    POST /runs                          -> agent.start(task, context)
    GET  /runs/{id}                     -> run.state()  (+ `terminal` and `identity` filled in)
    GET  /runs/{id}/events?after=N      -> run.events(after)
    POST /runs/{id}/cards/{card_id}     -> run.answer(card_id, choice)
    GET  /health                        -> agent.health() if it has one, else a constant

Every error is one envelope `{"error": {"code", "message", "retryable"}}`:
400 malformed request or JSON, 404 unknown route / run / card, 409 card not
pending, 422 invalid choice or a `client_request_id` reused with a different
body, 500 the agent raised, 503 overloaded (the `overload()` test hook, with a
`Retry-After` header). `client_request_id` on POST /runs is honoured here, so
the agent behind the router does not need to implement it. Standard library only.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, cast
from urllib.parse import parse_qs, urlparse

from agent_eval.protocol import (
    PROTOCOL_VERSION,
    TERMINAL_STATUSES,
    Agent,
    AgentError,
    AgentRun,
    CardNotFound,
    CardNotPending,
    InvalidChoice,
)

_RUN = re.compile(r"^/runs/([^/]+)$")
_EVENTS = re.compile(r"^/runs/([^/]+)/events$")
_CARD = re.compile(r"^/runs/([^/]+)/cards/([^/]+)$")

Reply = tuple[int, dict[str, Any]]


class _BadRequest(Exception):
    """Reported as 400 with the message as the envelope text."""


def envelope(code: str, message: str, *, retryable: bool = False) -> dict[str, Any]:
    """The error body every failing response carries."""
    return {"error": {"code": code, "message": message, "retryable": retryable}}


class AgentHTTPServer(ThreadingHTTPServer):
    """The server returned by `serve_http`; holds the agent, the run registry and the test hooks."""

    daemon_threads = True

    def __init__(self, address: tuple[str, int], agent: Agent, identity: dict[str, str] | None) -> None:
        """Bind the agent, an optional identity and empty registries to the address."""
        super().__init__(address, _Handler)
        self.agent = agent
        self.identity = dict(identity or {})
        self.runs: dict[str, AgentRun] = {}
        self.request_ids: dict[str, tuple[str, str]] = {}  # client_request_id -> (digest, run_id)
        self.lock = threading.Lock()
        self._overload_left = 0
        self._retry_after = 0.0

    @property
    def url(self) -> str:
        """The base URL the server listens on (useful with `port=0`)."""
        host, port = self.server_address[:2]
        return f"http://{host!s}:{int(port)}"

    def overload(self, requests: int, retry_after: float = 0.1) -> None:
        """Test hook: answer the next `requests` requests with 503 and `Retry-After: <seconds>`."""
        with self.lock:
            self._overload_left, self._retry_after = requests, retry_after

    def _take_overload(self) -> float | None:
        with self.lock:
            if self._overload_left <= 0:
                return None
            self._overload_left -= 1
            return self._retry_after


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: Any) -> None:  # quiet unless asked
        if os.environ.get("AGENT_EVAL_HTTP_LOG"):
            super().log_message(fmt, *args)

    @property
    def _server(self) -> AgentHTTPServer:
        return cast(AgentHTTPServer, self.server)

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def _dispatch(self, method: str) -> None:
        retry_after = self._server._take_overload()
        if retry_after is not None:
            return self._send(
                503,
                envelope("overloaded", "try again shortly", retryable=True),
                {"Retry-After": f"{retry_after:g}"},
            )
        url = urlparse(self.path)
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        try:
            code, body = self._route(method, url.path, query)
        except _BadRequest as exc:
            code, body = 400, envelope("bad_request", str(exc))
        except CardNotFound as exc:
            code, body = 404, envelope("unknown_card", str(exc))
        except CardNotPending as exc:
            code, body = 409, envelope("card_not_pending", str(exc))
        except InvalidChoice as exc:
            code, body = 422, envelope("invalid_choice", str(exc))
        except AgentError as exc:
            code, body = exc.status or 500, envelope("agent_error", str(exc))
        except Exception as exc:  # noqa: BLE001 - the agent's crash must not kill the server
            code, body = 500, envelope("agent_exception", f"{type(exc).__name__}: {exc}")
        self._send(code, body)

    def _route(self, method: str, path: str, query: dict[str, str]) -> Reply:
        if method == "GET" and path == "/health":
            return self._health()
        if method == "POST" and path == "/runs":
            return self._start(self._json_body())
        if (match := _RUN.match(path)) and method == "GET":
            return 200, self._state(self._run(match.group(1)))
        if (match := _EVENTS.match(path)) and method == "GET":
            return self._events(self._run(match.group(1)), query)
        if (match := _CARD.match(path)) and method == "POST":
            return self._answer(self._run(match.group(1)), match.group(2), self._json_body())
        return 404, envelope("no_such_route", f"{method} {path}")

    # -- endpoints ---------------------------------------------------------------

    def _health(self) -> Reply:
        probe = getattr(self._server.agent, "health", None)
        body: dict[str, Any] = probe() if callable(probe) else {"ok": True, "protocol": PROTOCOL_VERSION}
        if self._server.identity and not body.get("identity"):
            body["identity"] = dict(self._server.identity)
        return 200, body

    def _start(self, body: dict[str, Any]) -> Reply:
        task, context, request_id = body.get("task"), body.get("context", {}), body.get("client_request_id")
        if not isinstance(task, str):
            raise _BadRequest("body needs a string 'task'")
        if context is None:
            context = {}
        if not isinstance(context, dict):
            raise _BadRequest("'context' must be a JSON object")
        if request_id is not None and not isinstance(request_id, str):
            raise _BadRequest("'client_request_id' must be a string")
        server = self._server
        digest = hashlib.sha256(
            json.dumps({"task": task, "context": context}, sort_keys=True).encode()
        ).hexdigest()
        with server.lock:
            if request_id is not None and request_id in server.request_ids:
                known, run_id = server.request_ids[request_id]
                if known != digest:
                    return 422, envelope(
                        "client_request_id_conflict",
                        f"client_request_id {request_id!r} was already used with a different body",
                    )
                return 200, {"run_id": run_id}
            run = server.agent.start(task, context)
            server.runs[run.run_id] = run
            if request_id is not None:
                server.request_ids[request_id] = (digest, run.run_id)
        return 201, {"run_id": run.run_id}

    def _state(self, run: AgentRun) -> dict[str, Any]:
        body = dict(run.state())
        body.setdefault("terminal", body.get("status") in TERMINAL_STATUSES)
        if self._server.identity and not body.get("identity"):
            body["identity"] = dict(self._server.identity)
        return body

    def _events(self, run: AgentRun, query: dict[str, str]) -> Reply:
        try:
            after = int(query.get("after", 0))
        except ValueError:
            raise _BadRequest("'after' must be an integer") from None
        events, done = run.events(after)
        return 200, {"events": events, "done": done}

    def _answer(self, run: AgentRun, card_id: str, body: dict[str, Any]) -> Reply:
        choice = body.get("choice")
        if not isinstance(choice, str):
            raise _BadRequest("body needs a string 'choice'")
        return 200, run.answer(card_id, choice)

    # -- plumbing ----------------------------------------------------------------

    def _run(self, run_id: str) -> AgentRun:
        with self._server.lock:
            run = self._server.runs.get(run_id)
        if run is None:
            raise AgentError(f"unknown run {run_id!r}", status=404)
        return run

    def _json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        if not raw:
            return {}
        try:
            body = json.loads(raw)
        except ValueError as exc:
            raise _BadRequest(f"body is not valid JSON: {exc}") from None
        if not isinstance(body, dict):
            raise _BadRequest("body must be a JSON object")
        return body

    def _send(self, code: int, body: dict[str, Any], headers: dict[str, str] | None = None) -> None:
        payload = json.dumps(body, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(payload)


def serve_http(
    agent_factory: Callable[[], Agent],
    host: str = "127.0.0.1",
    port: int = 8765,
    *,
    identity: dict[str, str] | None = None,
) -> AgentHTTPServer:
    """Build the server for `agent_factory()`; call `.serve_forever()` (or run it in a thread).

    `identity` is reported from GET /health and GET /runs/{id} when the agent
    does not report one itself. `port=0` picks a free port; read `.url`.
    """
    return AgentHTTPServer((host, port), agent_factory(), identity)
