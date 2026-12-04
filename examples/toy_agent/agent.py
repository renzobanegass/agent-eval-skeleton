"""A tiny scripted "report assistant", usable in-process or behind the HTTP server.

It is not an LLM agent: a generator plays the agent's turn-by-turn script, calls
fake tools, pauses on cards and resumes with the user's answer. `ToyAgent`
implements the `Agent` protocol from agent_eval/protocol.py, so the harness can
drive it directly; examples/toy_agent/server.py exposes the same object over the
HTTP contract. Deliberate bugs can be switched on so the fixtures have something
to catch:

  unavailable_as_empty  treat a tool result with status "unavailable" as empty data
  publish_invalid       ignore a failed artifact validation and publish anyway
  duplicate_answer      emit the final answer twice after a card resume (retry bug)
  unexpected_card       ask a question the fixtures never anticipated
  replay_mismatch       re-fetching events from after=0 omits the cards already answered
  retry_duplicates      a second answer to the same card re-runs the continuation
"""

from __future__ import annotations

import os
import threading
import uuid
from dataclasses import dataclass, field
from typing import Any, Generator

from agent_eval.protocol import CardNotPending

BUGS = ("unavailable_as_empty", "publish_invalid", "duplicate_answer", "unexpected_card",
        "replay_mismatch", "retry_duplicates")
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
class ToyRun:
    """One run; implements `AgentRun`. Thread-safe, so the HTTP server can share it."""

    run_id: str
    task: str
    context: dict[str, Any]
    bug: str | None
    events_log: list[dict[str, Any]] = field(default_factory=list)
    run_state: dict[str, Any] = field(default_factory=lambda: {"published_count": 0})
    status: str = "running"
    pending_card: str | None = None
    script: Generator[dict[str, Any], str, None] | None = None
    last_resume: tuple[str, list[dict[str, Any]]] | None = None  # card answered, events it produced
    lock: threading.Lock = field(default_factory=threading.Lock)

    # -- script helpers -------------------------------------------------------
    def emit(self, type_: str, **fields: Any) -> dict[str, Any]:
        event = {"seq": len(self.events_log) + 1, "type": type_, **fields}
        self.events_log.append(event)
        return event

    def call_tool(self, name: str, args: dict[str, Any]) -> tuple[str, Any]:
        self.emit("tool_call", name=name, args=args)
        status, output = fake_tool(name, args)
        self.emit("tool_result", name=name, status=status, output=output)
        return status, output

    def card(self, kind: str, prompt: str, options: list[str]) -> dict[str, Any]:
        card_id = f"card-{len(self.events_log) + 1}"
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

    @property
    def done(self) -> bool:
        return self.status in ("completed", "refused")

    # -- AgentRun protocol ----------------------------------------------------
    def events(self, after: int) -> tuple[list[dict[str, Any]], bool]:
        with self.lock:
            events = [e for e in self.events_log if e["seq"] > after]
            if self.bug == "replay_mismatch" and after == 0 and self.done:
                # The persisted log forgot the cards it already resolved, and renumbers.
                events = [{**e, "seq": i + 1} for i, e in enumerate(e for e in events if e["type"] != "card")]
            return events, self.done

    def answer(self, card_id: str, choice: str) -> dict[str, Any]:
        with self.lock:
            if self.pending_card != card_id:
                if self.bug == "retry_duplicates" and self.last_resume and self.last_resume[0] == card_id:
                    self._rerun_continuation()
                    return {"status": self.status}
                raise CardNotPending(f"card {card_id} is not pending")
            self.pending_card = None
            start = len(self.events_log)
            self.advance(choice)
            self.last_resume = (card_id, [e for e in self.events_log[start:] if e["type"] != "card"])
            return {"status": self.status}

    def state(self) -> dict[str, Any]:
        with self.lock:
            return {"status": self.status, "state": dict(self.run_state)}

    def _rerun_continuation(self) -> None:
        """The retry_duplicates bug: redo what the first answer did, side effects included."""
        assert self.last_resume is not None
        for event in self.last_resume[1]:
            if event["type"] == "tool_call" and event["name"] == "publish_report":
                self.run_state["published_count"] += 1
            self.emit(event["type"], **{k: v for k, v in event.items() if k not in ("seq", "type")})


def agent_script(run: ToyRun) -> Generator[dict[str, Any], str, None]:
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
    run.run_state.update(published_count=run.run_state["published_count"] + 1,
                         last_report=report_id, last_audience=audience)
    run.finish("final", f"Published {report_id} (audience: {audience}).")
    if bug == "duplicate_answer":  # a transport retry re-sends the answer it already gave
        run.emit("final", text=f"Published {report_id} (audience: {audience}).")


class ToyAgent:
    """Implements `Agent`. `bug` is one of BUGS or None for the healthy agent."""

    def __init__(self, bug: str | None = None) -> None:
        if bug and bug not in BUGS:
            raise ValueError(f"unknown bug {bug!r}; choose from {BUGS}")
        self.bug = bug or None
        self.runs: dict[str, ToyRun] = {}
        self._lock = threading.Lock()

    def start(self, task: str, context: dict[str, Any]) -> ToyRun:
        run = ToyRun(uuid.uuid4().hex[:12], task, context, self.bug)
        run.script = agent_script(run)
        with self._lock:
            self.runs[run.run_id] = run
        run.advance()
        return run

    def get(self, run_id: str) -> ToyRun | None:
        with self._lock:
            return self.runs.get(run_id)


def from_env() -> ToyAgent:
    """Factory for `--agent examples.toy_agent:from_env`: reads TOY_AGENT_BUG."""
    return ToyAgent(os.environ.get("TOY_AGENT_BUG") or None)
