"""The pull-request comment: `build_comment`, `compare --markdown/--json` and `run --summary-md`."""

from __future__ import annotations

import json
from pathlib import Path

from agent_eval import __version__
from agent_eval.cli import main
from agent_eval.comment import MARKER, build_comment, change_label, regressed_fixtures

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "baseline" / "report.json"


def fixture(fid: str, status: str, *, checks: list[tuple[str, bool]] | None = None, **extra: object) -> dict:
    checks = checks if checks is not None else [("outcome", status == "pass")]
    return {
        "id": fid,
        "status": status,
        "attempts": 1,
        "passes": 1 if status == "pass" else 0,
        "runs": [
            {
                "attempt": 1,
                "status": status,
                "error": None,
                "findings": [],
                "verdicts": [
                    {
                        "judge": "rubric",
                        "skipped": False,
                        "blocked_by": [],
                        "checks": [
                            {"name": n, "passed": ok, "detail": f"{n} detail", "severity": "hard"}
                            for n, ok in checks
                        ],
                    }
                ],
            }
        ],
        **extra,
    }


def report(*fixtures: dict, identity: dict | None = None, repeat: int = 1, **extra: object) -> dict:
    ordered = sorted(fixtures, key=lambda f: f["id"])
    summary = {
        s: sum(1 for f in ordered if f["status"] == s)
        for s in ("pass", "blocked", "partial", "fail", "error")
    }
    summary["total"] = len(ordered)
    return {
        "agent": "tests:agent",
        "identity": identity or {"name": "bot", "version": "1"},
        "judges": ["rubric"],
        "repeat": repeat,
        "summary": summary,
        "fixtures": ordered,
        **extra,
    }


def test_regressed_fixtures_is_the_shared_definition() -> None:
    base = report(fixture("a", "pass"), fixture("b", "fail"), fixture("gone", "pass"))
    cur = report(
        fixture("a", "fail"), fixture("b", "fail"), fixture("new_ok", "pass"), fixture("new_bad", "partial")
    )
    assert regressed_fixtures(base, cur) == ["a", "gone", "new_bad"]
    assert regressed_fixtures(base, cur, allow_removed=True) == ["a", "new_bad"]
    assert regressed_fixtures(base, base) == []
    assert change_label("pass", "fail") == "regression" and change_label("fail", "pass") == "improvement"
    assert change_label("fail", "partial") == "changed" and change_label("pass", "pass") == ""
    assert change_label(None, "pass") == "new" and change_label(None, "fail") == "new (regression)"
    assert change_label("pass", None) == "removed (regression)"
    assert change_label("pass", None, allow_removed=True) == "removed"
    assert change_label("fail", None) == "removed"


def test_comment_without_a_baseline_lists_every_fixture_and_the_failing_checks() -> None:
    cur = report(
        fixture("a", "pass"), fixture("b", "fail", checks=[("outcome", False), ("tool_called", True)])
    )
    markdown, regressions = build_comment(cur)
    assert markdown.startswith(MARKER + "\n### agent-eval: 1 failing fixture\n") and regressions == []
    assert "**2 fixtures: 1 pass, 0 partial, 1 fail, 0 blocked, 0 error**" in markdown
    assert "agent `tests:agent` (bot 1) · judges: rubric" in markdown
    assert "| Fixture | Status | Checks |" in markdown and "| a | pass | 1/1 |" in markdown
    assert "| b | fail | 1/2 |" in markdown
    assert "**Failing checks**\n\n- `b` (fail): outcome\n" in markdown
    assert markdown.rstrip().endswith(f"<sub>agent-eval-skeleton {__version__}</sub>")
    green, _ = build_comment(report(fixture("a", "pass")))
    assert "### agent-eval: all 1 fixture pass" in green and "Failing checks" not in green
    partial, _ = build_comment(report(fixture("a", "partial")))
    assert "### agent-eval: none of 1 fixtures failing" in partial
    strict, _ = build_comment(report(fixture("a", "partial")), strict=True)
    assert "### agent-eval: 1 failing fixture" in strict and "(strict: partial counts as failing)" in strict


