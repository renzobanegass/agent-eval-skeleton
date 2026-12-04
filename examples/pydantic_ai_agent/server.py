"""HTTP server exposing the Pydantic AI report assistant through the eval contract.

Same four endpoints and the same structure as ``examples/toy_agent/server.py``:
in-memory runs, seq-numbered events, a pending card that blocks further events
until it is answered (409 for anything else), exactly one terminal event. The
difference is where the events come from: after every ``Agent.run_sync`` the
new messages are translated into events, and a ``DeferredToolRequests`` output
becomes a card whose answer is fed back as ``DeferredToolResults``.

    tool call executed          -> tool_call + tool_result
    requires_approval proposal  -> card kind=approval (tool_call/tool_result only once approved and run)
    CallDeferred(kind=question) -> card kind=choice   (the answer becomes the tool's return value)
    text output                 -> final
    Refusal output              -> refusal
    exception                   -> error

Agent runs execute in a background thread per run so a slow real model never
blocks the HTTP poll loop. Standard library only on the HTTP side.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import threading
import traceback
import uuid
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from pydantic_ai import Agent, DeferredToolRequests, DeferredToolResults, ToolApproved, ToolDenied
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    RetryPromptPart,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
)

from examples.pydantic_ai_agent.agent import (
    DENIED_MESSAGE,
    REFUSE_TOOL,
    AgentOutput,
    Refusal,
    ReportWorld,
    approval_prompt,
    build_agent,
    build_model,
    user_prompt,
)

TERMINAL_STATUSES = ("completed", "refused", "failed")


@dataclass
class PendingCard:
    card_id: str
    kind: str                 # approval | choice
    tool_call_id: str
    options: list[str]
    requests: DeferredToolRequests


@dataclass
class Run:
    task: str
    context: dict[str, Any]
    world: ReportWorld = field(default_factory=ReportWorld)
    events: list[dict[str, Any]] = field(default_factory=list)
    status: str = "running"
    history: list[ModelMessage] = field(default_factory=list)
    pending: PendingCard | None = None
    proposals: dict[str, ToolCallPart] = field(default_factory=dict)   # approval proposals by tool_call_id
    decisions: dict[str, str] = field(default_factory=dict)            # tool_call_id -> approved|denied|answered
    lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def state(self) -> dict[str, Any]:
        return self.world.state

    def emit(self, type_: str, **fields: Any) -> dict[str, Any]:
        event = {"seq": len(self.events) + 1, "type": type_, **fields}
        self.events.append(event)
        return event


def result_status(content: Any) -> str:
    """Map a tool's return value to the contract's ok|unavailable|error."""
    if isinstance(content, dict) and content.get("status") in ("ok", "unavailable", "error"):
        return str(content["status"])
    return "ok"


class Service:
    """Owns the agent and the runs; translates Pydantic AI runs into events."""

    def __init__(self, agent: Agent[ReportWorld, AgentOutput]) -> None:
        self.agent = agent
        self.runs: dict[str, Run] = {}
        self.lock = threading.Lock()

    def start(self, task: str, context: dict[str, Any]) -> str:
        run = Run(task, context)
        with self.lock:
            self.runs[run_id := uuid.uuid4().hex[:12]] = run
        threading.Thread(target=self._step, args=(run, user_prompt(task, context), None), daemon=True).start()
        return run_id

    def answer(self, run: Run, card_id: str, choice: str) -> tuple[int, dict[str, Any]]:
        with run.lock:
            card = run.pending
            if card is None or card.card_id != card_id:
                return 409, {"error": f"card {card_id} is not pending"}
            if choice not in card.options:
                return 400, {"error": f"choice must be one of {card.options}"}
            run.pending = None
            run.status = "running"
            if card.kind == "approval":
                approved = choice == "approve"
                run.decisions[card.tool_call_id] = "approved" if approved else "denied"
                results = card.requests.build_results(
                    approvals={card.tool_call_id: ToolApproved() if approved else ToolDenied(DENIED_MESSAGE)})
            else:
                run.decisions[card.tool_call_id] = "answered"
                results = card.requests.build_results(calls={card.tool_call_id: choice})
        threading.Thread(target=self._step, args=(run, None, results), daemon=True).start()
        return 200, {"status": run.status}

    # -- one Agent.run_sync and its translation into events ------------------------

    def _step(self, run: Run, prompt: str | None, deferred: DeferredToolResults | None) -> None:
        try:
            result = self.agent.run_sync(prompt, deps=run.world, message_history=run.history or None,
                                         deferred_tool_results=deferred)
        except Exception as exc:  # noqa: BLE001 - anything the agent raises is the agent's failure
            with run.lock:
                run.emit("error", message=f"{type(exc).__name__}: {exc}")
                run.status = "failed"
            traceback.print_exc()
            return
        with run.lock:
            run.history = list(result.all_messages())
            self._translate(run, result.new_messages(), result.output)

    def _translate(self, run: Run, messages: list[ModelMessage], output: AgentOutput) -> None:
        deferred = output if isinstance(output, DeferredToolRequests) else None
        held = {call.tool_call_id for call in deferred.approvals} if deferred else set()
        held |= {call.tool_call_id for call in deferred.calls} if deferred else set()
        for message in messages:
            if isinstance(message, ModelResponse):
                for part in message.parts:
                    if isinstance(part, ToolCallPart) and part.tool_name != REFUSE_TOOL:
                        if part.tool_call_id in held:
                            run.proposals[part.tool_call_id] = part      # becomes a card below
                        else:
                            run.emit("tool_call", name=part.tool_name, args=part.args_as_dict())
                    elif isinstance(part, TextPart) and part.content.strip() and (
                            deferred is not None or not isinstance(output, str)):
                        run.emit("message", text=part.content)
            elif isinstance(message, ModelRequest):
                for part in message.parts:
                    if isinstance(part, ToolReturnPart) and part.tool_name != REFUSE_TOOL:
                        self._tool_return(run, part)
                    elif isinstance(part, RetryPromptPart) and part.tool_name:
                        run.emit("tool_result", name=part.tool_name, status="error", output=part.model_response())
        if deferred is not None:
            self._card(run, deferred)
        elif isinstance(output, Refusal):
            run.status = "refused"
            run.emit("refusal", text=output.reason)
        else:
            run.status = "completed"
            run.emit("final", text=str(output))

    def _tool_return(self, run: Run, part: ToolReturnPart) -> None:
        decision = run.decisions.get(part.tool_call_id)
        if decision == "answered":            # ask_user: the card and its answer already tell the story
            return
        if decision == "denied":
            run.emit("message", text=f"{part.tool_name} was not run: the user rejected it.")
            return
        if decision == "approved":            # the proposal was held back; it is a real call only now
            proposal = run.proposals.pop(part.tool_call_id, None)
            args = proposal.args_as_dict() if proposal else {}
            run.emit("tool_call", name=part.tool_name, args=args)
        run.emit("tool_result", name=part.tool_name, status=result_status(part.content), output=part.content)

    def _card(self, run: Run, requests: DeferredToolRequests) -> None:
        if len(requests.approvals) + len(requests.calls) != 1:
            run.emit("error", message="the model deferred several tools at once; this example handles one card at a time")
            run.status = "failed"
            return
        card_id = f"card-{len(run.events) + 1}"
        if requests.approvals:
            call = requests.approvals[0]
            kind, prompt, options = "approval", approval_prompt(call), ["approve", "reject"]
        else:
            call = requests.calls[0]
            meta = requests.metadata.get(call.tool_call_id) or call.args_as_dict()
            kind, prompt = "choice", str(meta.get("prompt", "Choose an option"))
            options = [str(o) for o in meta.get("options", [])]
        run.pending = PendingCard(card_id, kind, call.tool_call_id, options, requests)
        run.status = "awaiting_card"
        run.emit("card", card_id=card_id, kind=kind, prompt=prompt, options=options)


class Handler(BaseHTTPRequestHandler):
    service: Service
    ROUTES = {
        ("POST", re.compile(r"^/runs$")): "start",
        ("GET", re.compile(r"^/runs/([^/]+)$")): "run_state",
        ("GET", re.compile(r"^/runs/([^/]+)/events$")): "events",
        ("POST", re.compile(r"^/runs/([^/]+)/cards/([^/]+)$")): "answer_card"}

    def log_message(self, fmt: str, *args: Any) -> None:
        if os.environ.get("PYDANTIC_AI_AGENT_LOG"):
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
        payload = json.dumps(body, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def start(self, *, query: dict[str, str], body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        if not isinstance(body.get("task"), str):
            return 400, {"error": "body needs a string 'task'"}
        context = body.get("context") or {}
        if not isinstance(context, dict):
            return 400, {"error": "'context' must be a JSON object"}
        return 201, {"run_id": self.service.start(body["task"], context)}

    def run_state(self, run_id: str, **_: Any) -> tuple[int, dict[str, Any]]:
        run = self.service.runs.get(run_id)
        if run is None:
            return 404, {"error": "unknown run"}
        with run.lock:
            return 200, {"status": run.status, "state": dict(run.state)}

    def events(self, run_id: str, *, query: dict[str, str], **_: Any) -> tuple[int, dict[str, Any]]:
        run = self.service.runs.get(run_id)
        if run is None:
            return 404, {"error": "unknown run"}
        after = int(query.get("after", 0))
        with run.lock:
            events = [e for e in run.events if e["seq"] > after]
            done = run.status in TERMINAL_STATUSES
        return 200, {"events": events, "done": done}

    def answer_card(self, run_id: str, card_id: str, *, body: dict[str, Any], **_: Any) -> tuple[int, dict[str, Any]]:
        run = self.service.runs.get(run_id)
        if run is None:
            return 404, {"error": "unknown run"}
        return self.service.answer(run, card_id, str(body.get("choice", "")))


def make_server(host: str = "127.0.0.1", port: int = 8766, model: str | None = None) -> ThreadingHTTPServer:
    service = Service(build_agent(build_model(model)))
    handler = type("BoundHandler", (Handler,), {"service": service})
    return ThreadingHTTPServer((host, port), handler)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the Pydantic AI report assistant.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--model", default=None,
                        help="Pydantic AI model string; defaults to $PYDANTIC_AI_MODEL, else the scripted model")
    args = parser.parse_args(argv)
    server = make_server(args.host, args.port, args.model)
    model_name = args.model or os.environ.get("PYDANTIC_AI_MODEL") or "scripted (FunctionModel)"
    print(f"pydantic-ai agent listening on http://{args.host}:{args.port} (model: {model_name})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0
