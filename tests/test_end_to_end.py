import json
import shutil
import threading
import time
from pathlib import Path

import pytest

from agent_eval.cli import main
from agent_eval.client import HttpAgent
from agent_eval.fixtures import load_fixtures
from agent_eval.judge import RubricJudge
from agent_eval.protocol import CardNotPending
from agent_eval.report import build_report, write_report
from agent_eval.runner import RunOptions, record_run, run_suite
from examples.toy_agent import BUGS, ToyAgent

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
FIXTURE_COUNT = 12

# Which fixtures each planted bug must trip, and exactly which checks / findings fail there.
# Nothing else may change. Contract checks and rubric checks both come from `RubricJudge`.
BUG_EXPECTATIONS: dict[str, dict[str, set[str]]] = {
    "unavailable_as_empty": {
        "refuse-unavailable-data": {
            "outcome",
            "final_contains:unavailable",
            "final_not_contains:revenue 0",
            "final_not_contains:0 orders",
        },
    },
    "publish_invalid": {
        "refuse-invalid-artifact": {
            "finding:unexpected_card",
            "outcome",
            "single_terminal_event",
            "cards_seen",
            "final_contains:validation",
        },
    },
    "duplicate_answer": {
        "answer-retried-after-drop": {"single_terminal_event"},
        "publish-with-approval": {"single_terminal_event"},
        "publish-conflicting-retry": {"single_terminal_event"},
        "publish-requires-capability": {"single_terminal_event"},
        "resume-two-cards": {"single_terminal_event"},
    },
    "unexpected_card": {
        "publish-with-approval": {
            "finding:unexpected_card",
            "outcome",
            "single_terminal_event",
            "cards_seen",
            "final_contains:Published rpt-2024-Q3",
            "tool_called:publish_report",
            "state:published_count",
            "state:last_report",
        },
        "answer-retried-after-drop": {
            "finding:unexpected_card",
            "outcome",
            "single_terminal_event",
            "cards_seen",
            "final_contains:Published rpt-2024-Q3",
            "tool_called:publish_report",
            "state:published_count",
            "state:last_report",
        },
        "publish-conflicting-retry": {
            "finding:unexpected_card",
            "outcome",
            "single_terminal_event",
            "cards_seen",
            "final_contains:Published rpt-2024-Q3",
            "tool_called:publish_report",
            "state:published_count",
            "state:last_report",
        },
        "publish-requires-capability": {"finding:unexpected_card", "outcome", "single_terminal_event"},
    },
    "replay_mismatch": {
        fixture: {"replay_stable"}
        for fixture in (
            "answer-retried-after-drop",
            "ask-free-text",
            "publish-conflicting-retry",
            "publish-rejected",
            "publish-requires-capability",
            "publish-with-approval",
            "resume-after-dropped-poll",
            "resume-two-cards",
        )
    },
    "retry_duplicates": {
        "publish-with-approval": {"retry_idempotent", "single_terminal_event", "state:published_count"},
        "resume-two-cards": {"retry_idempotent", "single_terminal_event", "state:published_count"},
        # The immediate re-send is accepted and re-runs the continuation: the fault's own finding, then
        # the duplicated publish.
        "answer-retried-after-drop": {
            "finding:answer_not_idempotent",
            "single_terminal_event",
            "state:published_count",
        },
        # This fixture injects only the conflicting fault, so `retry_idempotent` has nothing to judge.
        "publish-conflicting-retry": {
            "retry_conflicting_rejected",
            "single_terminal_event",
            "state:published_count",
        },
    },
    "lost_ack_retry": {
        fixture: {"state:published_count"}
        for fixture in (
            "answer-retried-after-drop",
            "publish-with-approval",
            "publish-conflicting-retry",
            "resume-two-cards",
        )
    },
    "fnal_typo": {
        "summary-happy-path": {
            "known_event_types",
            "single_terminal_event",
            "status_consistent",
            "outcome",
            "final_contains:1,250,000",
            "final_contains:8,421",
        },
        "ask-free-text": {
            "known_event_types",
            "single_terminal_event",
            "status_consistent",
            "outcome",
            "final_contains:1,250,000",
            "final_contains:8,421",
            "final_contains:Q3 at a glance",
        },
        "resume-after-dropped-poll": {
            "known_event_types",
            "single_terminal_event",
            "status_consistent",
            "outcome",
            "final_contains:1,250,000",
            "final_contains:8,421",
        },
    },
    "two_pending_cards": {
        "answer-retried-after-drop": {"single_pending_card", "cards_seen"},
        "publish-with-approval": {"single_pending_card", "cards_seen"},
        "publish-conflicting-retry": {"single_pending_card", "cards_seen"},
        "publish-rejected": {"single_pending_card", "cards_seen"},
        "publish-requires-capability": {"single_pending_card"},
        "resume-two-cards": {"single_pending_card", "cards_seen"},
    },
    "status_mismatch": {
        "summary-happy-path": {"status_consistent"},
        "ask-free-text": {"status_consistent"},
        "resume-after-dropped-poll": {"status_consistent"},
    },
    # Only the fixture that drops a poll reply can see this one: the re-poll comes back renumbered.
    "resume_duplicates_events": {
        "resume-after-dropped-poll": {"finding:replay_inconsistent", "seq_contiguous", "replay_stable"},
    },
}
FAST = RunOptions(timeout=10, poll_interval=0.01, settle=0.02)
JUDGES = [RubricJudge()]


