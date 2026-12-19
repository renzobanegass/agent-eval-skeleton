"""Repeated-trial metrics and comparison behavior through the CLI."""

import json
from fractions import Fraction
from pathlib import Path

import pytest

from agent_eval.cli import main
from agent_eval.report import AttemptResult, FixtureResult, build_report
from agent_eval.stats import pass_at_k


@pytest.mark.parametrize(
    ("c", "n", "k", "expected"),
    [(4, 5, 1, Fraction(4, 5)), (4, 5, 3, Fraction(2, 5)), (4, 5, 5, 0), (0, 5, 3, 0), (5, 5, 5, 1)],
)
def test_pass_at_k(c, n, k, expected):
    assert pass_at_k(c, n, k) == expected


@pytest.mark.parametrize(("c", "n", "k"), [(1, 1, 0), (1, 1, 2), (2, 1, 1), (-1, 1, 1)])
def test_pass_at_k_rejects_invalid_counts(c, n, k):
    with pytest.raises(ValueError, match="invalid counts"):
        pass_at_k(c, n, k)


@pytest.mark.parametrize("values", ["0", "4", "1,", "one"])
def test_run_rejects_invalid_pass_k(values, capsys):
    assert main(["run", "--agent", "examples.toy_agent:ToyAgent", "--repeat", "3", "--pass-k", values]) == 2
    assert "--pass-k" in capsys.readouterr().err


@pytest.mark.usefixtures("fixed_measurement_clock")
def test_pass_k_reports_are_byte_stable(tmp_path):
    args = ["run", "--agent", "examples.toy_agent:ToyAgent", "--judge", "none", "--fixtures", "fixtures"]
    args += ["--repeat", "5", "--pass-k", "5,1,3,1", "--jobs", "2"]
    for name in ("a", "b"):
        assert main([*args, "--report", str(tmp_path / name)]) == 0
    for name in ("report.json", "report.md"):
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes()
    report = json.loads((tmp_path / "a" / "report.json").read_text())
    assert report["reliability"] == {
        "mean_pass_k": {"1": 1.0, "3": 1.0, "5": 1.0},
        "fixture_count": len(report["fixtures"]),
        "mixed_fixtures": 0,
        "mixed_fixture_rate": 0.0,
    }
    assert report["trial_config"] == {
        "simulated_user": {"policy": "scripted", "version": 1},
        "timeout": 30.0,
        "jobs": 2,
        "isolation_mode": "shared_agent",
        "judges": [{"name": "rubric"}],
    }
    assert report["fixtures"][0]["pass_k"] == {"1": 1.0, "3": 1.0, "5": 1.0}
    assert report["fixtures"][0]["attempt_status_counts"]["pass"] == 5
    assert "pass^3 = 1.0000" in (tmp_path / "a" / "report.md").read_text()


def test_suite_mean_and_mixed_results():
    mixed = FixtureResult("mixed", "Mixed", attempts=[AttemptResult(1, "pass"), AttemptResult(2, "blocked")])
    clean = FixtureResult("clean", "Clean", attempts=[AttemptResult(i, "pass") for i in (1, 2)])
    report = build_report([mixed, clean], "toy", ["rubric"], 2, pass_k=(1, 2))
    assert report["reliability"] == {
        "mean_pass_k": {"1": 0.75, "2": 0.5},
        "fixture_count": 2,
        "mixed_fixtures": 1,
        "mixed_fixture_rate": 0.5,
    }
    assert report["fixtures"][1]["attempt_status_counts"]["blocked"] == 1


def _write_report(path: Path, passes: int, change: str = "") -> str:
    """Write a report with counts and no cached pass^k metrics."""
    config = {"jobs": 1}
    fixture = {"id": "case", "status": "pass", "sha256": "same", "passes": passes, "attempts": 5}
    report = {"fixtures": [fixture], "trial_config": config, "repeat": 5}
    if change == "status":
        fixture["status"] = "fail"
    elif change == "hash":
        fixture["sha256"] = "different"
    elif change == "config":
        config["jobs"] = 2
    elif change == "no-config":
        del report["trial_config"]
    elif change == "no-counts":
        del fixture["attempts"]
    path.write_text(json.dumps(report))
    return str(path)


