import json
from pathlib import Path

from agent_eval.cli import compare_reports, main
from agent_eval.judge import Verdict
from agent_eval.report import AttemptResult, FixtureResult, build_report, render_markdown


def attempt(n: int, status: str) -> AttemptResult:
    return AttemptResult(n, status, [Verdict("rubric", status == "pass")])


def test_fixture_status_aggregates_attempts_against_min_pass_rate() -> None:
    attempts = [attempt(1, "pass"), attempt(2, "fail"), attempt(3, "pass"), attempt(4, "finding")]
    assert FixtureResult("f", "t", 1.0, attempts).status == "finding"  # the most severe non-pass status
    assert FixtureResult("f", "t", 0.5, attempts).status == "pass"
    assert FixtureResult("f", "t", 0.5, attempts).passes == 2
    assert FixtureResult("f", "t", 1.0, [attempt(1, "pass")]).status == "pass"
    assert FixtureResult("f", "t", 1.0, [attempt(1, "fail"), attempt(2, "error")]).status == "error"


def test_report_shape_and_transcript_names_depend_on_repeat() -> None:
    single = build_report([FixtureResult("f", "t", 1.0, [attempt(1, "pass")])], "agent", ["rubric"])
    assert single["fixtures"][0]["runs"][0]["transcript"] == "transcripts/f.json"
    assert "| f | pass | 0/0 |  |" in render_markdown(single)
    triple = build_report([FixtureResult("f", "t", 1.0, [attempt(n, "pass") for n in (1, 2, 3)])],
                          "agent", ["rubric"], repeat=3)
    assert [r["transcript"] for r in triple["fixtures"][0]["runs"]] == [f"transcripts/f.{n}.json" for n in (1, 2, 3)]
    md = render_markdown(triple)
    assert "Attempts per fixture: 3" in md and "| f | pass (3/3) |" in md and "#### attempt 3 — pass" in md


def test_compare_flags_regressions_only() -> None:
    base = {"a": "pass", "b": "pass", "c": "fail", "gone": "pass"}
    lines, regressed = compare_reports(base, {"a": "pass", "b": "fail", "c": "pass", "new_ok": "pass", "new_bad": "finding"})
    text = "\n".join(lines)
    assert regressed
    assert "| b | pass | fail | regression |" in text
    assert "| c | fail | pass | improvement |" in text
    assert "new fixture `new_ok`: pass" in text and "new fixture `new_bad`: finding (regression)" in text
    assert "removed fixture `gone` (was pass)" in text
    assert not compare_reports(base, {**base, "c": "pass"})[1]  # improvement alone is fine
    assert not compare_reports(base, {"a": "pass", "b": "pass", "c": "fail"})[1]  # a removal is not a regression
    lines, regressed = compare_reports(base, base)
    assert not regressed and lines == ["No status changes across 4 fixture(s)."]


def write_report(path: Path, statuses: dict[str, str]) -> Path:
    path.write_text(json.dumps({"fixtures": [{"id": k, "status": v} for k, v in statuses.items()]}))
    return path


def test_compare_command_exit_codes(tmp_path: Path, capsys) -> None:
    base = write_report(tmp_path / "base.json", {"a": "pass", "b": "fail"})
    same = write_report(tmp_path / "same.json", {"a": "pass", "b": "fail"})
    better = write_report(tmp_path / "better.json", {"a": "pass", "b": "pass"})
    worse = write_report(tmp_path / "worse.json", {"a": "error", "b": "fail"})
    assert main(["compare", str(base), str(same)]) == 0
    assert main(["compare", str(base), str(better)]) == 0
    assert main(["compare", str(base), str(worse)]) == 1
    assert "| a | pass | error | regression |" in capsys.readouterr().out
    assert main(["compare", str(base), str(tmp_path / "missing.json")]) == 2