def test_comment_against_a_baseline_marks_regressions_improvements_new_and_removed() -> None:
    base = report(fixture("a", "pass"), fixture("b", "fail"), fixture("gone", "pass"))
    cur = report(
        fixture("a", "fail"), fixture("b", "pass"), fixture("fresh", "pass"), fixture("bad", "partial")
    )
    markdown, regressions = build_comment(cur, base, link="https://ci.example/run/1")
    assert regressions == ["a", "bad", "gone"]
    assert "### agent-eval: 3 regressions, 1 failing fixture" in markdown
    assert "Regressions: `a`, `bad`, `gone`" in markdown
    assert "| Fixture | Baseline | Current | Change |" in markdown
    assert "| a | pass | fail | **regression** |" in markdown
    assert "| b | fail | pass | improvement |" in markdown
    assert "| fresh | — | pass | new |" in markdown
    assert "| bad | — | partial | **new (regression)** |" in markdown
    assert "| gone | pass | — | **removed (regression)** |" in markdown
    assert "- `a` (fail): outcome" in markdown and "- `bad` (partial): outcome" in markdown
    assert "Full report and transcripts: https://ci.example/run/1 · agent-eval-skeleton" in markdown
    assert "Identity mismatch" not in markdown
    same, none = build_comment(base, base)
    assert none == [] and "### agent-eval: no regression, 1 failing fixture" in same
    assert "| a | pass | pass |  |" in same


def test_comment_warns_about_identity_mismatch_and_changed_fixtures() -> None:
    base = report(fixture("a", "pass", sha256="a" * 64, version=1), identity={"name": "bot", "version": "1"})
    cur = report(fixture("a", "pass", sha256="b" * 64, version=2), identity={"name": "bot", "version": "2"})
    markdown, _ = build_comment(cur, base, conflicts=["version: '1' -> '2'"])
    assert (
        "> **Identity mismatch:** the baseline comes from a different agent (version: '1' -> '2')" in markdown
    )
    assert "- fixture `a` changed since the baseline (v1 -> v2); statuses are not comparable" in markdown


def test_comment_shows_pass_rates_and_folds_large_suites() -> None:
    def repeated(fid: str, status: str, passes: int) -> dict:
        return {**fixture(fid, status), "attempts": 5, "passes": passes}

    base = report(repeated("a", "pass", 5), repeat=5)
    cur = report(repeated("a", "fail", 2), repeat=5)
    markdown, regressions = build_comment(cur, base)
    assert regressions == ["a"] and "5 attempts per fixture" in markdown
    assert "| Fixture | Baseline | Current | Change | Δ pass rate (95%) |" in markdown
    assert "| a | pass (5/5) | fail (2/5) | **regression** | -0.60 (-0.88–-0.03) |" in markdown
    assert "too few trials for an interval to mean much" in markdown
    big = report(*(fixture(f"f{i:02d}", "pass") for i in range(16)))
    folded, _ = build_comment(big)
    assert (
        "<details>\n<summary>Per-fixture statuses (16 fixtures)</summary>" in folded
        and "</details>" in folded
    )
    small, _ = build_comment(report(*(fixture(f"f{i:02d}", "pass") for i in range(15))))
    assert "<details>" not in small


def test_comment_clips_long_notes_and_survives_reports_without_runs() -> None:
    long = fixture("a", "fail", checks=[("outcome", False)])
    long["runs"][0]["findings"] = [{"kind": "timeout", "detail": "x" * 500, "severity": "hard"}]
    markdown, _ = build_comment(report(long))
    note = next(line for line in markdown.splitlines() if line.startswith("- `a`"))
    assert len(note) < 200 and note.endswith("…")
    bare = {"fixtures": [{"id": "a", "status": "fail"}, {"id": "b", "status": "pass"}]}
    markdown, _ = build_comment(bare)
    assert "**2 fixtures: 1 pass, 0 partial, 1 fail, 0 blocked, 0 error**" in markdown
    assert "| a | fail | — |" in markdown and "- `a` (fail): no detail recorded" in markdown


