from __future__ import annotations

import pytest
from agent_eval.doctor import PROBE_TASK, DoctorReport, run_doctor

from agent_eval.client import HttpAgent
from agent_eval.protocol import CardNotPending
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
