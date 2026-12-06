"""Transport fault injection: schedule parsing, the wrapper's behaviour, and the findings it raises."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from agent_eval.cli import main
from agent_eval.client import HttpAgent
from agent_eval.faults import FaultedRun, FaultSchedule
from agent_eval.fixtures import FixtureError, TransportFault, load_fixture, load_fixtures
from agent_eval.judge import RubricJudge
from agent_eval.protocol import CardNotPending
from agent_eval.report import build_report, format_faults, render_markdown
from agent_eval.runner import RunOptions, record_run, run_suite
from agent_eval.transcript import Transcript
from examples.toy_agent import ToyAgent

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
FAST = RunOptions(timeout=10, poll_interval=0.01, settle=0.02)
JUDGES = [RubricJudge()]
MINIMAL = "id: x\ntitle: t\ntask: go\n"


def fixture_text(faults: str, extra: str = "") -> str:
    return MINIMAL + f"faults:\n{faults}" + extra


def load(tmp_path: Path, body: str):
    path = tmp_path / "f.yaml"
    path.write_text(body)
    return load_fixture(path)


# -- schedule parsing ---------------------------------------------------------------


def test_transport_faults_parse_next_to_the_string_faults(tmp_path: Path) -> None:
    fixture = load(
        tmp_path,
        fixture_text(
            "  - retry_card_answer\n  - drop_events_after: 2\n  - retry_answer: true\n  - delay_ms: 0\n"
        ),
    )
    assert fixture.faults == ("retry_card_answer",)
    assert fixture.transport_faults == (
        TransportFault("drop_events_after", 2),
        TransportFault("retry_answer", True),
        TransportFault("delay_ms", 0),
    )
    assert fixture.fault_list() == [
        "retry_card_answer",
        {"drop_events_after": 2},
        {"retry_answer": True},
        {"delay_ms": 0},
    ]
    schedule = FaultSchedule.from_fixture(fixture)
    assert schedule == FaultSchedule(drop_events_after=2, retry_answer=True, delay_ms=0) and schedule
    assert not FaultSchedule.from_fixture(load(tmp_path, MINIMAL)) and not FaultSchedule()


@pytest.mark.parametrize(
    "faults, message",
    [
        ("  - drop_evnts_after: 2\n", "faults\\[0\\]: unknown fault kind 'drop_evnts_after'; choose from"),
        ("  - drop_events_after: 0\n", "drop_events_after must be a positive integer"),
        ("  - drop_events_after: two\n", "drop_events_after must be a positive integer"),
        ("  - drop_events_after: true\n", "drop_events_after must be a positive integer"),
        ("  - delay_ms: -5\n", "delay_ms must be a non-negative integer"),
        ("  - retry_answer: false\n", "retry_answer must be true"),
        ("  - retry_answer: yes please\n", "retry_answer must be true"),
        ("  - {drop_events_after: 2, delay_ms: 1}\n", "exactly one key"),
        ("  - 7\n", "must be a fault name or a one-key mapping, got int"),
        ("  - delay_ms: 1\n  - delay_ms: 2\n", "\\['delay_ms'\\] given more than once"),
        ("  - retry_card_answer_twice\n", "unknown fault 'retry_card_answer_twice'; choose from"),
    ],
)
def test_malformed_transport_faults_are_rejected(tmp_path: Path, faults: str, message: str) -> None:
    with pytest.raises(FixtureError, match=message) as info:
        load(tmp_path, fixture_text(faults))
    assert "f.yaml" in str(info.value)


def test_validate_cli_rejects_an_unknown_fault_kind_with_exit_2(tmp_path: Path, capsys) -> None:
    (tmp_path / "bad.yaml").write_text(fixture_text("  - drop_everything: 1\n"))
    assert main(["validate", "--fixtures", str(tmp_path)]) == 2
    err = capsys.readouterr().err
    assert "fixture error" in err and "unknown fault kind 'drop_everything'" in err
    assert "['drop_events_after', 'retry_answer', 'delay_ms']" in err
    (tmp_path / "bad.yaml").write_text(fixture_text("  - drop_events_after: 3\n  - retry_answer: true\n"))
    assert main(["validate", "--fixtures", str(tmp_path)]) == 0


# -- fake agents --------------------------------------------------------------------


def _events(*items: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"seq": i + 1, **item} for i, item in enumerate(items)]


SUMMARY = _events(
    {"type": "tool_call", "name": "fetch_metrics", "args": {"period": "2024-Q3"}},
    {"type": "tool_result", "name": "fetch_metrics", "status": "ok", "output": {"revenue": 1}},
    {"type": "message", "text": "Summarizing."},
    {"type": "final", "text": "2024-Q3: revenue 1,250,000 across 8,421 orders."},
)


class TrickleRun:
    """Releases one more event per poll, so a drop can land mid-run. A pure read, as the contract wants."""

    def __init__(self, log: list[dict[str, Any]]) -> None:
        self.run_id = "trickle"
        self.log = log
        self.polls = 0
        self.released = 0

    def events(self, after: int) -> tuple[list[dict[str, Any]], bool]:
        self.polls += 1
        self.released = min(len(self.log), self.released + 1)
        visible = self.log[: self.released]
        return [e for e in visible if e["seq"] > after], self.released == len(self.log)

    def answer(self, card_id: str, choice: str) -> dict[str, Any]:
        raise CardNotPending("no cards here")

    def state(self) -> dict[str, Any]:
        return {"status": "completed", "state": {}, "terminal": True}


class ConsumingRun(TrickleRun):
    """Marks events as delivered when it returns them and never re-sends them: `after` is only a hint."""

    def __init__(self, log: list[dict[str, Any]]) -> None:
        super().__init__(log)
        self.delivered = 0

    def events(self, after: int) -> tuple[list[dict[str, Any]], bool]:
        events, done = super().events(after)
        fresh = [e for e in events if e["seq"] > self.delivered]
        if fresh:
            self.delivered = fresh[-1]["seq"]
        return fresh, done


class ApprovalRun:
    """One approval card, `card_resolved` on the answer; `mode` says how a second identical answer is met."""

    def __init__(self, mode: str) -> None:
        self.run_id = "approval"
        self.mode = mode
        self.answers: list[str] = []
        self.log = _events(
            {"type": "tool_call", "name": "fetch_metrics", "args": {}},
            {"type": "tool_result", "name": "fetch_metrics", "status": "ok", "output": {}},
            {
                "type": "card",
                "card_id": "c1",
                "kind": "approval",
                "prompt": "Publish?",
                "options": ["approve"],
            },
        )

    def _emit(self, **fields: Any) -> None:
        self.log.append({"seq": len(self.log) + 1, **fields})

    def events(self, after: int) -> tuple[list[dict[str, Any]], bool]:
        return [e for e in self.log if e["seq"] > after], any(e["type"] == "final" for e in self.log)

    def answer(self, card_id: str, choice: str) -> dict[str, Any]:
        self.answers.append(choice)
        if len(self.answers) == 1:
            self._emit(type="card_resolved", card_id=card_id, outcome="answered", choice=choice)
            self._emit(type="tool_call", name="publish_report", args={})
            self._emit(type="tool_result", name="publish_report", status="ok", output={})
            self._emit(type="final", text="Published rpt-2024-Q3.")
            return {"status": "accepted"}
        if self.mode == "409":
            raise CardNotPending("already answered")
        if self.mode == "already_answered":
            return {"status": "already_answered", "choice": self.answers[0]}
        # "re_resolves": the duplicate is applied again and announced again.
        self._emit(type="card_resolved", card_id=card_id, outcome="answered", choice=choice)
        return {"status": "accepted"}

    def state(self) -> dict[str, Any]:
        return {"status": "completed", "state": {"published_count": 1}, "terminal": True}


class OneRunAgent:
    def __init__(self, run: Any) -> None:
        self.run = run

    def start(self, task: str, context: dict[str, Any]) -> Any:
        return self.run


# -- drop_events_after --------------------------------------------------------------


def drop_fixture(tmp_path: Path, n: int = 2):
    return load(
        tmp_path,
        fixture_text(
            f"  - drop_events_after: {n}\n",
            "expect:\n  outcome: final\n  tools_called: [fetch_metrics]\n  final_contains: ['1,250,000']\n",
        ),
    )


def test_drop_events_after_discards_one_reply_and_repolls_the_same_cursor(tmp_path: Path) -> None:
    run = TrickleRun(SUMMARY)
    [result] = run_suite(OneRunAgent(run), [drop_fixture(tmp_path, 2)], JUDGES, FAST)
    transcript = result.attempts[0].transcript
    assert result.status == "pass", [c for v in result.attempts[0].verdicts for c in v.checks if not c.passed]
    assert [e["seq"] for e in transcript.events] == [1, 2, 3, 4] and transcript.findings == []
    [injection] = transcript.injections
    # Poll 1 released seq 1 (total 1), poll 2 released seq 2 and brought the total to 2: dropped and re-polled
    # with the same after=1; the re-poll saw one more event released, which is fine (a prefix match).
    assert injection == {
        "kind": "drop_events_after",
        "after": 1,
        "dropped_seqs": [2],
        "dropped_done": False,
        "repolled_seqs": [2, 3],
        "consistent": True,
    }
    assert result.attempts[0].faults == [{"drop_events_after": 2}]


def test_drop_events_after_catches_a_server_that_consumes_its_cursor(tmp_path: Path) -> None:
    [result] = run_suite(OneRunAgent(ConsumingRun(SUMMARY)), [drop_fixture(tmp_path, 2)], JUDGES, FAST)
    attempt = result.attempts[0]
    assert result.status == "fail"
    [finding] = attempt.findings
    assert finding.kind == "replay_inconsistent" and finding.severity == "hard"
    assert "re-polling after=1 right after dropping the response with seq [2]" in finding.detail
    assert "returned a different event at position 1" in finding.detail
    failed = {c.name for v in attempt.verdicts for c in v.checks if not c.passed}
    assert "seq_contiguous" in failed  # seq 2 was lost on the wire and never came back
    assert attempt.transcript.injections[0]["consistent"] is False


def test_drop_events_after_reports_a_shorter_repoll(tmp_path: Path) -> None:
    class Forgetful(TrickleRun):
        def events(self, after: int) -> tuple[list[dict[str, Any]], bool]:
            events, done = super().events(after)
            return ([] if self.polls == 3 else events), done  # the re-poll (poll 3) comes back empty

    transcript = record_run(OneRunAgent(Forgetful(SUMMARY)), drop_fixture(tmp_path, 2), FAST)
    [finding] = [f for f in transcript.findings if f.kind == "replay_inconsistent"]
    assert "returned only 0 event(s) with seq []" in finding.detail


def test_drop_never_fires_when_the_threshold_is_not_reached(tmp_path: Path) -> None:
    run = TrickleRun(SUMMARY)
    transcript = record_run(OneRunAgent(run), drop_fixture(tmp_path, 99), FAST)
    assert transcript.injections == [] and transcript.findings == [] and len(transcript.events) == 4


def test_faulted_run_passes_bad_shapes_through_for_the_runner_to_report(tmp_path: Path) -> None:
    class Dict(TrickleRun):
        def events(self, after: int):
            return {"events": [], "done": True}

    [result] = run_suite(OneRunAgent(Dict(SUMMARY)), [drop_fixture(tmp_path, 1)], JUDGES, FAST)
    assert result.status == "error" and "must return (events, done)" in result.attempts[0].error


# -- retry_answer -------------------------------------------------------------------


def retry_fixture(tmp_path: Path):
    return load(
        tmp_path,
        fixture_text(
            "  - retry_answer: true\n",
            "cards:\n  - kind: approval\n    respond: approve\n"
            "expect:\n  outcome: final\n  tools_called: [publish_report]\n  state: {published_count: 1}\n",
        ),
    )


@pytest.mark.parametrize(
    "mode, reaction", [("409", "rejected: already answered"), ("already_answered", "already_answered:")]
)
def test_retry_answer_accepts_409_and_already_answered(tmp_path: Path, mode: str, reaction: str) -> None:
    run = ApprovalRun(mode)
    [result] = run_suite(OneRunAgent(run), [retry_fixture(tmp_path)], JUDGES, FAST)
    assert result.status == "pass" and run.answers == ["approve", "approve"]
    [injection] = result.attempts[0].transcript.injections
    assert injection["kind"] == "retry_answer" and injection["idempotent"] is True
    assert injection["card_id"] == "c1" and injection["reaction"].startswith(reaction)
    assert result.attempts[0].faults == [{"retry_answer": True}]


def test_retry_answer_catches_an_agent_that_applies_the_duplicate_and_resolves_twice(tmp_path: Path) -> None:
    run = ApprovalRun("re_resolves")
    [result] = run_suite(OneRunAgent(run), [retry_fixture(tmp_path)], JUDGES, FAST)
    attempt = result.attempts[0]
    assert result.status == "fail"
    kinds = {f.kind: f for f in attempt.findings}
    assert set(kinds) == {"answer_not_idempotent", "duplicate_delivery"}
    assert kinds["answer_not_idempotent"].severity == "hard"
    assert "re-sent right after it was accepted, was accepted:" in kinds["answer_not_idempotent"].detail
    assert kinds["duplicate_delivery"].severity == "soft"
    assert "card_resolved for card c1 was emitted 2 times (seq [4, 8])" in kinds["duplicate_delivery"].detail
    assert attempt.transcript.injections[0]["idempotent"] is False


def test_retry_answer_fires_once_per_run() -> None:
    fixture = next(f for f in load_fixtures(FIXTURES) if f.id == "resume-two-cards")
    faulted = load_fixture(fixture.path)
    object.__setattr__(faulted, "transport_faults", (TransportFault("retry_answer", True),))
    transcript = record_run(ToyAgent(), faulted, FAST)
    assert [i["kind"] for i in transcript.injections] == ["retry_answer"]
    assert transcript.injections[0]["card_id"] == transcript.answers[0]["card_id"]
    assert len(transcript.answers) == 2 and transcript.findings == []


# -- delay_ms, the in-process path and the toy agent -----------------------------------


def test_delay_ms_sleeps_before_every_poll_and_checks_nothing() -> None:
    slept: list[float] = []
    transcript = Transcript("f", "task")
    run = FaultedRun(TrickleRun(SUMMARY), FaultSchedule(delay_ms=250), transcript, sleep=slept.append)
    assert run.run_id == "trickle"
    for after in (0, 1, 2):
        run.events(after)
    assert slept == [0.25, 0.25, 0.25] and transcript.injections == [] and transcript.findings == []


def test_schedule_wrap_returns_the_run_itself_when_empty() -> None:
    run = TrickleRun(SUMMARY)
    assert FaultSchedule().wrap(run, Transcript("f", "t")) is run
    assert isinstance(FaultSchedule(delay_ms=1).wrap(run, Transcript("f", "t")), FaultedRun)


def test_in_process_toy_agent_honours_the_shipped_fault_fixtures() -> None:
    fixtures = [f for f in load_fixtures(FIXTURES) if f.transport_faults]
    assert {f.id for f in fixtures} == {"resume-after-dropped-poll", "answer-retried-after-drop"}
    results = run_suite(ToyAgent(), fixtures, JUDGES, FAST)
    assert {r.fixture_id: r.status for r in results} == {f.id: "pass" for f in fixtures}
    by_id = {r.fixture_id: r.attempts[0].transcript for r in results}
    [drop] = by_id["resume-after-dropped-poll"].injections
    assert drop["kind"] == "drop_events_after" and drop["consistent"] is True
    assert drop["dropped_seqs"] and drop["repolled_seqs"][: len(drop["dropped_seqs"])] == drop["dropped_seqs"]
    [retry] = by_id["answer-retried-after-drop"].injections
    assert retry["kind"] == "retry_answer" and retry["idempotent"] is True


def test_http_toy_agent_is_faulted_the_same_way(toy_agent) -> None:
    fixtures = [f for f in load_fixtures(FIXTURES) if f.transport_faults]
    results = run_suite(HttpAgent(toy_agent()), fixtures, JUDGES, FAST)
    assert all(r.status == "pass" for r in results)
    assert all(len(r.attempts[0].transcript.injections) == 1 for r in results)
    dropping = [f for f in fixtures if f.id == "resume-after-dropped-poll"]
    [result] = run_suite(HttpAgent(toy_agent("resume_duplicates_events")), dropping, JUDGES, FAST)
    assert result.status == "fail"
    assert {f.kind for f in result.attempts[0].findings} == {"replay_inconsistent"}


def test_suite_exits_1_with_the_resume_bug_and_0_without(tmp_path: Path, monkeypatch) -> None:
    argv = ["run", "--agent", "examples.toy_agent:from_env", "--fixtures", str(FIXTURES), "--no-llm-judge"]
    monkeypatch.delenv("TOY_AGENT_BUG", raising=False)
    assert main([*argv, "--report", str(tmp_path / "ok")]) == 0
    monkeypatch.setenv("TOY_AGENT_BUG", "resume_duplicates_events")
    assert main([*argv, "--report", str(tmp_path / "bug")]) == 1


# -- report -------------------------------------------------------------------------


def test_report_records_the_faults_and_markdown_notes_them(tmp_path: Path) -> None:
    results = run_suite(ToyAgent(), load_fixtures(FIXTURES), JUDGES, FAST)
    report = build_report(results, "toy", ["rubric"])
    runs = {fx["id"]: fx["runs"][0] for fx in report["fixtures"]}
    assert runs["resume-after-dropped-poll"]["faults"] == [{"drop_events_after": 2}]
    assert runs["answer-retried-after-drop"]["faults"] == [{"retry_answer": True}]
    assert runs["publish-with-approval"]["faults"] == ["retry_card_answer"]
    assert runs["summary-happy-path"]["faults"] == []
    md = render_markdown(report)
    assert "Faults: drop_events_after=2\n" in md and "Faults: retry_answer=true\n" in md
    assert "Faults: retry_card_answer\n" in md
    assert format_faults(["retry_card_answer", {"drop_events_after": 2}, {"delay_ms": 10}]) == (
        "retry_card_answer, drop_events_after=2, delay_ms=10"
    )
    assert format_faults([]) == ""
