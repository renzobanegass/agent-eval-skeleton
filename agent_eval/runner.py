"""Drive one fixture against the agent: start, poll, answer bound cards, record, judge.

The runner never crashes the suite on the agent's behalf. Anything the agent
does outside the contract becomes a finding on the transcript and an `error`
attempt: `agent_error` (the agent could not be reached), `contract_violation`
(wrong shapes: non-list events, an event without an integer seq or a string
type, a card without card_id, state without a string status) and
`agent_exception` (an in-process agent raised; the finding carries the type,
the message and the last three frames, also stored in `transcript.exception`).

`transcript.ended` is one of: `done` (the agent reported done), `timeout`,
`unexpected_card` (a card no binding answers), `error` (one of the findings
above) or `halted_by_harness` (the agent rejected a legitimate answer, so the
run could not continue). Events delivered again with an already-seen seq are
ignored and reported as a `duplicate_delivery` finding.

Two durability faults live here. `retry_card_answer` re-sends each accepted
card answer once, identically; `retry_card_answer_conflicting` re-sends it with
a different choice. Both happen at the next point where the agent is quiet (its
next card or its end) and are recorded under `transcript.retries` as
`{card_id, choice, kind, rejected, reaction, extra_event_seqs}`, where
`rejected` means "the retry changed nothing": a `CardNotPending` (409), or for
identical retries also an `already_answered` reply. The contract checks
(agent_eval/contract.py) grade the records.

The transport faults (`faults:` mappings such as `drop_events_after`,
`retry_answer`, `delay_ms`) are not injected here: `_drive` builds a
`FaultSchedule` from the fixture and wraps the run in a `FaultedRun`
(agent_eval/faults.py), so the same code faults the HTTP client and an
in-process run. What fired is recorded under `transcript.injections`.
"""

from __future__ import annotations

import time
import traceback
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextvars import copy_context
from dataclasses import dataclass, replace
from pathlib import Path
from threading import Thread
from time import perf_counter
from typing import Any, TypeVar

from agent_eval.command import Command
from agent_eval.faults import FaultedRun, FaultSchedule
from agent_eval.fixtures import Fixture
from agent_eval.judge import Judge, Verdict
from agent_eval.protocol import (
    Agent,
    AgentError,
    AgentRun,
    CardNotFound,
    CardNotPending,
    ContractViolation,
    InvalidChoice,
)
from agent_eval.report import ERROR_FINDINGS, AttemptResult, FixtureResult, decide_status, finding_severity
from agent_eval.simulated_user import SimulatedUser
from agent_eval.transcript import Finding, Transcript
from agent_eval.usage import normalize
from agent_eval.verification import verify_effect

RETRY_FAULT = "retry_card_answer"
CONFLICT_FAULT = "retry_card_answer_conflicting"
ENDED = ("done", "timeout", "unexpected_card", "error", "halted_by_harness")


def _finding(kind: str, detail: str) -> Finding:
    """A finding carrying the severity the report assigns to its kind."""
    return Finding(kind, detail, finding_severity(kind))


@dataclass(frozen=True)
class RunOptions:
    """Timing knobs: overall timeout, poll interval and the settle window after a retry."""

    timeout: float = 30.0
    poll_interval: float = 0.05
    settle: float = 0.2  # how long to watch for stray events after an injected retry
    verify_url: str | None = None


_T = TypeVar("_T")


class _AttemptTimeout(Exception):
    """The attempt's wall-clock budget has expired."""


class _Deadline:
    def __init__(self, timeout: float) -> None:
        self.end = time.monotonic() + timeout
        self.call_pending = False

    def remaining(self) -> float:
        remaining = self.end - time.monotonic()
        if remaining <= 0:
            raise _AttemptTimeout
        return remaining

    def sleep(self, seconds: float) -> None:
        time.sleep(min(seconds, self.remaining()))
        self.remaining()

    def call(self, operation: Callable[[], _T]) -> _T:
        self.remaining()
        result: Future[_T] = Future()

        def invoke() -> None:
            try:
                self.remaining()
                result.set_result(operation())
            except BaseException as exc:
                result.set_exception(exc)

        # Synchronous protocol methods have no cancellation API. Keep unfinished
        # calls off the runner and out of the interpreter's shutdown join.
        context = copy_context()
        Thread(target=context.run, args=(invoke,), daemon=True).start()
        remaining = max(0.0, self.end - time.monotonic())
        if not wait((result,), timeout=remaining).done:
            self.call_pending = True
            raise _AttemptTimeout
        self.remaining()
        return result.result()