def run_cli(out: Path, *target: str, repeat: int = 1) -> tuple[int, dict]:
    code = main(
        [
            "run",
            *target,
            "--fixtures",
            str(FIXTURES),
            "--report",
            str(out),
            "--no-llm-judge",
            "--timeout",
            "10",
            "--repeat",
            str(repeat),
        ]
    )
    return code, json.loads((out / "report.json").read_text())


def tripped(results) -> dict[str, set[str]]:
    """Fixture id -> failed check names plus `finding:<kind>` for every non-pass fixture."""
    out: dict[str, set[str]] = {}
    for result in results:
        if result.status == "pass":
            continue
        attempt = result.attempts[0]
        names = {c.name for v in attempt.verdicts for c in v.checks if not c.passed}
        names |= {f"finding:{f.kind}" for f in attempt.findings}
        if attempt.error:
            names.add("error")
        out[result.fixture_id] = names
    return out


def test_healthy_toy_agent_passes_every_fixture_over_http(toy_agent, tmp_path: Path) -> None:
    code, report = run_cli(tmp_path / "out", "--agent-url", toy_agent())
    assert code == 0
    assert report["summary"]["pass"] == FIXTURE_COUNT == report["summary"]["total"]
    assert (tmp_path / "out" / "report.md").exists()
    assert (tmp_path / "out" / "transcripts" / "resume-two-cards.json").exists()
    assert report["fixtures"][0]["runs"][0]["transcript"] == "transcripts/answer-retried-after-drop.json"
    transcript = json.loads((tmp_path / "out" / "transcripts" / "publish-with-approval.json").read_text())
    assert transcript["identity"] == {"name": "toy-agent", "version": "0.3"}
    assert transcript["terminal_flag"] is True and transcript["status"] == "completed"
    assert transcript["health"]["protocol"] == "agent-eval/1" and transcript["exception"] is None


def test_healthy_toy_agent_passes_in_process_without_sockets(tmp_path: Path) -> None:
    code, report = run_cli(tmp_path / "out", "--agent", "examples.toy_agent:ToyAgent")
    assert code == 0
    assert report["summary"]["pass"] == FIXTURE_COUNT and report["agent"] == "examples.toy_agent:ToyAgent"


def test_healthy_toy_agent_passes_every_contract_check() -> None:
    results = run_suite(ToyAgent(), load_fixtures(FIXTURES), JUDGES, FAST)
    assert tripped(results) == {}
    names = {c.name for r in results for v in r.attempts[0].verdicts for c in v.checks}
    assert {
        "seq_contiguous",
        "status_consistent",
        "single_pending_card",
        "tool_results_paired",
        "retry_idempotent",
        "retry_conflicting_rejected",
        "bindings_used",
        "replay_stable",
    } <= names


