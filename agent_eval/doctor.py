"""Conformance probe: one scripted run that exercises each contract rule, one line per rule.

`run_doctor(agent)` starts the probe task (by default
"doctor: emit one approval card then finish", which the reference agent
understands: one tool call, one approval card, one final), then checks in order:
health (optional), start, event shapes and seq, that nothing follows a pending
card, a card round trip with a rejected invalid choice first, the terminal
event and done flag, an identical
retry (409 or already_answered, no new events), a conflicting retry (409, no new
events), an unknown card id (404), replay from after=0, the status enum and
terminal flag, identity, and idempotent start by `client_request_id` when the
agent's `start` accepts it. Each probe prints `ok|fail|skip  <name> — <detail>`;
`skip` means the agent did not offer the optional feature, or an earlier
failure made the probe meaningless. Works with any `Agent`: `HttpAgent` for a
live server, or an in-process object.
"""

from __future__ import annotations

import inspect
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from agent_eval.protocol import (
    CARD_KINDS,
    EVENT_TYPES,
    PROTOCOL_VERSION,
    RUN_STATUSES,
    STATUS_FOR_TERMINAL,
    TERMINAL_EVENT_TYPES,
    TERMINAL_STATUSES,
    Agent,
    AgentError,
    AgentRun,
    CardNotFound,
    CardNotPending,
    InvalidChoice,
)

PROBE_TASK = "doctor: emit one approval card then finish"
NOT_AN_OPTION = "__not_an_option__"


@dataclass(frozen=True)
class DoctorReport:
    """The probe lines (`ok|fail|skip  <name> — <detail>`) and whether none failed."""

    lines: list[str]
    ok: bool
    probes: list[dict[str, str]] = field(default_factory=list)

    def __str__(self) -> str:
        """The lines joined, ready to print."""
        return "\n".join(self.lines)


class _Stop(Exception):
    """A probe failed in a way that makes the remaining probes meaningless."""


