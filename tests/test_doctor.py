from __future__ import annotations

import pytest

from agent_eval.client import HttpAgent
from agent_eval.doctor import PROBE_TASK, DoctorReport, run_doctor
from agent_eval.protocol import (
    PROTOCOL_VERSION,
    STATUS_FOR_TERMINAL,
    TERMINAL_STATUSES,
    AgentError,
    CardNotFound,
    CardNotPending,
    InvalidChoice,
)
from examples.toy_agent import ToyAgent

FAST = {"timeout": 5.0, "poll_interval": 0.005, "settle": 0.02}
PROBES = [
    "health",
    "start",
    "events_shape",
    "seq_contiguous",
    "card_shape",
    "card_blocks",
    "invalid_choice_422",
    "card_round_trip",
    "terminal_event",
    "identical_retry",
    "conflicting_retry_409",
    "unknown_card_404",
    "replay_stable",
    "state_enum",
    "identity",
    "idempotent_start",
]


def by_name(report: DoctorReport) -> dict[str, str]:
    out = {}
    for line in report.lines:
        verdict, rest = line.split(None, 1)
        name, _, detail = rest.partition(" — ")
        out[name] = f"{verdict}|{detail}"
    return out


def test_healthy_toy_agent_passes_every_probe_in_process() -> None:
    report = run_doctor(ToyAgent(), **FAST)
    assert report.ok, str(report)
    lines = by_name(report)
    assert list(lines) == PROBES
    assert all(v.startswith("ok|") for v in lines.values()), report.lines
    assert lines["identity"] == "ok|name=toy-agent, version=0.3"
    assert lines["identical_retry"] == "ok|already_answered, no new events"
    assert lines["conflicting_retry_409"].startswith("ok|'reject' rejected with 409")
    assert lines["idempotent_start"] == "ok|same id -> same run; different body -> 422"
    assert str(report).startswith("ok    health — ok, protocol agent-eval/1, identity present")


def test_healthy_toy_agent_passes_every_probe_over_http(toy_agent) -> None:
    report = run_doctor(HttpAgent(toy_agent()), **FAST)
    assert report.ok, str(report)
    lines = by_name(report)
    assert all(v.startswith("ok|") for v in lines.values()), report.lines
    assert lines["unknown_card_404"] == "ok|404" and lines["invalid_choice_422"].startswith("ok|")


@pytest.mark.parametrize(
    "bug, probe, needle",
    [
        ("two_pending_cards", "card_blocks", "arrived while the card was pending"),
        ("retry_duplicates", "identical_retry", "was accepted again"),
        ("replay_mismatch", "replay_stable", "event 3 differs"),
        ("duplicate_answer", "terminal_event", None),
    ],
)
def test_bugged_toy_agents_fail_the_matching_probe(bug: str, probe: str, needle: str | None) -> None:
    report = run_doctor(ToyAgent(bug), **FAST)
    lines = by_name(report)
    if needle is None:
        assert report.ok or lines[probe].startswith("fail|")  # these bugs do not touch the probe script
        return
    assert not report.ok
    assert lines[probe].startswith("fail|") and needle in lines[probe], lines[probe]


class LegacyRun:
    """A v0.2-style run: 409 for everything, no terminal flag, no identity, string status."""

    def __init__(self) -> None:
        self.run_id = "legacy"
        self.answered = False
        self.log = [
            {
                "seq": 1,
                "type": "card",
                "card_id": "c1",
                "kind": "approval",
                "prompt": "Go?",
                "options": ["approve", "reject"],
            }
        ]

    def events(self, after: int):
        return [e for e in self.log if e["seq"] > after], self.answered

    def answer(self, card_id: str, choice: str):
        if self.answered or card_id != "c1" or choice not in ("approve", "reject"):
            raise CardNotPending("no")
        self.answered = True
        self.log.append({"seq": 2, "type": "final", "text": "Did it."})
        return {"status": "ok"}

    def state(self):
        return {"status": "done", "state": {}}


class LegacyAgent:
    def start(self, task: str, context: dict) -> LegacyRun:
        return LegacyRun()


