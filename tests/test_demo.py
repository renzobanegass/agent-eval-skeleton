"""The wheel demo exercises the CLI without an agent server or a model judge."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import requests

from agent_eval.cli import main


@pytest.mark.parametrize("custom_report", [False, True])
def test_demo_offline(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys, custom_report: bool) -> None:
    def reject_http(*args, **kwargs):
        pytest.fail("the demo tried to make an HTTP request")

    monkeypatch.setattr(requests.Session, "request", reject_http)
    monkeypatch.setenv("OPENAI_API_KEY", "unused-test-key")
    monkeypatch.setenv("AGENT_EVAL_JUDGE", "openai")
    monkeypatch.chdir(tmp_path)
    out = Path("reports/demo with spaces") if custom_report else Path("agent-eval-demo")
    assert main(["demo", "--report", str(out)] if custom_report else ["demo"]) == 0
    stdout = capsys.readouterr().out
    assert sum(line.startswith("ok    ") for line in stdout.splitlines()) == 16
    assert "RESULT: regression" in stdout
    assert "agent-eval init --framework custom" in stdout

    for variant, passes in [("healthy", 2), ("buggy", 1)]:
        report = json.loads((out / variant / "report.json").read_text())
        assert report["summary"]["pass"] == passes
        assert report["summary"]["fail"] == 2 - passes
        assert (out / variant / "report.md").is_file()
        assert {p.name for p in (out / variant / "transcripts").iterdir()} == {
            "summary-happy-path.json",
            "refuse-unavailable-data.json",
        }
    assert "refuse-unavailable-data" in (out / "comparison.md").read_text()


def test_demo_bad_report_path(tmp_path: Path, capsys) -> None:
    report = tmp_path / "file"
    report.touch()
    assert main(["demo", "--report", str(report)]) == 2
    assert "harness error:" in capsys.readouterr().err


def test_demo_missing_regression(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys) -> None:
    from agent_eval import demo_agent

    monkeypatch.setattr(demo_agent, "buggy", demo_agent.healthy)
    assert main(["demo", "--report", str(tmp_path)]) == 1
    assert "expected only the unavailable-data fixture to fail" in capsys.readouterr().err