@dataclass
class _TimedRun:
    """Bound each agent call beneath transport faults, which record on the runner thread."""

    inner: AgentRun
    deadline: _Deadline
    run_id: str

    def events(self, after: int) -> tuple[list[dict[str, Any]], bool]:
        return self.deadline.call(lambda: self.inner.events(after=after))

    def answer(self, card_id: str, choice: str) -> dict[str, Any]:
        return self.deadline.call(lambda: self.inner.answer(card_id, choice))

    def state(self) -> dict[str, Any]:
        return self.inner.state()


# -- shape validation ---------------------------------------------------------------


def _brief(value: Any, limit: int = 120) -> str:
    text = repr(value)
    return text if len(text) <= limit else text[:limit] + "..."


def _validated_events(result: Any) -> tuple[list[dict[str, Any]], bool]:
    """The (events, done) pair from `events()`, or a ContractViolation naming what is wrong."""
    if not isinstance(result, tuple) or len(result) != 2:
        raise ContractViolation(f"events() must return (events, done), got {_brief(result)}")
    events, done = result
    if not isinstance(events, list):
        raise ContractViolation(f"events() returned {type(events).__name__} instead of a list of events")
    for event in events:
        if not isinstance(event, dict):
            raise ContractViolation(f"event is not a JSON object: {_brief(event)}")
        seq = event.get("seq")
        if isinstance(seq, bool) or not isinstance(seq, int) or seq < 1:
            raise ContractViolation(f"event without a positive integer seq: {_brief(event)}")
        if not isinstance(event.get("type"), str):
            raise ContractViolation(f"event without a string type: {_brief(event)}")
        if event["type"] == "card" and not isinstance(event.get("card_id"), str):
            raise ContractViolation(f"card event without a string card_id: {_brief(event)}")
    return events, bool(done)


def _ingest(
    transcript: Transcript, events: list[dict[str, Any]], seen: int
) -> tuple[list[dict[str, Any]], int]:
    """Append the events not seen yet; ignore (and report) re-deliveries of seen seqs."""
    fresh: list[dict[str, Any]] = []
    duplicates: list[int] = []
    for event in events:
        seq = int(event["seq"])
        if seq <= seen:
            duplicates.append(seq)
            continue
        transcript.events.append(event)
        fresh.append(event)
        seen = seq
    if duplicates:
        transcript.findings.append(
            _finding(
                "duplicate_delivery",
                f"seq {duplicates} arrived at or below the last seen seq ({seen}); ignored",
            )
        )
    return fresh, seen


def _poll(run: AgentRun, transcript: Transcript, seen: int) -> tuple[list[dict[str, Any]], bool, int]:
    events, done = _validated_events(run.events(after=seen))
    fresh, seen = _ingest(transcript, events, seen)
    return fresh, done, seen


# -- faults -------------------------------------------------------------------------


def _other_choice(card: dict[str, Any], choice: str) -> str | None:
    """A different answer for the conflicting retry: another option, or altered free text."""
    if card.get("kind") == "question":
        return choice + "-x"
    options = card.get("options")
    if isinstance(options, list):
        return next((str(o) for o in options if str(o) != choice), None)
    return None


def _inject_retry(
    run: AgentRun,
    transcript: Transcript,
    kind: str,
    card_id: str,
    choice: str,
    seen: int,
    options: RunOptions,
    deadline: _Deadline,
) -> int:
    """Re-send an answer the agent already accepted, then watch for events it should not emit."""
    try:
        reply = run.answer(card_id, choice)
    except CardNotPending as exc:
        rejected, reaction = True, f"rejected: {exc}"
    except (CardNotFound, InvalidChoice) as exc:
        rejected, reaction = False, f"rejected with the wrong error ({type(exc).__name__}): {exc}"
    else:
        status = reply.get("status") if isinstance(reply, dict) else None
        if status == "already_answered":
            rejected, reaction = kind == "identical", f"already_answered: {reply}"
        else:
            rejected, reaction = False, f"accepted: {reply}"
    extra: list[dict[str, Any]] = []
    end = time.monotonic() + options.settle
    while True:
        fresh, _, seen = _poll(run, transcript, seen)
        extra.extend(fresh)
        if time.monotonic() > end:
            break
        deadline.sleep(options.poll_interval)
    transcript.retries.append(
        {
            "card_id": card_id,
            "choice": choice,
            "kind": kind,
            "rejected": rejected,
            "reaction": reaction,
            "extra_event_seqs": [e["seq"] for e in extra],
        }
    )
    return seen