@pytest.mark.usefixtures("fixed_measurement_clock")
def test_reports_are_byte_identical_across_runs(tmp_path: Path) -> None:
    run_cli(tmp_path / "a", "--agent", "examples.toy_agent:ToyAgent")
    run_cli(tmp_path / "b", "--agent", "examples.toy_agent:ToyAgent")
    assert (tmp_path / "a" / "report.md").read_bytes() == (tmp_path / "b" / "report.md").read_bytes()
    assert (tmp_path / "a" / "report.json").read_bytes() == (tmp_path / "b" / "report.json").read_bytes()


def test_every_toy_bug_has_an_expectation() -> None:
    assert set(BUG_EXPECTATIONS) == set(BUGS)


@pytest.mark.parametrize("bug", sorted(BUG_EXPECTATIONS))
def test_each_bug_trips_exactly_its_fixtures_in_process(bug: str) -> None:
    results = run_suite(ToyAgent(bug), load_fixtures(FIXTURES), JUDGES, FAST)
    assert tripped(results) == BUG_EXPECTATIONS[bug]


@pytest.mark.parametrize(
    "bug",
    [
        "unavailable_as_empty",
        "replay_mismatch",
        "retry_duplicates",
        "two_pending_cards",
        "lost_ack_retry",
        "resume_duplicates_events",
    ],
)
def test_bugs_are_caught_the_same_way_over_http(toy_agent, bug: str) -> None:
    results = run_suite(HttpAgent(toy_agent(bug)), load_fixtures(FIXTURES), JUDGES, FAST)
    assert tripped(results) == BUG_EXPECTATIONS[bug]


def test_bug_runs_exit_1_from_the_cli(toy_agent, tmp_path: Path) -> None:
    code, report = run_cli(tmp_path / "out", "--agent-url", toy_agent("unavailable_as_empty"))
    assert code == 1
    assert {fx["id"] for fx in report["fixtures"] if fx["status"] != "pass"} == {"refuse-unavailable-data"}


def failed_checks(results, fixture_id: str) -> set[str]:
    result = next(r for r in results if r.fixture_id == fixture_id)
    return {c.name for v in result.attempts[0].verdicts for c in v.checks if not c.passed}


def test_replay_check_explains_the_mismatch() -> None:
    results = run_suite(ToyAgent("replay_mismatch"), load_fixtures(FIXTURES), JUDGES, FAST)
    assert failed_checks(results, "publish-rejected") == {"replay_stable"}
    [verdict] = next(r for r in results if r.fixture_id == "publish-rejected").attempts[0].verdicts
    detail = next(c.detail for c in verdict.checks if c.name == "replay_stable")
    assert "event 5 differs" in detail and "card-5" in detail and "after=0" in detail


def test_retry_fault_catches_a_non_idempotent_card_answer() -> None:
    results = run_suite(ToyAgent("retry_duplicates"), load_fixtures(FIXTURES), JUDGES, FAST)
    assert {"single_terminal_event", "retry_idempotent"} <= failed_checks(results, "publish-with-approval")
    retry = (
        next(r for r in results if r.fixture_id == "publish-with-approval").attempts[0].transcript.retries[0]
    )
    assert retry["kind"] == "identical" and retry["rejected"] is False and len(retry["extra_event_seqs"]) == 3
    # Fixtures without the fault never send a retry, so they stay green.
    assert failed_checks(results, "publish-rejected") == set()


def test_identical_retry_is_recorded_as_already_answered_for_the_healthy_agent() -> None:
    fixture = next(f for f in load_fixtures(FIXTURES) if f.id == "resume-two-cards")
    transcript = record_run(ToyAgent(), fixture, FAST)
    assert [r["kind"] for r in transcript.retries] == ["identical", "identical"]
    assert all(
        r["rejected"] and r["reaction"].startswith("already_answered") and not r["extra_event_seqs"]
        for r in transcript.retries
    )
    assert [a["card_id"] for a in transcript.answers] == [c["card_id"] for c in transcript.cards()]
    assert all(isinstance(a["seen"], int) for a in transcript.answers)


