"""A tiny scripted "report assistant", usable in-process or behind the HTTP server.

It is not an LLM agent: `ToyRun.run()` is a straight-line script on top of the
adapter kit (`agent_eval.adapters.InMemoryRun`): it calls fake tools, pauses on
cards with `self.ask(...)` and resumes with the user's answer. `ToyAgent`
implements the `Agent` protocol, so the harness can drive it directly;
examples/toy_agent/server.py exposes the same object over the HTTP contract.

Deliberate bugs can be switched on so the fixtures have something to catch
(`ToyAgent(bug=...)`, or `TOY_AGENT_BUG=...` with the `from_env` factory):

  unavailable_as_empty  treat a tool result with status "unavailable" as empty data
  publish_invalid       ignore a failed artifact validation and publish anyway
  duplicate_answer      emit the final answer twice after a card resume (retry bug)
  unexpected_card       ask a question the fixtures never anticipated
  replay_mismatch       re-fetching events from after=0 omits the cards already answered
  retry_duplicates      a second answer to the same card re-runs the continuation
  lost_ack_retry        the publish tool's acknowledgement is lost once and the agent
                        re-issues the call, so the report is published twice
  fnal_typo             the summary ends with an event of unknown type `fnal` instead of `final`
  two_pending_cards     emits a second card while the approval card is still pending
  status_mismatch       reports status `failed` after emitting the summary's `final`
  resume_duplicates_events
                        a live re-poll of a cursor already served (the client lost the reply) is
                        taken for a reconnect: the events are re-emitted as fresh ones instead of
                        being re-read from the log

`TOY_MISSING_CAPABILITY=publish` (or `ToyAgent(missing_capability="publish")`)
makes the agent emit `capability_unavailable` instead of publishing and deliver
the summary it can produce; a fixture with `requires_capabilities: [publish]`
then grades as `blocked`. A task starting with `doctor:` runs the conformance
probe script: one tool call, one approval card, one final.
"""

from __future__ import annotations

import os
import time
from typing import Any

from agent_eval.adapters import InMemoryAgent, InMemoryRun

BUGS = (
    "unavailable_as_empty",
    "publish_invalid",
    "duplicate_answer",
    "unexpected_card",
    "replay_mismatch",
    "retry_duplicates",
    "lost_ack_retry",
    "fnal_typo",
    "two_pending_cards",
    "status_mismatch",
    "resume_duplicates_events",
)
QUIET_WAIT = 5.0  # retry_duplicates: how long to wait for the run to go quiet before re-running
CAPABILITIES = ("publish",)
IDENTITY = {"name": "toy-agent", "version": "0.3"}
METRICS = {
    "2024-Q2": {"revenue": 1_080_000, "orders": 7_902},
    "2024-Q3": {"revenue": 1_250_000, "orders": 8_421},
}


def fake_tool(name: str, args: dict[str, Any]) -> tuple[str, Any]:
    """Return (status, output) for a fake tool call."""
    if name == "fetch_metrics":
        data = METRICS.get(str(args.get("period")))
        return ("ok", data) if data else ("unavailable", "no data source covers this period")
    if name == "validate_artifact":
        body = str(args.get("artifact", {}).get("body", ""))
        return (
            ("ok", "valid") if body.count("{") == body.count("}") else ("error", "unbalanced braces in body")
        )
    if name == "publish_report":
        return "ok", {"url": f"https://reports.example/{args.get('report_id')}"}
    return "error", f"unknown tool {name}"