def test_doctor_explains_each_contract_gap_of_a_legacy_agent() -> None:
    report = run_doctor(LegacyAgent(), **FAST)
    assert not report.ok
    lines = by_name(report)
    assert lines["health"] == "skip|agent exposes no health()"
    assert (
        lines["invalid_choice_422"]
        == "fail|rejected as not pending (409) instead of 422; the card must stay pending"
    )
    assert lines["card_round_trip"].startswith("fail|answer 'approve' returned {'status': 'ok'}")
    assert lines["unknown_card_404"] == "fail|409 for a card that never existed; expected 404"
    assert lines["state_enum"].startswith("fail|status 'done' is not one of")
    assert lines["idempotent_start"] == "skip|start() takes no client_request_id"
    assert "identical_retry" not in lines and "identity" not in lines  # skipped after the round trip failed


class SilentAgent:
    def start(self, task: str, context: dict):
        class Run:
            run_id = "s"

            def events(self, after: int):
                return [{"seq": 1, "type": "message", "text": "thinking"}], False

            def answer(self, card_id: str, choice: str):
                raise CardNotPending("no")

            def state(self):
                return {"status": "running", "state": {}, "terminal": False}

        return Run()


def test_doctor_times_out_without_a_card_or_a_terminal_event() -> None:
    report = run_doctor(SilentAgent(), timeout=0.1, poll_interval=0.005, settle=0.01)
    lines = by_name(report)
    assert not report.ok
    assert lines["terminal_event"] == "fail|neither a card nor done within 0.1s"
    assert lines["events_shape"].startswith("ok|1 event(s)")


class CrashingAgent:
    def start(self, task: str, context: dict):
        raise RuntimeError("no database")


def test_doctor_reports_a_failing_start_and_stops() -> None:
    report = run_doctor(CrashingAgent(), **FAST)
    assert report.lines == [
        "skip  health — agent exposes no health()",
        "fail  start — RuntimeError: no database",
    ]
    assert not report.ok


def test_probe_task_is_the_documented_one() -> None:
    assert PROBE_TASK == "doctor: emit one approval card then finish"


# -- every fail/skip line the doctor can print, one scripted contract gap at a time ----------------

QUICK = {"timeout": 0.05, "poll_interval": 0.001, "settle": 0.005}
WRONG_TERMINAL_STATUS = next(s for s in TERMINAL_STATUSES if s != STATUS_FOR_TERMINAL["final"])


class ScriptedRun:
    """A contract-shaped run whose gaps are chosen through `quirks` (see `ScriptedAgent`)."""

    def __init__(self, quirks: set[str], task: str = PROBE_TASK, run_id: str = "scripted") -> None:
        self.quirks, self.task, self.run_id = quirks, task, run_id
        self.answered: str | None = None
        card: dict = {
            "seq": 1,
            "type": "card",
            "card_id": "c1",
            "kind": "approval",
            "prompt": "Go?",
            "options": ["approve", "reject"],
        }
        if "single_option" in quirks:
            card["options"] = ["approve"]
        if "question_card" in quirks:
            card = {"seq": 1, "type": "card", "card_id": "c1", "kind": "question", "prompt": "Name?"}
        if "malformed_card" in quirks:
            card = {"seq": 1, "type": "card", "kind": "mystery"}
        self.log: list = [{"seq": 1, "type": "final", "text": "done"}] if "no_card" in quirks else [card]

    def _append(self, event: dict) -> None:
        self.log.append({"seq": len(self.log) + 1, **event})

    def events(self, after: int):
        if "events_raise" in self.quirks:
            raise RuntimeError("events exploded")
        if "events_not_list" in self.quirks:
            return {"seq": 1}, False
        if "malformed_events" in self.quirks:
            junk = [
                {"seq": 1, "type": "message", "text": "x"},
                "junk",
                {"type": "message"},
                {"seq": 2, "type": 5},
                {"seq": 3, "type": "weird"},
                {"seq": 4, "type": "final", "text": "done"},
            ]
            return junk, True
        done = any(e["type"] == "final" for e in self.log) and "never_done" not in self.quirks
        return [e for e in self.log if e["seq"] > after], done

    def answer(self, card_id: str, choice: str) -> dict:
        if "answer_raises" in self.quirks:
            raise RuntimeError("db down")
        card = next((e for e in self.log if e.get("type") == "card" and e.get("card_id") == card_id), None)
        if card is None:
            if "unknown_accepted" in self.quirks:
                return {"status": "accepted"}
            if "unknown_wrong_error" in self.quirks:
                raise AgentError("nope", status=500)
            raise CardNotFound(card_id)
        if card["kind"] != "question" and choice not in card["options"]:
            if "invalid_accepted" in self.quirks:
                return {"status": "accepted"}
            if "invalid_wrong_error" in self.quirks:
                raise AgentError("bad", status=400)
            raise InvalidChoice(choice)
        if self.answered is not None:
            if choice == self.answered:
                if "retry_409" in self.quirks:
                    raise CardNotPending(card_id)
                if "retry_chatty" in self.quirks:
                    self._append({"type": "message", "text": "again?"})
                echo = "reject" if "retry_echo_wrong" in self.quirks else self.answered
                return {"status": "already_answered", "choice": echo}
            if "conflict_wrong_error" in self.quirks:
                raise AgentError("x", status=500)
            if "conflict_chatty" in self.quirks:
                self._append({"type": "message", "text": "changed my mind"})
            raise CardNotPending(card_id)
        self.answered = choice
        if "no_final" not in self.quirks:
            self._append({"type": "final", "text": "done"})
        if "two_finals" in self.quirks:
            self._append({"type": "final", "text": "done again"})
        return {"status": "accepted"}

    def state(self):
        if "state_not_dict" in self.quirks:
            return "done"
        finished = any(e["type"] == "final" for e in self.log)
        status = STATUS_FOR_TERMINAL["final"] if finished else "running"
        if "state_wrong_status" in self.quirks:
            status = WRONG_TERMINAL_STATUS
        terminal: object = status in TERMINAL_STATUSES
        if "state_terminal_not_bool" in self.quirks:
            terminal = "yes"
        if "state_terminal_disagrees" in self.quirks:
            terminal = not terminal
        return {"status": status, "state": {}, "terminal": terminal}