def write(path: Path, payload: dict) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_compare_markdown_and_json_flags(tmp_path: Path, capsys) -> None:
    base = write(tmp_path / "base.json", report(fixture("a", "pass"), fixture("b", "pass")))
    worse = write(tmp_path / "worse.json", report(fixture("a", "fail"), fixture("b", "pass")))
    assert main(["compare", str(base), str(worse), "--markdown"]) == 1
    out = capsys.readouterr().out
    assert out.startswith(MARKER) and "| a | pass | fail | **regression** |" in out and "RESULT" not in out
    comment = tmp_path / "sub" / "comment.md"
    assert (
        main(["compare", str(base), str(worse), "--markdown", "--out", str(comment), "--json", "--strict"])
        == 1
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload.pop("metrics")["total_cost_usd"]["delta"] is None
    assert payload == {
        "exit_code": 1,
        "identity_conflicts": [],
        "markdown": str(comment),
        "regressed": True,
        "regressions": ["a"],
        "summary": "2 fixtures: 1 pass, 0 partial, 1 fail, 0 blocked, 0 error",
    }
    assert comment.read_text(encoding="utf-8").startswith(MARKER)
    assert (
        main(["compare", str(base), str(worse), "--markdown", "--out", str(comment), "--link", "https://x"])
        == 1
    )
    out = capsys.readouterr().out
    assert "RESULT: regression" in out and "Full report and transcripts: https://x" in comment.read_text()
    assert main(["compare", str(base), str(base), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["regressions"] == []
    assert main(["compare", str(base), str(worse), "--markdown", "--json"]) == 2
    assert "pass --out FILE" in capsys.readouterr().err
    assert main(["compare", str(base), str(worse), "--out", str(comment)]) == 2
    assert "--out needs --markdown" in capsys.readouterr().err


def test_compare_markdown_reports_an_identity_mismatch_inside_the_comment(tmp_path: Path, capsys) -> None:
    base = write(
        tmp_path / "base.json", report(fixture("a", "pass"), identity={"name": "bot", "version": "1"})
    )
    other = write(
        tmp_path / "other.json", report(fixture("a", "pass"), identity={"name": "bot", "version": "2"})
    )
    assert main(["compare", str(base), str(other), "--markdown"]) == 2
    out = capsys.readouterr().out
    assert "> **Identity mismatch:**" in out and "version: '1' -> '2'" in out
    assert main(["compare", str(base), str(other), "--json"]) == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["exit_code"] == 2 and payload["identity_conflicts"] == ["version: '1' -> '2'"]
    assert main(["compare", str(base), str(other), "--markdown", "--allow-identity-change"]) == 0
    assert "Identity mismatch" not in capsys.readouterr().out


def test_run_summary_md_writes_the_comment(tmp_path: Path, capsys) -> None:
    comment = tmp_path / "comment.md"
    code = main(
        [
            "run",
            "--agent",
            "examples.toy_agent:ToyAgent",
            "--fixtures",
            str(ROOT / "fixtures"),
            "--judge",
            "none",
            "--report",
            str(tmp_path / "out"),
            "--json",
            "--summary-md",
            str(comment),
            "--link",
            "https://ci.example/run/7",
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["summary_line"] == "12 fixtures: 12 pass, 0 partial, 0 fail, 0 blocked, 0 error"
    assert payload["summary_md"] == str(comment)
    text = comment.read_text(encoding="utf-8")
    assert text.startswith(MARKER + "\n### agent-eval: all 12 fixtures pass\n")
    assert "| summary-happy-path | pass |" in text and "https://ci.example/run/7" in text
    assert main(["run", "--agent", "examples.toy_agent:ToyAgent", "--link", "https://x"]) == 2
    assert "--link needs --summary-md" in capsys.readouterr().err