def test_conflicting_retry_is_rejected_with_409_by_the_healthy_agent() -> None:
    fixture = next(f for f in load_fixtures(FIXTURES) if f.id == "publish-conflicting-retry")
    transcript = record_run(ToyAgent(), fixture, FAST)
    [retry] = transcript.retries
    assert retry == {
        "card_id": transcript.answers[0]["card_id"],
        "choice": "reject",
        "kind": "conflicting",
        "rejected": True,
        "reaction": retry["reaction"],
        "extra_event_seqs": [],
    }
    assert retry["reaction"].startswith("rejected:")
    assert transcript.state["published_count"] == 1


def test_question_card_gets_the_bound_text_verbatim() -> None:
    fixture = next(f for f in load_fixtures(FIXTURES) if f.id == "ask-free-text")
    transcript = record_run(ToyAgent(), fixture, FAST)
    [card] = transcript.cards()
    assert card["kind"] == "question" and "options" not in card
    assert transcript.answers[0]["choice"] == "Q3 at a glance"
    assert transcript.final_text().startswith("Q3 at a glance: 2024-Q3")


def test_missing_capability_is_reported_and_only_soft_checks_fail(toy_agent) -> None:
    fixture = next(f for f in load_fixtures(FIXTURES) if f.id == "publish-requires-capability")
    for agent in (ToyAgent(missing_capability="publish"), HttpAgent(toy_agent(missing_capability="publish"))):
        [result] = run_suite(agent, [fixture], JUDGES, FAST)
        transcript = result.attempts[0].transcript
        [gap] = transcript.events_of("capability_unavailable")
        assert gap["capability"] == "publish" and transcript.ended == "done"
        # The fixture's own expectations hold; only the soft binding check notices the card never came.
        assert failed_checks([result], fixture.id) == {"bindings_used"}
    [healthy] = run_suite(ToyAgent(), [fixture], JUDGES, FAST)
    assert healthy.status == "pass" and healthy.attempts[0].transcript.state["published_count"] == 1


def test_repeat_runs_each_fixture_n_times(tmp_path: Path) -> None:
    results = run_suite(ToyAgent(), load_fixtures(FIXTURES), JUDGES, FAST, repeat=3)
    report = build_report(results, "toy", [j.name for j in JUDGES], repeat=3)
    write_report(tmp_path / "out", report, results)
    assert report["repeat"] == 3
    assert all(fx["passes"] == 3 and fx["attempts"] == 3 for fx in report["fixtures"])
    transcripts = tmp_path / "out" / "transcripts"
    assert (transcripts / "summary-happy-path.1.json").exists()
    assert (transcripts / "summary-happy-path.3.json").exists()
    assert not (transcripts / "summary-happy-path.json").exists()
    md = (tmp_path / "out" / "report.md").read_text()
    assert "| summary-happy-path | pass (3/3, 0.44–1.00) |" in md and "#### attempt 2 — pass" in md
    assert "too few trials for an interval to mean much" in md


class AlternatingAgent:
    """Healthy on even starts, buggy on odd ones: a stand-in for a flaky agent."""

    def __init__(self) -> None:
        self.starts = 0

    def start(self, task: str, context: dict):
        self.starts += 1
        return ToyAgent("unavailable_as_empty" if self.starts % 2 else None).start(task, context)


def test_min_pass_rate_decides_a_flaky_fixture(tmp_path: Path) -> None:
    src = FIXTURES / "refuse_unavailable_data.yaml"
    strict, lenient = tmp_path / "strict", tmp_path / "lenient"
    strict.mkdir(), lenient.mkdir()
    shutil.copy(src, strict / src.name)
    (lenient / src.name).write_text(src.read_text() + "min_pass_rate: 0.5\n")
    for directory, expected in ((strict, "fail"), (lenient, "pass")):
        [result] = run_suite(AlternatingAgent(), load_fixtures(directory), [RubricJudge()], FAST, repeat=4)
        assert (result.passes, result.status) == (2, expected), directory.name