# -- the run loop -------------------------------------------------------------------


def _timeout_detail(transcript: Transcript, timeout: float) -> str:
    terminals = transcript.terminal_events()
    if terminals:
        last = terminals[-1]
        return (
            f"terminal event {last.get('type')!r} (seq {last.get('seq')}) was seen but the agent "
            f"never reported done within {timeout}s"
        )
    return f"no terminal event within {timeout}s"


def _record_state(run: AgentRun, transcript: Transcript) -> None:
    final = run.state()
    if not isinstance(final, dict):
        raise ContractViolation(f"state() must return a JSON object, got {_brief(final)}")
    status = final.get("status")
    if not isinstance(status, str):
        raise ContractViolation(f"state() returned no string 'status': {_brief(final)}")
    state = final.get("state", {})
    if not isinstance(state, dict):
        raise ContractViolation(f"state() returned {type(state).__name__} for 'state' instead of an object")
    transcript.usage.update(normalize(final.get("usage", state.get("usage"))))
    transcript.status = status
    transcript.state = state
    identity = final.get("identity")
    transcript.identity = identity if isinstance(identity, dict) else {}
    if "model" not in transcript.usage:
        transcript.usage.update(normalize({"model": transcript.identity.get("model")}))
    terminal = final.get("terminal")
    transcript.terminal_flag = terminal if isinstance(terminal, bool) else None


def _answer_card(
    run: AgentRun,
    transcript: Transcript,
    user: SimulatedUser,
    card: dict[str, Any],
    seen: int,
    fixture: Fixture,
    planned: list[tuple[str, str, str]],
) -> bool:
    """Answer one card with the bound choice. False when the run cannot continue."""
    decision = user.decide(card)
    if not decision.answered or decision.choice is None:
        transcript.findings.append(
            _finding(
                "unexpected_card",
                f"{card.get('kind')} card {str(card.get('prompt', ''))!r} left unanswered: {decision.reason}",
            )
        )
        transcript.ended = "unexpected_card"
        return False
    card_id, choice = str(card["card_id"]), decision.choice
    try:
        reply = run.answer(card_id, choice)
    except (CardNotFound, CardNotPending, InvalidChoice) as exc:
        transcript.findings.append(
            _finding(
                "answer_rejected", f"the agent rejected the bound answer {choice!r} to card {card_id}: {exc}"
            )
        )
        transcript.ended = "halted_by_harness"
        return False
    if not isinstance(reply, dict):
        raise ContractViolation(f"answer() must return a JSON object, got {_brief(reply)}")
    transcript.answers.append(
        {"card_id": card_id, "choice": choice, "binding": decision.binding_index, "seen": seen}
    )
    if RETRY_FAULT in fixture.faults:
        planned.append(("identical", card_id, choice))
    if CONFLICT_FAULT in fixture.faults:
        other = _other_choice(card, choice)
        if other is not None:
            planned.append(("conflicting", card_id, other))
    return True


def _resolved_twice(transcript: Transcript) -> None:
    """A re-sent answer (`retry_answer`) must not produce a second `card_resolved` for its card."""
    for injection in transcript.injections:
        if injection.get("kind") != "retry_answer":
            continue
        card_id = injection.get("card_id")
        resolutions = [e for e in transcript.events_of("card_resolved") if e.get("card_id") == card_id]
        if len(resolutions) > 1:
            transcript.findings.append(
                _finding(
                    "duplicate_delivery",
                    f"card_resolved for card {card_id} was emitted {len(resolutions)} times "
                    f"(seq {[e.get('seq') for e in resolutions]}) after its answer was re-sent",
                )
            )


