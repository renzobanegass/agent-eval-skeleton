"""Drive one fixture against the agent: start, poll, answer bound cards, record, judge.

Two durability probes live here as well. Every run is re-fetched from `after=0`
once it is done (`Transcript.replay`), and a fixture that opts into the
`retry_card_answer` fault has each card answer re-sent once, as a client retry
would, at the next point where the agent is quiet (its next card or its end).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from agent_eval.fixtures import Fixture
from agent_eval.judge import Judge
from agent_eval.protocol import Agent, AgentError, AgentRun, CardNotPending
from agent_eval.report import AttemptResult, FixtureResult, decide_status
from agent_eval.simulated_user import SimulatedUser
from agent_eval.transcript import Finding, Transcript

RETRY_FAULT = "retry_card_answer"


@dataclass(frozen=True)
class RunOptions:
    timeout: float = 30.0
    poll_interval: float = 0.05
    settle: float = 0.2  # how long to watch for stray events after an injected retry


def _ingest(transcript: Transcript, events: list[dict[str, Any]], seen: int) -> int:
    for event in events:
        transcript.events.append(event)
        seen = max(seen, int(event.get("seq", seen)))
    return seen


def _retry_answer(run: AgentRun, transcript: Transcript, card_id: str, choice: str,
                  seen: int, options: RunOptions) -> int:
    """Re-send an answer the agent already accepted, then watch for events it should not emit."""
    try:
        reply = run.answer(card_id, choice)
        rejected, reaction = reply.get("status") == "rejected", f"accepted: {reply}"
    except CardNotPending as exc:
        rejected, reaction = True, f"rejected: {exc}"
    extra: list[dict[str, Any]] = []
    end = time.monotonic() + options.settle
    while True:
        events, _ = run.events(after=seen)
        extra.extend(events)
        seen = _ingest(transcript, events, seen)
        if time.monotonic() > end:
            break
        time.sleep(options.poll_interval)
    transcript.retries.append({"card_id": card_id, "choice": choice, "rejected": rejected,
                               "reaction": reaction, "extra_event_seqs": [e.get("seq") for e in extra]})
    return seen


def record_run(agent: Agent, fixture: Fixture, options: RunOptions) -> Transcript:
    """Run the fixture to completion (or to the first unexpected card) and record it."""
    transcript = Transcript(fixture_id=fixture.id, task=fixture.task)
    user = SimulatedUser(fixture.cards)
    inject_retry = RETRY_FAULT in fixture.faults
    try:
        run = agent.start(fixture.task, fixture.context)
        transcript.run_id = run.run_id
        deadline = time.monotonic() + options.timeout
        seen = 0
        pending_retry: tuple[str, str] | None = None
        while True:
            events, done = run.events(after=seen)
            seen = _ingest(transcript, events, seen)
            card = next((e for e in events if e.get("type") == "card"), None)
            if pending_retry and (card or done):
                # The agent is quiet (at a card or finished): a retry now must change nothing.
                seen = _retry_answer(run, transcript, *pending_retry, seen, options)
                pending_retry = None
            if card is not None:
                decision = user.decide(card)
                if not decision.answered:
                    transcript.findings.append(Finding(
                        "unexpected_card",
                        f"{card.get('kind')} card {str(card.get('prompt', ''))!r} left unanswered: {decision.reason}",
                    ))
                    transcript.ended = "unexpected_card"
                    break
                card_id, choice = str(card["card_id"]), decision.choice or ""
                run.answer(card_id, choice)
                transcript.answers.append({"card_id": card["card_id"], "choice": choice,
                                           "binding": decision.binding_index})
                if inject_retry:
                    pending_retry = (card_id, choice)
            if done:
                transcript.ended = "done"
                break
            if time.monotonic() > deadline:
                transcript.findings.append(Finding("timeout", f"no terminal event within {options.timeout}s"))
                transcript.ended = "timeout"
                break
            time.sleep(options.poll_interval)
        final = run.state()
        transcript.status = str(final.get("status"))
        state = final.get("state", {})
        transcript.state = state if isinstance(state, dict) else {}
        if transcript.ended == "done":
            transcript.replay, _ = run.events(after=0)
    except AgentError as exc:
        transcript.findings.append(Finding("agent_error", str(exc)))
        transcript.ended = "error"
    return transcript


def run_attempt(agent: Agent, fixture: Fixture, judges: list[Judge], options: RunOptions,
                attempt: int = 1) -> AttemptResult:
    transcript = record_run(agent, fixture, options)
    error = next((f.detail for f in transcript.findings if f.kind == "agent_error"), None)
    verdicts = [judge.judge(fixture, transcript) for judge in judges] if not error else []
    findings = [f for f in transcript.findings if f.kind != "agent_error"]
    status = decide_status(verdicts, findings, error)
    return AttemptResult(attempt, status, verdicts, findings, error, transcript)


def run_fixture(agent: Agent, fixture: Fixture, judges: list[Judge], options: RunOptions,
                repeat: int = 1) -> FixtureResult:
    attempts = [run_attempt(agent, fixture, judges, options, n) for n in range(1, repeat + 1)]
    return FixtureResult(fixture.id, fixture.title, fixture.min_pass_rate, attempts)


def run_suite(agent: Agent, fixtures: list[Fixture], judges: list[Judge],
              options: RunOptions = RunOptions(), repeat: int = 1) -> list[FixtureResult]:
    if repeat < 1:
        raise ValueError("repeat must be at least 1")
    return [run_fixture(agent, fixture, judges, options, repeat) for fixture in fixtures]