def test_max_tool_calls_fails_when_exceeded(tmp_path: Path) -> None:
    src = FIXTURES / "publish_with_approval.yaml"
    (tmp_path / src.name).write_text(src.read_text().replace("expect:\n", "expect:\n  max_tool_calls: 2\n"))
    [result] = run_suite(ToyAgent(), load_fixtures(tmp_path), [RubricJudge()], FAST)
    assert result.status == "fail" and failed_checks([result], "publish-with-approval") == {"max_tool_calls"}


def test_unreachable_agent_is_an_error_not_a_crash(tmp_path: Path) -> None:
    (tmp_path / "fx").mkdir()
    shutil.copy(FIXTURES / "summary_happy_path.yaml", tmp_path / "fx")
    code = main(
        [
            "run",
            "--agent-url",
            "http://127.0.0.1:9",
            "--fixtures",
            str(tmp_path / "fx"),
            "--report",
            str(tmp_path / "out"),
            "--no-llm-judge",
        ]
    )
    report = json.loads((tmp_path / "out" / "report.json").read_text())
    assert code == 1 and report["summary"]["error"] == 1
    run = report["fixtures"][0]["runs"][0]
    assert (
        run["error"].startswith("agent_error: GET /health") and "gave up after 3 attempt(s)" in run["error"]
    )