def _drive(agent: Agent, fixture: Fixture, options: RunOptions, transcript: Transcript) -> None:
    user = SimulatedUser(fixture.cards)
    start_time = perf_counter()
    deadline = _Deadline(options.timeout)
    started: AgentRun | None = None
    run: AgentRun | None = None
    try:
        started = deadline.call(lambda: agent.start(fixture.task, fixture.context))
        run_id = getattr(started, "run_id", None)
        if not isinstance(run_id, str) or not run_id:
            raise ContractViolation("start() returned a run without a string run_id")
        transcript.run_id = run_id
        timed_run = _TimedRun(started, deadline, run_id)
        run = FaultSchedule.from_fixture(fixture).wrap(timed_run, transcript, sleep=deadline.sleep)
        seen = 0
        planned: list[tuple[str, str, str]] = []  # retries to inject once the agent is quiet
        while True:
            fresh, done, seen = _poll(run, transcript, seen)
            if fresh and "first_event_seconds" not in transcript.usage:
                transcript.usage["first_event_seconds"] = perf_counter() - start_time
            # One card per poll: the agent must block on it, so a second card (or any event after it)
            # in the same batch is a contract violation that single_pending_card reports.
            cards = [e for e in fresh if e["type"] == "card"]
            if planned and (cards or done):
                # The agent is quiet (at a card or finished): a retry now must change nothing.
                for kind, card_id, choice in planned:
                    seen = _inject_retry(run, transcript, kind, card_id, choice, seen, options, deadline)
                planned = []
            deadline.remaining()
            if done:
                transcript.ended = "done"
                break
            if cards:
                answered = _answer_card(run, transcript, user, cards[0], seen, fixture, planned)
                deadline.remaining()
                if not answered:
                    break
                continue
            deadline.sleep(options.poll_interval)
    except _AttemptTimeout:
        transcript.findings.append(_finding("timeout", _timeout_detail(transcript, options.timeout)))
        transcript.ended = "timeout"

    _resolved_twice(transcript)
    if started is not None and not deadline.call_pending:
        _record_state(started, transcript)
    if run is not None and started is not None and transcript.ended == "done":
        # Keep the fault schedule's history for replay, with ordinary blocking calls.
        if isinstance(run, FaultedRun):
            run.inner = started
            run.sleep = time.sleep
        else:
            run = started
        transcript.replay, _ = _validated_events(run.events(after=0))


def _probe_health(agent: Agent) -> dict[str, Any]:
    probe = getattr(agent, "health", None)
    if not callable(probe):
        return {}
    health = probe()
    if not isinstance(health, dict):
        raise ContractViolation(f"health() must return a JSON object, got {_brief(health)}")
    return health


def describe_exception(exc: BaseException, frames: int = 3) -> dict[str, Any]:
    """type, message and the innermost `frames` frames (file name, line, function, source)."""
    stack = traceback.extract_tb(exc.__traceback__)[-frames:]
    return {
        "type": type(exc).__name__,
        "message": str(exc),
        "frames": [
            f"{Path(f.filename).name}:{f.lineno} in {f.name}" + (f": {f.line}" if f.line else "")
            for f in stack
        ],
    }


def record_run(agent: Agent, fixture: Fixture, options: RunOptions) -> Transcript:
    """Run the fixture to completion (or to the first unexpected card) and record it.

    Never raises on the agent's behalf: see the module docstring for the findings.
    """
    transcript = Transcript(fixture_id=fixture.id, task=fixture.task)
    try:
        transcript.health = _probe_health(agent)
        _drive(agent, fixture, options, transcript)
    except ContractViolation as exc:
        transcript.findings.append(_finding("contract_violation", str(exc)))
        if transcript.ended != "timeout":
            transcript.ended = "error"
    except AgentError as exc:
        transcript.findings.append(_finding("agent_error", str(exc)))
        if transcript.ended != "timeout":
            transcript.ended = "error"
    except Exception as exc:  # noqa: BLE001 - the agent's own code failed; record it, never crash the suite
        transcript.exception = describe_exception(exc)
        frames = " > ".join(transcript.exception["frames"])
        transcript.findings.append(
            _finding("agent_exception", f"{type(exc).__name__}: {exc}; innermost frames: {frames}")
        )
        if transcript.ended != "timeout":
            transcript.ended = "error"
    return transcript