class ScriptedAgent:
    """An agent with health, identity-less state and idempotent start, minus the gaps named in `quirks`."""

    def __init__(self, *quirks: str) -> None:
        self.quirks = set(quirks)
        self.runs: dict[str, ScriptedRun] = {}

    def health(self) -> dict | None:
        if "health_raises" in self.quirks:
            raise RuntimeError("no health")
        if "health_none" in self.quirks:
            return None
        if "health_not_ok" in self.quirks:
            return {"ok": False}
        if "health_old_protocol" in self.quirks:
            return {"ok": True, "protocol": "agent-eval/0"}
        return {"ok": True, "protocol": PROTOCOL_VERSION}

    def start(self, task: str, context: dict, client_request_id: str | None = None):
        if "no_run_id" in self.quirks:
            return object()
        if client_request_id is None:
            return ScriptedRun(self.quirks, task)
        if "idempotent_new_run" in self.quirks:  # a fresh run per call, the id ignored
            fresh = ScriptedRun(self.quirks, task, run_id=f"r{len(self.runs)}")
            self.runs[fresh.run_id] = fresh
            return fresh
        existing = self.runs.get(client_request_id)
        if existing is not None and existing.task != task:
            if "idempotent_wrong_status" in self.quirks:
                raise AgentError("conflict", status=409)
            if "idempotent_accepts_change" in self.quirks:
                return ScriptedRun(self.quirks, task, run_id="changed")
            raise AgentError("same client_request_id, different body", status=422)
        return self.runs.setdefault(client_request_id, ScriptedRun(self.quirks, task))


def test_scripted_agent_without_quirks_passes_and_skips_only_identity() -> None:
    report = run_doctor(ScriptedAgent(), **QUICK)
    assert report.ok, str(report)
    lines = by_name(report)
    assert list(lines) == PROBES
    assert lines["identity"] == "skip|no identity in GET /runs/{id} (optional)"
    assert all(v.startswith("ok|") for name, v in lines.items() if name != "identity"), report.lines


