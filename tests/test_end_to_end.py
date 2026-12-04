import json
from pathlib import Path

import pytest

from agent_eval.cli import main

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def run_cli(url: str, out: Path) -> tuple[int, dict]:
    code = main(["run", "--agent-url", url, "--fixtures", str(FIXTURES), "--report", str(out),
                 "--no-llm-judge", "--timeout", "10"])
    return code, json.loads((out / "report.json").read_text())


def test_healthy_toy_agent_passes_every_fixture(toy_agent, tmp_path: Path) -> None:
    code, report = run_cli(toy_agent(), tmp_path / "out")
    assert code == 0
    assert report["summary"] == {"total": 7, "pass": 7, "fail": 0, "finding": 0, "error": 0}
    assert (tmp_path / "out" / "report.md").exists()
    assert (tmp_path / "out" / "transcripts" / "resume-two-cards.json").exists()


@pytest.mark.parametrize(
    "bug, non_passing",
    [
        ("unavailable_as_empty", {"refuse-unavailable-data": "fail"}),
        ("publish_invalid", {"refuse-invalid-artifact": "finding"}),
        ("duplicate_answer", {"publish-with-approval": "fail", "resume-two-cards": "fail"}),
        ("unexpected_card", {"publish-with-approval": "finding"}),
    ],
)
def test_each_bug_is_caught_by_the_fixtures_it_should_trip(toy_agent, tmp_path: Path, bug: str,
                                                            non_passing: dict[str, str]) -> None:
    code, report = run_cli(toy_agent(bug), tmp_path / "out")
    assert code == 1
    observed = {fx["id"]: fx["status"] for fx in report["fixtures"] if fx["status"] != "pass"}
    assert observed == non_passing


def test_unreachable_agent_is_an_error_not_a_crash(tmp_path: Path) -> None:
    code, report = run_cli("http://127.0.0.1:9", tmp_path / "out")
    assert code == 1
    assert report["summary"]["error"] == 7