@dataclass
class _Doctor:
    agent: Agent
    task: str
    timeout: float
    poll_interval: float
    settle: float
    probes: list[dict[str, str]] = field(default_factory=list)
    failed: bool = False
    events: list[dict[str, Any]] = field(default_factory=list)

    # -- reporting -------------------------------------------------------------------

    def ok(self, name: str, detail: str) -> None:
        self.probes.append(dict(status="ok", name=name, detail=detail))

    def fail(self, name: str, detail: str) -> None:
        self.failed = True
        self.probes.append(dict(status="fail", name=name, detail=detail))

    def skip(self, name: str, detail: str) -> None:
        self.probes.append(dict(status="skip", name=name, detail=detail))

    def guarded(self, name: str, probe: Callable[[], None]) -> None:
        try:
            probe()
        except _Stop:
            raise
        except Exception as exc:  # noqa: BLE001 - any exception is this probe's failure
            self.fail(name, f"{type(exc).__name__}: {exc}")

    # -- polling ---------------------------------------------------------------------

    def poll_until(self, run: AgentRun, stop: Callable[[list[dict[str, Any]], bool], bool]) -> bool:
        """Poll, appending events with seq above the last seen, until `stop(new, done)` or timeout."""
        deadline = time.monotonic() + self.timeout
        while True:
            events, done = run.events(after=self.events[-1]["seq"] if self.events else 0)
            fresh = [
                e
                for e in events
                if isinstance(e, dict)
                and isinstance(e.get("seq"), int)
                and e["seq"] > (self.events[-1]["seq"] if self.events else 0)
            ]
            self.events.extend(fresh)
            if stop(fresh, done):
                return True
            if time.monotonic() > deadline:
                return False
            time.sleep(self.poll_interval)

    def new_events_after(self, run: AgentRun) -> list[dict[str, Any]]:
        before = len(self.events)
        end = time.monotonic() + self.settle
        while time.monotonic() < end:
            self.poll_until(run, lambda fresh, done: True)
            time.sleep(self.poll_interval)
        return self.events[before:]

    # -- probes ----------------------------------------------------------------------

    def run(self) -> DoctorReport:
        self.guarded("health", self.probe_health)
        try:
            run = self.probe_start()
            card = self.probe_events(run)
            if card is None:
                for name in (
                    "card_shape",
                    "card_blocks",
                    "invalid_choice_422",
                    "card_round_trip",
                    "identical_retry",
                    "conflicting_retry_409",
                ):
                    self.skip(name, "the probe task produced no card")
                choice = None
            else:
                choice = self.probe_card(run, card)
            self.probe_terminal(run)
            if card is not None and choice is not None:
                self.guarded("identical_retry", lambda: self.probe_identical_retry(run, card, choice))
                self.guarded("conflicting_retry_409", lambda: self.probe_conflicting_retry(run, card, choice))
            self.guarded("unknown_card_404", lambda: self.probe_unknown_card(run))
            self.guarded("replay_stable", lambda: self.probe_replay(run))
            self.guarded("state_enum", lambda: self.probe_state(run))
            self.guarded("idempotent_start", self.probe_idempotent_start)
        except _Stop:
            pass
        lines = [f"{p['status']:<6}{p['name']} — {p['detail']}" for p in self.probes]
        return DoctorReport(lines, not self.failed, self.probes)

    def probe_health(self) -> None:
        probe = getattr(self.agent, "health", None)
        if not callable(probe):
            return self.skip("health", "agent exposes no health()")
        health = probe()
        if not isinstance(health, dict) or not health:
            return self.skip("health", "no /health endpoint (optional)")
        if health.get("ok") is not True:
            return self.fail("health", f"'ok' is {health.get('ok')!r}, expected true")
        if health.get("protocol") != PROTOCOL_VERSION:
            return self.fail("health", f"protocol {health.get('protocol')!r}, expected {PROTOCOL_VERSION!r}")
        self.ok(
            "health",
            f"ok, protocol {PROTOCOL_VERSION}" + (", identity present" if health.get("identity") else ""),
        )

    def probe_start(self) -> AgentRun:
        try:
            run = self.agent.start(self.task, {})
        except Exception as exc:  # noqa: BLE001
            self.fail("start", f"{type(exc).__name__}: {exc}")
            raise _Stop from exc
        run_id = getattr(run, "run_id", None)
        if not isinstance(run_id, str) or not run_id:
            self.fail("start", "run has no string run_id")
            raise _Stop
        self.ok("start", f"run {run_id}")
        return run

    def probe_events(self, run: AgentRun) -> dict[str, Any] | None:
        problems: list[str] = []

        def collect(fresh: list[dict[str, Any]], done: bool) -> bool:
            return done or any(e.get("type") == "card" for e in fresh)

        try:
            reached = self.poll_until(run, collect)
        except Exception as exc:  # noqa: BLE001
            self.fail("events_shape", f"{type(exc).__name__}: {exc}")
            raise _Stop from exc
        # Re-read everything from zero to also judge the events the poller filtered out.
        try:
            reply: Any = run.events(after=0)  # Any: the probe exists to catch the wrong shape
        except Exception as exc:  # noqa: BLE001
            self.fail("events_shape", f"events(after=0) raised {type(exc).__name__}: {exc}")
            raise _Stop from exc
        raw = reply[0] if isinstance(reply, tuple) and len(reply) == 2 else reply
        if not isinstance(raw, list):
            self.fail("events_shape", f"'events' is {type(raw).__name__}, expected a list")
            raise _Stop
        for event in raw:
            if not isinstance(event, dict):
                problems.append(f"event is not an object: {event!r}")
            elif isinstance(event.get("seq"), bool) or not isinstance(event.get("seq"), int):
                problems.append(f"event without an integer seq: {event!r}")
            elif not isinstance(event.get("type"), str):
                problems.append(f"event without a string type: {event!r}")
            elif event["type"] not in EVENT_TYPES:
                problems.append(f"unknown event type {event['type']!r} (seq {event['seq']})")
        if problems:
            self.fail("events_shape", "; ".join(problems[:3]))
        else:
            self.ok(
                "events_shape",
                f"{len(raw)} event(s), every one an object with an integer seq and a known type",
            )
        seqs = [e.get("seq") for e in raw if isinstance(e, dict)]
        if seqs == list(range(1, len(seqs) + 1)):
            self.ok("seq_contiguous", f"1..{len(seqs)}")
        else:
            self.fail("seq_contiguous", f"got {seqs[:12]}{'...' if len(seqs) > 12 else ''}")
        if not reached:
            self.fail("terminal_event", f"neither a card nor done within {self.timeout}s")
            raise _Stop
        return next((e for e in self.events if e.get("type") == "card"), None)

    def probe_card(self, run: AgentRun, card: dict[str, Any]) -> str | None:
        kind, options, card_id = card.get("kind"), card.get("options"), card.get("card_id")
        problems: list[str] = []
        if not isinstance(card_id, str):
            problems.append("no string card_id")
        if kind not in CARD_KINDS:
            problems.append(f"unknown kind {kind!r}")
        if kind != "question" and (not isinstance(options, list) or not options):
            problems.append(f"{kind} card without options")
        if problems:
            self.fail("card_shape", "; ".join(problems))
            self.skip("invalid_choice_422", "card malformed")
            self.skip("card_round_trip", "card malformed")
            return None
        assert isinstance(card_id, str)
        self.ok("card_shape", f"{kind} card {card_id}" + (f" with options {options}" if options else ""))
        already = self.events[self.events.index(card) + 1 :]
        stray = already + self.new_events_after(run)
        if stray:
            self.fail(
                "card_blocks",
                f"{len(stray)} event(s) arrived while the card was pending: {[e.get('type') for e in stray]}",
            )
        else:
            self.ok("card_blocks", "no events while the card was pending")
        if isinstance(options, list):
            self.guarded("invalid_choice_422", lambda: self.probe_invalid_choice(run, card_id))
            choice = "approve" if "approve" in options else str(options[0])
        else:
            self.skip("invalid_choice_422", "question cards take free text")
            choice = "doctor"
        try:
            reply = run.answer(card_id, choice)
        except Exception as exc:  # noqa: BLE001
            self.fail("card_round_trip", f"answer {choice!r} raised {type(exc).__name__}: {exc}")
            return None
        if not isinstance(reply, dict) or reply.get("status") != "accepted":
            self.fail(
                "card_round_trip", f"answer {choice!r} returned {reply!r}, expected {{'status': 'accepted'}}"
            )
            return None
        self.ok("card_round_trip", f"answered {choice!r}, accepted")
        return choice

    def probe_invalid_choice(self, run: AgentRun, card_id: str) -> None:
        try:
            reply = run.answer(card_id, NOT_AN_OPTION)
        except InvalidChoice:
            return self.ok("invalid_choice_422", "a choice outside the options was rejected with 422")
        except CardNotPending:
            return self.fail(
                "invalid_choice_422",
                "rejected as not pending (409) instead of 422; the card must stay pending",
            )
        except AgentError as exc:
            return self.fail("invalid_choice_422", f"rejected with the wrong error: {exc}")
        self.fail("invalid_choice_422", f"a choice outside the options was accepted: {reply!r}")

    def probe_terminal(self, run: AgentRun) -> None:
        done = self.poll_until(run, lambda fresh, finished: finished)
        terminals = [e for e in self.events if e.get("type") in TERMINAL_EVENT_TYPES]
        kinds = [str(e.get("type")) for e in terminals]
        if not done and terminals:
            self.fail(
                "terminal_event",
                f"terminal event {kinds[-1]!r} was seen but done never became true within {self.timeout}s",
            )
        elif not done:
            self.fail("terminal_event", f"no terminal event within {self.timeout}s")
        elif len(terminals) != 1:
            self.fail("terminal_event", f"{len(terminals)} terminal event(s): {kinds}")
        else:
            self.ok("terminal_event", f"exactly one ({kinds[0]}) and done is true")

    def probe_identical_retry(self, run: AgentRun, card: dict[str, Any], choice: str) -> None:
        card_id = str(card["card_id"])
        try:
            reply = run.answer(card_id, choice)
        except CardNotPending:
            reaction = "409"
        else:
            if not isinstance(reply, dict) or reply.get("status") != "already_answered":
                return self.fail("identical_retry", f"re-sending {choice!r} was accepted again: {reply!r}")
            if reply.get("choice") != choice:
                return self.fail(
                    "identical_retry", f"already_answered echoes {reply.get('choice')!r}, not {choice!r}"
                )
            reaction = "already_answered"
        extra = self.new_events_after(run)
        if extra:
            return self.fail(
                "identical_retry",
                f"{reaction}, but {len(extra)} new event(s) followed: {[e.get('type') for e in extra]}",
            )
        self.ok("identical_retry", f"{reaction}, no new events")

    def probe_conflicting_retry(self, run: AgentRun, card: dict[str, Any], choice: str) -> None:
        card_id, options = str(card["card_id"]), card.get("options")
        other = (
            next((str(o) for o in options if str(o) != choice), None)
            if isinstance(options, list)
            else choice + "-x"
        )
        if other is None:
            return self.skip("conflicting_retry_409", "the card offered a single option")
        try:
            reply = run.answer(card_id, other)
        except CardNotPending:
            pass
        except AgentError as exc:
            return self.fail("conflicting_retry_409", f"rejected with the wrong error: {exc}")
        else:
            return self.fail(
                "conflicting_retry_409", f"a different answer {other!r} was not rejected: {reply!r}"
            )
        extra = self.new_events_after(run)
        if extra:
            return self.fail("conflicting_retry_409", f"409, but {len(extra)} new event(s) followed")
        self.ok("conflicting_retry_409", f"{other!r} rejected with 409, no new events")

    def probe_unknown_card(self, run: AgentRun) -> None:
        try:
            reply = run.answer("no-such-card", "approve")
        except CardNotFound:
            return self.ok("unknown_card_404", "404")
        except CardNotPending:
            return self.fail("unknown_card_404", "409 for a card that never existed; expected 404")
        except AgentError as exc:
            return self.fail("unknown_card_404", f"wrong error: {exc}")
        self.fail("unknown_card_404", f"an unknown card id was accepted: {reply!r}")

    def probe_replay(self, run: AgentRun) -> None:
        replay, _ = run.events(after=0)
        if replay == self.events:
            return self.ok("replay_stable", f"{len(self.events)} event(s) replay identically from after=0")
        for index, (live, again) in enumerate(zip(self.events, replay, strict=False)):
            if live != again:
                return self.fail(
                    "replay_stable", f"event {index + 1} differs: observed {live!r}, replay {again!r}"
                )
        self.fail("replay_stable", f"observed {len(self.events)} event(s), replay returned {len(replay)}")

    def probe_state(self, run: AgentRun) -> None:
        body: Any = run.state()  # Any: the probe exists to catch the wrong shape
        if not isinstance(body, dict):
            return self.fail("state_enum", f"state() returned {type(body).__name__}, expected an object")
        status, terminal = body.get("status"), body.get("terminal")
        if status not in RUN_STATUSES:
            return self.fail("state_enum", f"status {status!r} is not one of {list(RUN_STATUSES)}")
        problems: list[str] = []
        terminals = [str(e.get("type")) for e in self.events if e.get("type") in TERMINAL_EVENT_TYPES]
        if len(terminals) == 1 and status != STATUS_FOR_TERMINAL[terminals[0]]:
            problems.append(
                f"status {status!r} after a {terminals[0]} (expected {STATUS_FOR_TERMINAL[terminals[0]]!r})"
            )
        if not isinstance(terminal, bool):
            problems.append("no boolean 'terminal' flag")
        elif terminal != (status in TERMINAL_STATUSES):
            problems.append(f"terminal flag {terminal} disagrees with status {status!r}")
        if problems:
            return self.fail("state_enum", "; ".join(problems))
        self.ok("state_enum", f"status {status!r}, terminal {terminal}")
        identity = body.get("identity")
        if isinstance(identity, dict) and identity:
            self.ok("identity", ", ".join(f"{k}={v}" for k, v in sorted(identity.items())))
        else:
            self.skip("identity", "no identity in GET /runs/{id} (optional)")

    def probe_idempotent_start(self) -> None:
        if "client_request_id" not in inspect.signature(self.agent.start).parameters:
            return self.skip("idempotent_start", "start() takes no client_request_id")
        start: Any = self.agent.start
        request_id = f"doctor-{time.monotonic_ns()}"
        first = start(self.task, {}, client_request_id=request_id)
        second = start(self.task, {}, client_request_id=request_id)
        if first.run_id != second.run_id:
            return self.fail(
                "idempotent_start", f"same client_request_id gave runs {first.run_id} and {second.run_id}"
            )
        try:
            start(self.task + " (changed)", {}, client_request_id=request_id)
        except AgentError as exc:
            if exc.status not in (None, 422):
                return self.fail(
                    "idempotent_start", f"same id with a different body -> HTTP {exc.status}, expected 422"
                )
            return self.ok("idempotent_start", "same id -> same run; different body -> 422")
        self.fail("idempotent_start", "same client_request_id with a different body started a run")


def run_doctor(
    agent: Agent,
    *,
    task: str = PROBE_TASK,
    timeout: float = 10.0,
    poll_interval: float = 0.05,
    settle: float = 0.2,
) -> DoctorReport:
    """Probe `agent` with the scripted task; `report.ok` is false if any probe failed."""
    return _Doctor(agent, task, timeout, poll_interval, settle).run()
