import json
import shutil
from pathlib import Path

import pytest

from agent_eval.cli import main
from agent_eval.fixtures import load_fixtures
from agent_eval.judge import RubricJudge
from agent_eval.runner import RunOptions, run_suite
from examples.toy_agent import BUGS, ToyAgent

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

# Which fixtures each planted bug must trip, and with which status. Nothing else may change.
BUG_EXPECTATIONS = {
    "unavailable_as_empty": {"refuse-unavailable-data": "fail"},
    "publish_invalid": {"refuse-invalid-artifact": "finding"},
    "duplicate_answer": {"publish-with-approval": "fail", "resume-two-cards": "fail"},
    "unexpected_card": {"publish-with-approval": "finding"},
    "replay_mismatch": {"publish-rejected": "fail", "publish-with-approval": "fail", "resume-two-cards": "fail"},
    "retry_duplicates": {"publish-with-approval": "fail", "resume-two-cards": "fail"},
}
FAST = RunOptions(timeout=10, poll_interval=0.01, settle=0.02)


def run_cli(out: Path, *target: str, repeat: int = 1) -> tuple[int, dict]:
    code = main(["run", *target, "--fixtures", str(FIXTURES), "--report", str(out),
                 "--no-llm-judge", "--timeout", "10", "--repeat", str(repeat)])
    return code, json.loads((out / "report.json").read_text())


def test_healthy_toy_agent_passes_every_fixture_over_http(toy_agent, tmp_path: Path) -> None:
    code, report = run_cli(tmp_path / "out", "--agent-url", toy_agent())
    assert code == 0
    assert report["summary"] == {"total": 7, "pass": 7, "fail": 0, "finding": 0, "error": 0}
    assert (tmp_path / "out" / "report.md").exists()
    assert (tmp_path / "out" / "transcripts" / "resume-two-cards.json").exists()
    assert report["fixtures"][0]["runs"][0]["transcript"] == "transcripts/publish-rejected.json"


def test_healthy_toy_agent_passes_in_process_without_sockets(tmp_path: Path) -> None:
    code, report = run_cli(tmp_path / "out", "--agent", "examples.toy_agent:ToyAgent")
    assert code == 0
    assert report["summary"]["pass"] == 7 and report["agent"] == "examples.toy_agent:ToyAgent"
    checks = {c["name"] for fx in report["fixtures"] for v in fx["runs"][0]["verdicts"] for c in v["checks"]}
    assert {"replay_stable", "retry_idempotent", "max_tool_calls"} <= checks


def test_reports_are_byte_identical_across_runs(tmp_path: Path) -> None:
    run_cli(tmp_path / "a", "--agent", "examples.toy_agent:ToyAgent")
    run_cli(tmp_path / "b", "--agent", "examples.toy_agent:ToyAgent")
    assert (tmp_path / "a" / "report.md").read_bytes() == (tmp_path / "b" / "report.md").read_bytes()
    assert (tmp_path / "a" / "report.json").read_bytes() == (tmp_path / "b" / "report.json").read_bytes()


def test_every_toy_bug_has_an_expectation() -> None:
    assert set(BUG_EXPECTATIONS) == set(BUGS)


@pytest.mark.parametrize("bug", sorted(BUG_EXPECTATIONS))
def test_each_bug_is_caught_in_process(bug: str) -> None:
    results = run_suite(ToyAgent(bug), load_fixtures(FIXTURES), [RubricJudge()], FAST)
    observed = {r.fixture_id: r.status for r in results if r.status != "pass"}
    assert observed == BUG_EXPECTATIONS[bug]


@pytest.mark.parametrize("bug", ["unavailable_as_empty", "replay_mismatch", "retry_duplicates"])
def test_bugs_are_caught_the_same_way_over_http(toy_agent, tmp_path: Path, bug: str) -> None:
    code, report = run_cli(tmp_path / "out", "--agent-url", toy_agent(bug))
    assert code == 1
    observed = {fx["id"]: fx["status"] for fx in report["fixtures"] if fx["status"] != "pass"}
    assert observed == BUG_EXPECTATIONS[bug]


def failed_checks(results, fixture_id: str) -> set[str]:
    result = next(r for r in results if r.fixture_id == fixture_id)
    return {c.name for v in result.attempts[0].verdicts for c in v.checks if not c.passed}


def test_replay_check_explains_the_mismatch() -> None:
    results = run_suite(ToyAgent("replay_mismatch"), load_fixtures(FIXTURES), [RubricJudge()], FAST)
    assert failed_checks(results, "publish-rejected") == {"replay_stable"}
    verdict = next(r for r in results if r.fixture_id == "publish-rejected").attempts[0].verdicts[0]
    detail = next(c.detail for c in verdict.checks if c.name == "replay_stable")
    assert "event 5 differs" in detail and "card-5" in detail and "after=0" in detail


def test_retry_fault_catches_a_non_idempotent_card_answer() -> None:
    results = run_suite(ToyAgent("retry_duplicates"), load_fixtures(FIXTURES), [RubricJudge()], FAST)
    assert {"single_terminal_event", "retry_idempotent"} <= failed_checks(results, "publish-with-approval")
    retry = next(r for r in results if r.fixture_id == "publish-with-approval").attempts[0].transcript.retries[0]
    assert retry["rejected"] is False and len(retry["extra_event_seqs"]) == 3
    # Fixtures without the fault never send a retry, so they stay green.
    assert failed_checks(results, "publish-rejected") == set()


def test_repeat_runs_each_fixture_n_times(tmp_path: Path) -> None:
    code, report = run_cli(tmp_path / "out", "--agent", "examples.toy_agent:ToyAgent", repeat=3)
    assert code == 0 and report["repeat"] == 3
    assert all(fx["passes"] == 3 and fx["attempts"] == 3 for fx in report["fixtures"])
    transcripts = tmp_path / "out" / "transcripts"
    assert (transcripts / "summary-happy-path.1.json").exists()
    assert (transcripts / "summary-happy-path.3.json").exists()
    assert not (transcripts / "summary-happy-path.json").exists()
    md = (tmp_path / "out" / "report.md").read_text()
    assert "| summary-happy-path | pass (3/3) |" in md and "#### attempt 2 — pass" in md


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
    code, report = run_cli(tmp_path / "out", "--agent-url", "http://127.0.0.1:9")
    assert code == 1
    assert report["summary"]["error"] == 7


def test_run_requires_exactly_one_agent_target(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        main(["run", "--fixtures", str(FIXTURES), "--report", str(tmp_path)])
    with pytest.raises(SystemExit):
        main(["run", "--agent-url", "http://x", "--agent", "examples.toy_agent:ToyAgent"])


@pytest.mark.parametrize("spec", ["examples.toy_agent", "no.such.module:Agent", "examples.toy_agent:Nope",
                                  "examples.toy_agent:BUGS"])
def test_bad_agent_spec_is_reported_not_raised(tmp_path: Path, spec: str, capsys) -> None:
    code = main(["run", "--agent", spec, "--fixtures", str(FIXTURES), "--report", str(tmp_path)])
    assert code == 2 and "agent error" in capsys.readouterr().err