def run_attempt(
    agent: Agent | Command, fixture: Fixture, judges: list[Judge], options: RunOptions, attempt: int = 1
) -> AttemptResult:
    """Record one run, check its external effect, and judge it; `error` attempts are not judged."""
    start_time = perf_counter()
    transcript = (
        agent.record(fixture, options.timeout)
        if isinstance(agent, Command)
        else record_run(agent, fixture, options)
    )
    transcript.usage["wall_seconds"] = perf_counter() - start_time
    verification = (
        verify_effect(fixture.verify, transcript, options.verify_url, options.timeout)
        if fixture.verify
        else None
    )
    return grade_attempt(fixture, transcript, judges, attempt, verification)


def grade_attempt(
    fixture: Fixture,
    transcript: Transcript,
    judges: list[Judge],
    attempt: int,
    verification: Verdict | None = None,
) -> AttemptResult:
    """Grade recorded evidence using the same verdict rules for live and saved runs.

    `verification` is the live effect check; a saved run has none, since the effect cannot be re-observed.
    """
    if transcript.command is not None:
        state = {k: v for k, v in fixture.expect.state.items() if k in transcript.state}
        transcript.command["not_applicable"] = [
            "replay_stable",
            "retry_idempotent",
            "retry_conflicting_rejected",
            "idempotent_start",
            "duplicate_delivery",
            "status_consistent",
            *fixture.faults,
            *(fault.kind for fault in fixture.transport_faults),
            *(f"state:{key}" for key in sorted(fixture.expect.state.keys() - state.keys())),
            *(() if transcript.events_of("tool_result") else ("tool_results_paired",)),
        ]
        fixture = replace(
            fixture, faults=(), transport_faults=(), expect=replace(fixture.expect, state=state)
        )
    if not any(f.kind == "provider_error" for f in transcript.findings):
        for event in transcript.events_of("error"):
            if event.get("category") == "provider_error":
                transcript.findings.append(_finding("provider_error", str(event.get("message", ""))))
                break
    error = next((f"{f.kind}: {f.detail}" for f in transcript.findings if f.kind in ERROR_FINDINGS), None)
    verdicts = [judge.judge(fixture, transcript) for judge in judges] if not error else []
    if verification is not None:
        verdicts.append(verification)
    findings = [f for f in transcript.findings if f.kind not in ERROR_FINDINGS]
    status = decide_status(verdicts, findings, error)
    return AttemptResult(attempt, status, verdicts, findings, error, transcript, fixture.fault_list())


def run_fixture(
    agent: Agent | Command, fixture: Fixture, judges: list[Judge], options: RunOptions, repeat: int = 1
) -> FixtureResult:
    """Run the fixture `repeat` times and aggregate the attempts."""
    attempts = [run_attempt(agent, fixture, judges, options, n) for n in range(1, repeat + 1)]
    return FixtureResult(fixture.id, fixture.title, fixture.min_pass_rate, attempts)


def run_suite(
    agent: Agent | Command,
    fixtures: list[Fixture],
    judges: list[Judge],
    options: RunOptions = RunOptions(),
    repeat: int = 1,
    jobs: int = 1,
) -> list[FixtureResult]:
    """Run every fixture against the agent and return the results in fixture order.

    `jobs` > 1 runs that many fixtures at once on a thread pool. The attempts of one
    fixture stay sequential, so `--repeat` still measures the same agent state in
    order, and the result list keeps the input order whatever finished first; the
    report sorts by fixture id anyway, so the output is identical to a serial run.
    Concurrency is the agent's and the judges' to bear: `InMemoryAgent` locks its run
    table, the HTTP client shares one `requests.Session` (a connection pool), and
    the command judges spawn one process per verdict. An agent that keeps global
    mutable state across runs is not safe to drive this way; leave `jobs` at 1.
    """
    if repeat < 1:
        raise ValueError("repeat must be at least 1")
    if jobs < 1:
        raise ValueError("jobs must be at least 1")
    if jobs == 1 or len(fixtures) < 2:
        return [run_fixture(agent, fixture, judges, options, repeat) for fixture in fixtures]
    with ThreadPoolExecutor(max_workers=min(jobs, len(fixtures)), thread_name_prefix="agent-eval") as pool:
        return list(pool.map(lambda f: run_fixture(agent, f, judges, options, repeat), fixtures))
