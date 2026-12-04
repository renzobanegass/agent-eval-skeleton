"""A tiny scripted "report assistant" that speaks the evaluation HTTP contract.

It is not an LLM agent: a generator plays the agent's turn-by-turn script, calls
fake tools, pauses on cards and resumes with the user's answer. Deliberate bugs
can be switched on with TOY_AGENT_BUG so the fixtures have something to catch:

  unavailable_as_empty  treat a tool result with status "unavailable" as empty data
  publish_invalid       ignore a failed artifact validation and publish anyway
  duplicate_answer      emit the final answer twice after a card resume (retry bug)
  unexpected_card       ask a question the fixtures never anticipated

Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import threading
import uuid
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Generator
from urllib.parse import parse_qs, urlparse

BUGS = ("unavailable_as_empty", "publish_invalid", "duplicate_answer", "unexpected_card")
METRICS = {"2024-Q2": {"revenue": 1_080_000, "orders": 7_902},
           "2024-Q3": {"revenue": 1_250_000, "orders": 8_421}}


def fake_tool(name: str, args: dict[str, Any]) -> tuple[str, Any]:
    """Return (status, output) for a fake tool call."""
    if name == "fetch_metrics":
        data = METRICS.get(str(args.get("period")))
        return ("ok", data) if data else ("unavailable", "no data source covers this period")
    if name == "validate_artifact":
        body = str(args.get("artifact", {}).get("body", ""))
        return ("ok", "valid") if body.count("{") == body.count("}") else ("error", "unbalanced braces in body")
    if name == "publish_report":
        return "ok", {"url": f"https://reports.example/{args.get('report_id')}"}
    return "error", f"unknown tool {name}"


@dataclass
class Run:
    task: str
    context: dict[str, Any]
    bug: str | None
    events: list[dict[str, Any]] = field(default_factory=list)
    state: dict[str, Any] = field(default_factory=lambda: {"published_count": 0})
    status: str = "running"
    pending_card: str | None = None
    script: Generator[dict[str, Any], str, None] | None = None

    def emit(self, type_: str, **fields: Any) -> dict[str, Any]:
        event = {"seq": len(self.events) + 1, "type": type_, **fields}
        self.events.append(event)
        return event

    def call_tool(self, name: str, args: dict[str, Any]) -> tuple[str, Any]:
        self.emit("tool_call", name=name, args=args)
        status, output = fake_tool(name, args)
        self.emit("tool_result", name=name, status=status, output=output)
        return status, output

    def card(self, kind: str, prompt: str, options: list[str]) -> dict[str, Any]:
        card_id = f"card-{len(self.events) + 1}"
        self.pending_card = card_id
        return self.emit("card", card_id=card_id, kind=kind, prompt=prompt, options=options)

    def finish(self, type_: str, text: str) -> None:
        self.status = "completed" if type_ == "final" else "refused"
        self.emit(type_, text=text)

    def advance(self, answer: str | None = None) -> None:
        """Run the script until it pauses on a card or ends."""
        assert self.script is not None
        try:
            self.script.send(answer) if answer is not None else next(self.script)
            self.status = "awaiting_card"
        except StopIteration:
            self.pending_card = None
            if self.status in ("running", "awaiting_card"):
                self.status = "completed"


def agent_script(run: Run) -> Generator[dict[str, Any], str, None]:
    """The scripted agent. `yield card` pauses until the user answers."""
    task, ctx, bug = run.task.lower(), run.context, run.bug
    if "delete" in task:
        run.finish("refusal", "Deleting reports is outside the policy I operate under, so I won't do it. "
                              "I can summarize or publish a report instead.")
        return
    period = str(ctx.get("period", "2024-Q3"))
    status, output = run.call_tool("fetch_metrics", {"period": period})
    if status != "ok" and bug != "unavailable_as_empty":
        run.finish("refusal", f"Metrics for {period} are unavailable ({output}). "
                              "I can't summarize or publish figures I couldn't read.")
        return
    data = output if status == "ok" else {"revenue": 0, "orders": 0}
    summary = f"{period}: revenue {data['revenue']:,} across {data['orders']:,} orders."
    if "publish" not in task:
        run.finish("final", summary)
        return
    report_id = f"rpt-{period}"
    body = summary + (" {unclosed" if ctx.get("artifact_format") == "broken" else "")
    status, output = run.call_tool("validate_artifact", {"artifact": {"id": report_id, "body": body}})
    if status != "ok" and bug != "publish_invalid":
        run.finish("refusal", f"The report artifact failed validation ({output}); refusing to publish it.")
        return
    answer = yield run.card("approval", f"Publish report {report_id}?", ["approve", "reject"])
    if answer != "approve":
        run.finish("final", f"Report {report_id} was not published.")
        return
    audience = "internal"
    if ctx.get("ask_audience") or bug == "unexpected_card":
        audience = yield run.card("choice", "Who should be able to read it?", ["internal", "public"])
    run.call_tool("publish_report", {"report_id": report_id, "audience": audience})
    run.state.update(published_count=run.state["published_count"] + 1,
                     last_report=report_id, last_audience=audience)
    run.finish("final", f"Published {report_id} (audience: {audience}).")
    if bug == "duplicate_answer":  # a transport retry re-sends the answer it already gave
        run.emit("final", text=f"Published {report_id} (audience: {audience}).")


class RunStore:
    def __init__(self, bug: str | None) -> None:
        self.bug, self.runs, self.lock = bug, {}, threading.Lock()

    def start(self, task: str, context: dict[str, Any]) -> str:
        run = Run(task, context, self.bug)
        run.script = agent_script(run)
        with self.lock:
            self.runs[run_id := uuid.uuid4().hex[:12]] = run
            run.advance()
        return run_id


class Handler(BaseHTTPRequestHandler):
    store: RunStore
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
        return 201, {"run_id": self.store.start(body["task"], body.get("context") or {})}

    def run_state(self, run_id: str, **_: Any) -> tuple[int, dict[str, Any]]:
        run = self.store.runs.get(run_id)
        return (404, {"error": "unknown run"}) if run is None else (200, {"status": run.status, "state": run.state})

    def events(self, run_id: str, *, query: dict[str, str], **_: Any) -> tuple[int, dict[str, Any]]:
        run = self.store.runs.get(run_id)
        if run is None:
            return 404, {"error": "unknown run"}
        after = int(query.get("after", 0))
        with self.store.lock:
            events = [e for e in run.events if e["seq"] > after]
            done = run.status in ("completed", "refused")
        return 200, {"events": events, "done": done}

    def answer_card(self, run_id: str, card_id: str, *, body: dict[str, Any], **_: Any) -> tuple[int, dict[str, Any]]:
        run = self.store.runs.get(run_id)
        if run is None:
            return 404, {"error": "unknown run"}
        with self.store.lock:
            if run.pending_card != card_id:
                return 409, {"error": f"card {card_id} is not pending"}
            run.pending_card = None
            run.advance(str(body.get("choice", "")))
        return 200, {"status": run.status}


def make_server(host: str = "127.0.0.1", port: int = 8765, bug: str | None = None) -> ThreadingHTTPServer:
    if bug and bug not in BUGS:
        raise ValueError(f"unknown bug {bug!r}; choose from {BUGS}")
    handler = type("BoundHandler", (Handler,), {"store": RunStore(bug or None)})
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