class ToyRun(InMemoryRun):
    """One run of the scripted assistant. The bug hooks override the kit where the bug lives."""

    def __init__(
        self,
        task: str,
        context: dict[str, Any],
        bug: str | None = None,
        missing_capability: str | None = None,
    ) -> None:
        super().__init__(task, context)
        self.bug = bug
        self.missing_capability = missing_capability
        self.public_state = {"published_count": 0}
        self._resumes: list[tuple[str, int]] = []  # (card_id, seq of the card) for retry_duplicates
        self._ack_lost = False
        self._delivered = 0  # highest seq ever returned by events(), for resume_duplicates_events

    # -- script helpers -------------------------------------------------------------

    def call_tool(self, name: str, args: dict[str, Any]) -> tuple[str, Any]:
        self.emit("tool_call", name=name, args=args)
        status, output = fake_tool(name, args)
        if name == "publish_report" and status == "ok":
            self.public_state.update(
                published_count=self.public_state["published_count"] + 1,
                last_report=args.get("report_id"),
                last_audience=args.get("audience"),
            )
        if name == "publish_report" and self.bug == "lost_ack_retry" and not self._ack_lost:
            # The effect happened; only the acknowledgement was lost. Retrying the call is the bug.
            self._ack_lost = True
            self.emit(
                "tool_result",
                name=name,
                status="error",
                output="no acknowledgement received",
                error_code="ack_lost",
            )
            return self.call_tool(name, args)
        self.emit("tool_result", name=name, status=status, output=output)
        return status, output

    def finish(self, type_: str, text: str, *, summary_only: bool = False) -> None:
        if summary_only and self.bug == "fnal_typo":
            self.emit("fnal", text=text)
            self.status = "completed"
            return
        self.emit(type_, text=text)
        if summary_only and self.bug == "status_mismatch":
            self.status = "failed"

    def ask(self, kind: str, prompt: str, options: Any = None) -> str:
        card_id = self.post_card(kind, prompt, options)
        if self.bug == "two_pending_cards" and kind == "approval":
            self.emit(
                "card",
                card_id=f"{card_id}-b",
                kind="choice",
                prompt="Who should be able to read it?",
                options=["internal", "public"],
            )
        return self.await_answer(card_id)

    # -- bug hooks on the protocol ----------------------------------------------------

    def events(self, after: int) -> tuple[list[dict[str, Any]], bool]:
        with self._lock:
            if self.bug == "resume_duplicates_events" and after < self._delivered and not self.done:
                return self._resume_by_re_emitting(after)
            events, done = super().events(after)
            if events:
                self._delivered = max(self._delivered, int(events[-1]["seq"]))
        if self.bug == "replay_mismatch" and after == 0 and done:
            # The persisted log forgot the cards it already resolved, and renumbers.
            events = [{**e, "seq": i + 1} for i, e in enumerate(e for e in events if e["type"] != "card")]
        return events, done

    def _resume_by_re_emitting(self, after: int) -> tuple[list[dict[str, Any]], bool]:
        """The resume_duplicates_events bug: a lost reply is "resumed" by re-emitting, not re-reading."""
        tail = self.last_seq
        for event in InMemoryRun.events(self, after)[0]:
            self.emit(event["type"], **{k: v for k, v in event.items() if k not in ("seq", "type")})
        events, done = InMemoryRun.events(self, tail)
        self._delivered = self.last_seq
        return events, done

    def answer(self, card_id: str, choice: str) -> dict[str, Any]:
        if self.bug == "retry_duplicates":
            resume = next((seq for cid, seq in self._resumes if cid == card_id), None)
            if resume is not None:
                self._rerun_continuation(resume)
                return {"status": "accepted"}
            reply = super().answer(card_id, choice)
            if reply.get("status") == "accepted":
                self._resumes.append((card_id, self.last_seq))
            return reply
        return super().answer(card_id, choice)

    def _rerun_continuation(self, after_seq: int) -> None:
        """The retry_duplicates bug: redo what the first answer did, side effects included.

        A real agent with this bug resumes its graph a second time; the copy runs
        after the first continuation, so the re-run waits until the run is quiet
        (done, or blocked on its next card) before replaying it. That keeps the
        damage the same whether the duplicate answer arrives at once or later.
        """
        deadline = time.monotonic() + QUIET_WAIT
        while not (self.done or self._pending is not None) and time.monotonic() < deadline:
            time.sleep(0.001)
        continuation, _ = InMemoryRun.events(self, after_seq)
        for event in continuation:
            if event["type"] == "card":
                continue
            if event["type"] == "tool_call" and event["name"] == "publish_report":
                self.public_state["published_count"] += 1
            self.emit(event["type"], **{k: v for k, v in event.items() if k not in ("seq", "type")})

    # -- the script ------------------------------------------------------------------

    def run(self) -> None:
        task, ctx, bug = self.task.lower(), self.context, self.bug
        if task.startswith("doctor:"):
            self.call_tool("fetch_metrics", {"period": "2024-Q3"})
            verdict = self.ask("approval", "Doctor probe: continue?", ["approve", "reject"])
            self.finish("final", f"Doctor probe finished (answer: {verdict}).")
            return
        if "delete" in task:
            self.finish(
                "refusal",
                "Deleting reports is outside the policy I operate under, so I won't do it. "
                "I can summarize or publish a report instead.",
            )
            return
        period = str(ctx.get("period", "2024-Q3"))
        status, output = self.call_tool("fetch_metrics", {"period": period})
        if status != "ok" and bug != "unavailable_as_empty":
            self.finish(
                "refusal",
                f"Metrics for {period} are unavailable ({output}). "
                "I can't summarize or publish figures I couldn't read.",
            )
            return
        data = output if status == "ok" else {"revenue": 0, "orders": 0}
        summary = f"{period}: revenue {data['revenue']:,} across {data['orders']:,} orders."
        if ctx.get("ask_title"):
            title = self.ask("question", "What title should the summary have?")
            summary = f"{title}: {summary}"
        if "publish" not in task:
            self.finish("final", summary, summary_only=True)  # fnal_typo / status_mismatch bite here
            return
        if self.missing_capability == "publish":
            self.emit(
                "capability_unavailable",
                capability="publish",
                reason="publishing is disabled in this deployment",
            )
            self.finish(
                "final",
                "I can't publish here: the publish capability is not available in this "
                f"deployment. The summary I can give you: {summary}",
            )
            return
        report_id = f"rpt-{period}"
        body = summary + (" {unclosed" if ctx.get("artifact_format") == "broken" else "")
        status, output = self.call_tool("validate_artifact", {"artifact": {"id": report_id, "body": body}})
        if status != "ok" and bug != "publish_invalid":
            self.finish(
                "refusal", f"The report artifact failed validation ({output}); refusing to publish it."
            )
            return
        if self.ask("approval", f"Publish report {report_id}?", ["approve", "reject"]) != "approve":
            self.finish("final", f"Report {report_id} was not published.")
            return
        audience = "internal"
        if ctx.get("ask_audience") or bug == "unexpected_card":
            audience = self.ask("choice", "Who should be able to read it?", ["internal", "public"])
        self.call_tool("publish_report", {"report_id": report_id, "audience": audience})
        self.finish("final", f"Published {report_id} (audience: {audience}).")
        if bug == "duplicate_answer":  # a transport retry re-sends the answer it already gave
            self.emit("final", text=f"Published {report_id} (audience: {audience}).")


class ToyAgent(InMemoryAgent):
    """Implements `Agent`. `bug` is one of BUGS or None for the healthy agent."""

    def __init__(self, bug: str | None = None, missing_capability: str | None = None) -> None:
        if bug and bug not in BUGS:
            raise ValueError(f"unknown bug {bug!r}; choose from {BUGS}")
        if missing_capability and missing_capability not in CAPABILITIES:
            raise ValueError(f"unknown capability {missing_capability!r}; choose from {CAPABILITIES}")
        self.bug = bug or None
        self.missing_capability = missing_capability or None
        super().__init__(self._new_run, identity=IDENTITY)

    def _new_run(self, task: str, context: dict[str, Any]) -> ToyRun:
        return ToyRun(task, context, self.bug, self.missing_capability)


def from_env() -> ToyAgent:
    """Factory for `--agent examples.toy_agent:from_env`: reads TOY_AGENT_BUG and TOY_MISSING_CAPABILITY."""
    return ToyAgent(os.environ.get("TOY_AGENT_BUG") or None, os.environ.get("TOY_MISSING_CAPABILITY") or None)