@pytest.mark.parametrize(
    "quirk, probe, expected",
    [
        ("health_raises", "health", "fail|RuntimeError: no health"),
        ("health_none", "health", "skip|no /health endpoint (optional)"),
        ("health_not_ok", "health", "fail|'ok' is False, expected true"),
        ("health_old_protocol", "health", f"fail|protocol 'agent-eval/0', expected {PROTOCOL_VERSION!r}"),
        ("events_not_list", "events_shape", "fail|'events' is dict, expected a list"),
        (
            "malformed_events",
            "events_shape",
            "fail|event is not an object: 'junk'; event without an integer seq: {'type': 'message'}; "
            "event without a string type: {'seq': 2, 'type': 5}",
        ),
        ("malformed_events", "seq_contiguous", "fail|got [1, None, 2, 3, 4]"),
        ("no_card", "card_shape", "skip|the probe task produced no card"),
        ("no_card", "conflicting_retry_409", "skip|the probe task produced no card"),
        ("no_card", "unknown_card_404", "ok|404"),
        (
            "malformed_card",
            "card_shape",
            "fail|no string card_id; unknown kind 'mystery'; mystery card without options",
        ),
        ("malformed_card", "card_round_trip", "skip|card malformed"),
        ("question_card", "invalid_choice_422", "skip|question cards take free text"),
        ("question_card", "card_round_trip", "ok|answered 'doctor', accepted"),
        ("question_card", "conflicting_retry_409", "ok|'doctor-x' rejected with 409, no new events"),
        ("answer_raises", "invalid_choice_422", "fail|RuntimeError: db down"),
        ("answer_raises", "card_round_trip", "fail|answer 'approve' raised RuntimeError: db down"),
        (
            "invalid_accepted",
            "invalid_choice_422",
            "fail|a choice outside the options was accepted: {'status': 'accepted'}",
        ),
        ("invalid_wrong_error", "invalid_choice_422", "fail|rejected with the wrong error: bad"),
        (
            "never_done",
            "terminal_event",
            "fail|terminal event 'final' was seen but done never became true within 0.05s",
        ),
        ("no_final", "terminal_event", "fail|no terminal event within 0.05s"),
        ("two_finals", "terminal_event", "fail|2 terminal event(s): ['final', 'final']"),
        ("retry_409", "identical_retry", "ok|409, no new events"),
        ("retry_echo_wrong", "identical_retry", "fail|already_answered echoes 'reject', not 'approve'"),
        (
            "retry_chatty",
            "identical_retry",
            "fail|already_answered, but 1 new event(s) followed: ['message']",
        ),
        ("single_option", "conflicting_retry_409", "skip|the card offered a single option"),
        ("conflict_wrong_error", "conflicting_retry_409", "fail|rejected with the wrong error: x"),
        ("conflict_chatty", "conflicting_retry_409", "fail|409, but 1 new event(s) followed"),
        ("unknown_wrong_error", "unknown_card_404", "fail|wrong error: nope"),
        (
            "unknown_accepted",
            "unknown_card_404",
            "fail|an unknown card id was accepted: {'status': 'accepted'}",
        ),
        ("state_not_dict", "state_enum", "fail|state() returned str, expected an object"),
        (
            "state_wrong_status",
            "state_enum",
            f"fail|status {WRONG_TERMINAL_STATUS!r} after a final (expected 'completed')",
        ),
        ("state_terminal_not_bool", "state_enum", "fail|no boolean 'terminal' flag"),
        (
            "state_terminal_disagrees",
            "state_enum",
            "fail|terminal flag False disagrees with status 'completed'",
        ),
        ("idempotent_new_run", "idempotent_start", "fail|same client_request_id gave runs r0 and r1"),
        (
            "idempotent_wrong_status",
            "idempotent_start",
            "fail|same id with a different body -> HTTP 409, expected 422",
        ),
        (
            "idempotent_accepts_change",
            "idempotent_start",
            "fail|same client_request_id with a different body started a run",
        ),
    ],
)
def test_each_scripted_contract_gap_is_named_by_its_probe(quirk: str, probe: str, expected: str) -> None:
    report = run_doctor(ScriptedAgent(quirk), **QUICK)
    lines = by_name(report)
    assert lines[probe] == expected, "\n".join(report.lines)
    assert report.ok == all(not v.startswith("fail|") for v in lines.values())


def test_doctor_stops_after_a_start_without_a_run_id_or_an_events_call_that_raises() -> None:
    report = run_doctor(ScriptedAgent("no_run_id"), **QUICK)
    assert report.lines[-1] == "fail  start — run has no string run_id" and not report.ok
    assert len(report.lines) == 2
    report = run_doctor(ScriptedAgent("events_raise"), **QUICK)
    assert report.lines[-1] == "fail  events_shape — RuntimeError: events exploded" and not report.ok
    assert len(report.lines) == 3