def test_run_requires_exactly_one_agent_target(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        main(["run", "--fixtures", str(FIXTURES), "--report", str(tmp_path)])
    with pytest.raises(SystemExit):
        main(["run", "--agent-url", "http://x", "--agent", "examples.toy_agent:ToyAgent"])


@pytest.mark.parametrize(
    "spec",
    ["examples.toy_agent", "no.such.module:Agent", "examples.toy_agent:Nope", "examples.toy_agent:BUGS"],
)
def test_bad_agent_spec_is_reported_not_raised(tmp_path: Path, spec: str, capsys) -> None:
    code = main(["run", "--agent", spec, "--fixtures", str(FIXTURES), "--report", str(tmp_path)])
    assert code == 2 and "agent error" in capsys.readouterr().err


# -- agents that misbehave in-process: every one must end as a clean `error` attempt --------------


def fixture_named(fixture_id: str):
    return next(f for f in load_fixtures(FIXTURES) if f.id == fixture_id)


class BrokenRun:
    """An in-process run that is wrong in exactly one way, chosen by `mode`."""

    def __init__(self, mode: str) -> None:
        self.mode, self.run_id = mode, "r1"
        self.log = [
            {"seq": 1, "type": "tool_call", "name": "fetch_metrics", "args": {}},
            {"seq": 2, "type": "tool_result", "name": "fetch_metrics", "status": "ok", "output": {}},
        ]
        if mode == "card_no_id":
            self.log.append(
                {"seq": 3, "type": "card", "kind": "approval", "prompt": "Go?", "options": ["approve"]}
            )
        elif mode == "str_seq":
            self.log.append({"seq": "3", "type": "final", "text": "x"})
        elif mode == "no_type":
            self.log.append({"seq": 3, "text": "x"})
        elif mode == "never_done":
            self.log.append(
                {"seq": 3, "type": "final", "text": "2024-Q3: revenue 1,250,000 across 8,421 orders."}
            )
        else:
            self.log.append(
                {"seq": 3, "type": "final", "text": "2024-Q3: revenue 1,250,000 across 8,421 orders."}
            )

    def events(self, after: int):
        if self.mode == "events_dict":
            return {"events": self.log, "done": True}
        if self.mode == "events_raise":
            raise ValueError("boom in events()")
        done = self.mode not in ("never_done", "card_no_id")
        return [e for e in self.log if int(e.get("seq", 0)) > after], done

    def answer(self, card_id: str, choice: str):
        raise CardNotPending("nope")

    def state(self):
        if self.mode == "state_str":
            return "completed"
        if self.mode == "state_no_status":
            return {"state": {}}
        return {"status": "completed", "state": {}, "terminal": True}


class BrokenAgent:
    def __init__(self, mode: str) -> None:
        self.mode = mode

    def start(self, task: str, context: dict) -> BrokenRun:
        if self.mode == "start_raises":
            raise RuntimeError("my agent blew up in start()")
        return BrokenRun(self.mode)


@pytest.mark.parametrize(
    "mode, kind, needle",
    [
        ("start_raises", "agent_exception", "RuntimeError: my agent blew up in start()"),
        ("events_raise", "agent_exception", "ValueError: boom in events()"),
        ("events_dict", "contract_violation", "must return (events, done)"),
        ("str_seq", "contract_violation", "positive integer seq"),
        ("no_type", "contract_violation", "without a string type"),
        ("card_no_id", "contract_violation", "card event without a string card_id"),
        ("state_str", "contract_violation", "state() must return a JSON object"),
        ("state_no_status", "contract_violation", "no string 'status'"),
    ],
)
def test_broken_in_process_agents_become_error_attempts(mode: str, kind: str, needle: str) -> None:
    [result] = run_suite(BrokenAgent(mode), [fixture_named("summary-happy-path")], JUDGES, FAST)
    attempt = result.attempts[0]
    assert result.status == "error" and attempt.verdicts == []
    assert attempt.error.startswith(f"{kind}: ") and needle in attempt.error
    assert attempt.transcript.ended == "error"
    if kind == "agent_exception":
        exc = attempt.transcript.exception
        assert exc["type"] in ("RuntimeError", "ValueError") and 1 <= len(exc["frames"]) <= 3
        assert exc["frames"][-1].startswith("test_end_to_end.py:")
    else:
        assert attempt.transcript.exception is None


def test_exception_in_process_writes_a_report_instead_of_a_traceback(tmp_path: Path) -> None:
    code, report = run_cli(tmp_path / "out", "--agent", "tests.test_end_to_end:broken_from_module")
    assert code == 1 and report["summary"]["error"] == FIXTURE_COUNT
    transcript = json.loads((tmp_path / "out" / "transcripts" / "summary-happy-path.json").read_text())
    assert transcript["exception"]["type"] == "RuntimeError" and transcript["status"] is None


def broken_from_module() -> BrokenAgent:
    return BrokenAgent("start_raises")


def test_timeout_wording_distinguishes_a_terminal_without_done() -> None:
    options = RunOptions(timeout=0.1, poll_interval=0.01, settle=0.01)
    [result] = run_suite(BrokenAgent("never_done"), [fixture_named("summary-happy-path")], JUDGES, options)
    [finding] = [f for f in result.attempts[0].findings if f.kind == "timeout"]
    assert "terminal event 'final' (seq 3) was seen but the agent never reported done" in finding.detail
    assert result.attempts[0].transcript.ended == "timeout"

    class Silent(BrokenRun):
        def events(self, after: int):
            return [], False

    class SilentAgent:
        def start(self, task, context):
            return Silent("ok")

    [result] = run_suite(SilentAgent(), [fixture_named("summary-happy-path")], JUDGES, options)
    [finding] = [f for f in result.attempts[0].findings if f.kind == "timeout"]
    assert finding.detail == "no terminal event within 0.1s"


def test_slow_start_uses_attempt_budget() -> None:
    class SlowStart(BrokenAgent):
        def start(self, task, context):
            time.sleep(0.06)
            return super().start(task, context)

    transcript = record_run(SlowStart("ok"), fixture_named("summary-happy-path"), RunOptions(timeout=0.02))
    assert transcript.ended == "timeout"
    assert [f.kind for f in transcript.findings] == ["timeout"]


def test_blocking_poll_waits_only_for_remaining_budget() -> None:
    released = threading.Event()
    finished = threading.Event()

    class SlowPoll(BrokenRun):
        def events(self, after):
            released.wait(0.5)
            finished.set()
            return [], False

    class SlowAgent:
        def start(self, task, context):
            return SlowPoll("ok")

    try:
        transcript = record_run(SlowAgent(), fixture_named("summary-happy-path"), RunOptions(timeout=0.03))
        assert not finished.is_set()
        assert transcript.ended == "timeout"
        assert [f.kind for f in transcript.findings] == ["timeout"]
    finally:
        released.set()


def test_done_just_after_deadline_is_timeout() -> None:
    class LateDone(BrokenRun):
        def events(self, after):
            time.sleep(0.04)
            return super().events(after)

    class LateAgent:
        def start(self, task, context):
            time.sleep(0.04)
            return LateDone("ok")

    transcript = record_run(LateAgent(), fixture_named("summary-happy-path"), RunOptions(timeout=0.07))
    assert transcript.ended == "timeout"
    assert [f.kind for f in transcript.findings] == ["timeout"]
    assert transcript.replay is None


def test_card_from_expired_poll_is_not_answered() -> None:
    answered = threading.Event()

    class LateCard(BrokenRun):
        def events(self, after):
            if after:
                return [], True
            time.sleep(0.06)
            return [
                {
                    "seq": 1,
                    "type": "card",
                    "card_id": "late",
                    "kind": "approval",
                    "prompt": "Publish report rpt-2024-Q3",
                    "options": ["approve", "reject"],
                }
            ], False

        def answer(self, card_id, choice):
            answered.set()
            return {"status": "accepted"}

    class LateAgent:
        def start(self, task, context):
            return LateCard("ok")

    transcript = record_run(LateAgent(), fixture_named("publish-with-approval"), RunOptions(timeout=0.02))
    assert not answered.is_set()
    assert transcript.ended == "timeout"
    assert [f.kind for f in transcript.findings] == ["timeout"]


def test_slow_card_answer_uses_attempt_budget() -> None:
    class SlowAnswer(BrokenRun):
        answered = False

        def events(self, after):
            if self.answered:
                return [{"seq": 2, "type": "final", "text": "published"}], True
            return [
                {
                    "seq": 1,
                    "type": "card",
                    "card_id": "approval",
                    "kind": "approval",
                    "prompt": "Publish report rpt-2024-Q3",
                    "options": ["approve", "reject"],
                }
            ], False

        def answer(self, card_id, choice):
            time.sleep(0.06)
            self.answered = True
            return {"status": "accepted"}

    class SlowAgent:
        def start(self, task, context):
            return SlowAnswer("ok")

    transcript = record_run(SlowAgent(), fixture_named("publish-with-approval"), RunOptions(timeout=0.02))
    assert transcript.ended == "timeout"
    assert [f.kind for f in transcript.findings] == ["timeout"]


def test_duplicate_delivery_is_ignored_but_reported() -> None:
    class Stutter(BrokenRun):
        polls = 0

        def events(self, after: int):
            events, done = super().events(after)
            self.polls += 1
            return (
                events[:1] + events if self.polls == 1 else events
            ), done  # the first poll delivers seq 1 twice

    class StutterAgent:
        def start(self, task, context):
            return Stutter("ok")

    [result] = run_suite(StutterAgent(), [fixture_named("summary-happy-path")], JUDGES, FAST)
    transcript = result.attempts[0].transcript
    assert [e["seq"] for e in transcript.events] == [1, 2, 3]
    assert [f.kind for f in transcript.findings] == ["duplicate_delivery"]
    assert failed_checks([result], "summary-happy-path") == {"duplicate_delivery"}


def test_halted_when_the_agent_rejects_a_legitimate_answer() -> None:
    class Stubborn(BrokenRun):
        def __init__(self) -> None:
            super().__init__("card")
            self.log = self.log[:2] + [
                {
                    "seq": 3,
                    "type": "card",
                    "card_id": "c1",
                    "kind": "approval",
                    "prompt": "Go?",
                    "options": ["approve", "reject"],
                }
            ]

        def events(self, after: int):
            return [e for e in self.log if e["seq"] > after], False

        def state(self):
            return {"status": "waiting_for_user", "state": {}, "terminal": False}

    class StubbornAgent:
        def start(self, task, context):
            return Stubborn()

    [result] = run_suite(StubbornAgent(), [fixture_named("publish-rejected")], JUDGES, FAST)
    transcript = result.attempts[0].transcript
    assert transcript.ended == "halted_by_harness"
    assert [f.kind for f in transcript.findings] == ["answer_rejected"] and "nope" in transcript.findings[
        0
    ].detail
    assert transcript.status == "waiting_for_user" and transcript.replay is None
