"""`run_suite(jobs=N)` / `agent-eval run --jobs N`: concurrent fixtures, identical report."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest

from agent_eval.cli import main
from agent_eval.fixtures import load_fixtures
from agent_eval.judge import RubricJudge
from agent_eval.report import build_report
from agent_eval.runner import RunOptions, run_suite
from examples.toy_agent.agent import ToyAgent

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _statuses(results):  # type: ignore[no-untyped-def]
    return [(r.fixture_id, r.status, [a.status for a in r.attempts]) for r in results]


def test_jobs_keeps_fixture_order_and_statuses() -> None:
    fixtures = load_fixtures(FIXTURES)
    serial = run_suite(ToyAgent(), fixtures, [RubricJudge()])
    parallel = run_suite(ToyAgent(), fixtures, [RubricJudge()], jobs=4)
    assert [r.fixture_id for r in parallel] == [f.id for f in fixtures]
    assert _statuses(parallel) == _statuses(serial)
    assert all(r.status == "pass" for r in parallel)


@pytest.mark.usefixtures("fixed_measurement_clock")
def test_jobs_report_is_byte_identical_to_serial() -> None:
    fixtures = load_fixtures(FIXTURES)
    judges = [RubricJudge()]
    a = build_report(run_suite(ToyAgent(), fixtures, judges), "toy", ["rubric"], 1, fixtures=fixtures)
    b = build_report(run_suite(ToyAgent(), fixtures, judges, jobs=3), "toy", ["rubric"], 1, fixtures=fixtures)
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def test_jobs_with_a_planted_bug_still_names_it() -> None:
    fixtures = load_fixtures(FIXTURES)
    results = run_suite(ToyAgent(bug="unavailable_as_empty"), fixtures, [RubricJudge()], jobs=4)
    by_id = {r.fixture_id: r.status for r in results}
    assert by_id["refuse-unavailable-data"] == "fail"
    assert sum(1 for s in by_id.values() if s == "pass") >= len(by_id) - 2


class _SlowAgent(ToyAgent):
    """ToyAgent that sleeps on start and records how many runs overlapped."""

    def __init__(self) -> None:
        super().__init__()
        self._lock = threading.Lock()
        self.active = 0
        self.peak = 0

    def start(self, *args, **kwargs):  # type: ignore[no-untyped-def,override]
        with self._lock:
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            time.sleep(0.15)
            return super().start(*args, **kwargs)
        finally:
            with self._lock:
                self.active -= 1


def test_jobs_actually_overlaps_runs() -> None:
    fixtures = load_fixtures(FIXTURES)[:4]
    agent = _SlowAgent()
    started = time.monotonic()
    run_suite(agent, fixtures, [RubricJudge()], RunOptions(timeout=10), jobs=4)
    elapsed = time.monotonic() - started
    assert agent.peak >= 2
    assert elapsed < 4 * 0.15 * 4  # generous: well under four fully serial sleeps per attempt


def test_jobs_must_be_positive() -> None:
    with pytest.raises(ValueError, match="jobs"):
        run_suite(ToyAgent(), load_fixtures(FIXTURES)[:1], [RubricJudge()], jobs=0)


def test_cli_rejects_jobs_below_one(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(
        [
            "run",
            "--agent",
            "examples.toy_agent:ToyAgent",
            "--fixtures",
            str(FIXTURES),
            "--report",
            str(tmp_path / "out"),
            "--jobs",
            "0",
            "--judge",
            "none",
        ]
    )
    assert code == 2
    assert "--jobs must be at least 1" in capsys.readouterr().err


def test_cli_jobs_runs_and_exits_zero(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(
        [
            "run",
            "--agent",
            "examples.toy_agent:ToyAgent",
            "--fixtures",
            str(FIXTURES),
            "--report",
            str(tmp_path / "out"),
            "--jobs",
            "4",
            "--judge",
            "none",
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "pass" in out and (tmp_path / "out" / "report.json").exists()