@pytest.mark.parametrize(
    ("change", "threshold", "minimum", "code", "reason"),
    [
        ("", ".5999", "5", 1, "drop exceeds threshold"),
        ("", ".60", "5", 0, "drop within threshold"),
        ("status", ".60", "5", 1, "drop within threshold"),
        ("", ".60", "6", 2, "fewer than 6 trials"),
        ("hash", ".60", "5", 2, "fixture hash missing or different"),
        ("config", ".60", "5", 2, "trial_config missing or different"),
        ("no-config", ".60", "5", 2, "trial_config missing or different"),
        ("no-counts", ".60", "5", 2, "missing, invalid"),
    ],
)
def test_gate_decisions(tmp_path, capsys, change, threshold, minimum, code, reason):
    baseline = _write_report(tmp_path / "base.json", 5)
    current = _write_report(tmp_path / "cur.json", 4, change)
    comment = tmp_path / "comment.md"
    flags = ["--gate-pass-k", "3", "--max-pass-k-drop", threshold, "--min-trials", minimum]
    assert main(["compare", baseline, current, *flags, "--json", "--markdown", "--out", str(comment)]) == code
    verdict = json.loads(capsys.readouterr().out)
    assert verdict["exit_code"] == code
    row = verdict["pass_k_gate"]["fixtures"][0]
    assert reason in row["reason"]
    assert row["baseline"] == {"passes": 5, "attempts": 5, "pass_k": 1.0}
    if change != "no-counts":
        assert row["current"] == {"passes": 4, "attempts": 5, "pass_k": 0.4}
    assert row["delta"] == (-0.6 if change != "no-counts" else None)
    assert verdict["regressions"] == (["case"] if code == 1 else [])
    markdown = comment.read_text()
    assert reason in markdown and "5/5 (1.0000)" in markdown


def test_compare_old_reports_without_trial_config_when_gate_disabled(tmp_path, capsys):
    paths = [_write_report(tmp_path / f"{c}.json", c, "no-config") for c in (5, 4)]
    assert main(["compare", *paths, "--json"]) == 0
    assert "pass_k_gate" not in json.loads(capsys.readouterr().out)


@pytest.mark.parametrize(
    "flags",
    [
        ["--gate-pass-k", "0"],
        ["--gate-pass-k", "1", "--min-trials", "0"],
        ["--max-pass-k-drop", "0.1"],
        ["--gate-pass-k", "1", "--max-pass-k-drop", "bad"],
        ["--gate-pass-k", "1", "--max-pass-k-drop", "NaN"],
        ["--gate-pass-k", "1", "--max-pass-k-drop", "1.1"],
    ],
)
def test_compare_rejects_invalid_gate_options(flags, capsys):
    assert main(["compare", "base.json", "cur.json", *flags]) == 2
    assert "--" in capsys.readouterr().err


def test_comparison_with_too_few_trials_for_k(tmp_path, capsys):
    paths = [_write_report(tmp_path / f"{c}.json", c) for c in (5, 4)]
    assert main(["compare", *paths, "--gate-pass-k", "6", "--json"]) == 2
    row = json.loads(capsys.readouterr().out)["pass_k_gate"]["fixtures"][0]
    assert row["baseline"] == {"passes": 5, "attempts": 5, "pass_k": None}
    assert row["delta"] is None
    assert "fewer than 6 trials" in row["reason"]


def test_judge_trial_config_captures_effective_settings():
    from agent_eval.judge import CommandJudge, OpenAICompatibleJudge, judge_configuration

    command = ["judge", "--api-key", "secret"]
    first = judge_configuration(CommandJudge(command))
    second = judge_configuration(CommandJudge(["judge"]))
    assert first["command_sha256"] != second["command_sha256"]
    assert "secret" not in str(first)
    model = judge_configuration(OpenAICompatibleJudge("https://judge.example", "my-model", "secret"))
    assert model["model"] == "my-model"
    assert model["timeout"] > 0
    assert "endpoint_sha256" in model and "secret" not in str(model)
