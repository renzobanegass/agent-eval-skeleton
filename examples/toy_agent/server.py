"""A thin HTTP layer that exposes `ToyAgent` over the evaluation contract.

Routes map one-to-one onto the `Agent` / `AgentRun` protocol: POST /runs ->
start, GET events -> events, POST cards -> answer, GET run -> state. A rejected
card answer (`CardNotPending`) becomes HTTP 409. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from agent_eval.protocol import CardNotPending
from examples.toy_agent.agent import BUGS, ToyAgent


class Handler(BaseHTTPRequestHandler):
    agent: ToyAgent
    ROUTES = {
        ("POST", re.compile(r"^/runs$")): "start",
        ("GET", re.compile(r"^/runs/([^/]+)$")): "run_state",
        ("GET", re.compile(r"^/runs/([^/]+)/events$")): "events",
        ("POST", re.compile(r"^/runs/([^/]+)/cards/([^/]+)$")): "answer_card"}

    def log_message(self, fmt: str, *args: Any) -> None:  # keep the test output quiet
        if os.environ.get("TOY_AGENT_LOG"):
            super().log_message(fmt, *args)

    def do_GET(self) -> None: self._dispatch("GET")
    def do_POST(self) -> None: self._dispatch("POST")

    def _dispatch(self, method: str) -> None:
        url = urlparse(self.path)
        for (verb, pattern), name in self.ROUTES.items():
            match = pattern.match(url.path)
            if verb == method and match:
                query = {k: v[0] for k, v in parse_qs(url.query).items()}
                code, body = getattr(self, name)(*match.groups(), query=query, body=self._json_body())
                return self._send(code, body)
        self._send(404, {"error": "no such route"})

    def _json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(length) or b"{}") if length else {}

    def _send(self, code: int, body: dict[str, Any]) -> None:
        payload = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def start(self, *, query: dict[str, str], body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        if not isinstance(body.get("task"), str):
            return 400, {"error": "body needs a string 'task'"}
        return 201, {"run_id": self.agent.start(body["task"], body.get("context") or {}).run_id}

    def run_state(self, run_id: str, **_: Any) -> tuple[int, dict[str, Any]]:
        run = self.agent.get(run_id)
        return (404, {"error": "unknown run"}) if run is None else (200, run.state())

    def events(self, run_id: str, *, query: dict[str, str], **_: Any) -> tuple[int, dict[str, Any]]:
        run = self.agent.get(run_id)
        if run is None:
            return 404, {"error": "unknown run"}
        events, done = run.events(int(query.get("after", 0)))
        return 200, {"events": events, "done": done}

    def answer_card(self, run_id: str, card_id: str, *, body: dict[str, Any], **_: Any) -> tuple[int, dict[str, Any]]:
        run = self.agent.get(run_id)
        if run is None:
            return 404, {"error": "unknown run"}
        try:
            return 200, run.answer(card_id, str(body.get("choice", "")))
        except CardNotPending as exc:
            return 409, {"error": str(exc)}


def make_server(host: str = "127.0.0.1", port: int = 8765, bug: str | None = None) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"agent": ToyAgent(bug)})
    return ThreadingHTTPServer((host, port), handler)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the toy agent.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--bug", default=os.environ.get("TOY_AGENT_BUG") or None, choices=BUGS)
    args = parser.parse_args(argv)
    server = make_server(args.host, args.port, args.bug)
    print(f"toy agent listening on http://{args.host}:{args.port} (bug: {args.bug or 'none'})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0
