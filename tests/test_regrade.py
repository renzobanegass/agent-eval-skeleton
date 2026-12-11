from __future__ import annotations

import hashlib
import json
import shlex
import sys
from pathlib import Path

import pytest
import yaml

from agent_eval.cli import main
from examples.toy_agent.agent import ToyAgent

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def recorded(tmp_path):
    fixtures, source = tmp_path / "fixtures", tmp_path / "source"
    fixtures.mkdir()
    path = fixtures / "summary.yaml"
    path.write_bytes((ROOT / "fixtures" / "summary_happy_path.yaml").read_bytes())
    assert (
        main(
            [
                "run",
                "--agent",
                "examples.toy_agent:ToyAgent",
                "--fixtures",
                str(fixtures),
                "--report",
                str(source),
                "--judge",
                "none",
                "--repeat",
                "2",
                "--pass-k",
                "1,2",
            ]
        )
        == 0
    )
    return path, source


def regrade_args(path, source, output):
    return ["regrade", "--from", str(source), "--fixtures", str(path.parent), "--report", str(output)]


def test_regrade_changes_rubric_offline_and_compares(recorded, monkeypatch, tmp_path, capsys):
    path, source = recorded
    fixture = yaml.safe_load(path.read_text())
    fixture["expect"]["final_contains"] = ["a new requirement"]
    fixture["version"] += 1
    path.write_text(yaml.safe_dump(fixture))

    def no_agent_calls(*args, **kwargs):
        pytest.fail("regrade called the toy agent")

    monkeypatch.setattr(ToyAgent, "start", no_agent_calls)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "unused")
    output = tmp_path / "regraded"
    assert main(regrade_args(path, source, output)) == 1
    source_bytes = (source / "report.json").read_bytes()
    report = json.loads((output / "report.json").read_bytes())
    assert report["regraded_from"] == hashlib.sha256(source_bytes).hexdigest()
    assert report["repeat"] == 2
    assert report["judges"] == ["rubric"]
    assert report["fixtures"][0]["status"] == "fail"
    assert report["fixtures"][0]["pass_k"] == {"1": 0, "2": 0}
    assert report["identity"] == json.loads(source_bytes)["identity"]
    assert main(["compare", str(source / "report.json"), str(output / "report.json")]) == 1
    text = capsys.readouterr().out
    assert "regraded with matching execution inputs" in text
    assert "statuses are not comparable" not in text

    again = tmp_path / "again"
    assert main(regrade_args(path, source, again)) == 1
    for file in output.rglob("*"):
        if file.is_file():
            assert file.read_bytes() == (again / file.relative_to(output)).read_bytes()
    for name in ("summary-happy-path.1.json", "summary-happy-path.2.json"):
        assert (source / "transcripts" / name).read_bytes() == (output / "transcripts" / name).read_bytes()


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"task": "A different task"}, "fixture task, context, cards"),
        ({"context": {"period": "2024-Q5"}}, "fixture task, context, cards"),
        ({"cards": [{"kind": "approval", "respond": "approve"}]}, "fixture task, context, cards"),
        ({"faults": ["retry_card_answer"]}, "fixture task, context, cards"),
        ({"id": "new-case"}, "missing transcripts"),
        ({}, "missing transcript:"),
    ],
)
def test_regrade_refuses_incompatible_or_missing_evidence(recorded, tmp_path, capsys, override, message):
    path, source = recorded
    fixture = yaml.safe_load(path.read_text())
    fixture.update(override)
    path.write_text(yaml.safe_dump(fixture))
    if not override:
        (source / "transcripts" / "summary-happy-path.2.json").unlink()
    output = tmp_path / "regraded"
    assert main(regrade_args(path, source, output)) == 2
    assert message in capsys.readouterr().err
    assert not output.exists()


def test_regrade_accepts_unchanged_legacy_hash_only(recorded, tmp_path, capsys):
    path, source = recorded
    report_path = source / "report.json"
    report = json.loads(report_path.read_bytes())
    del report["fixtures"][0]["execution_sha256"]
    report_path.write_text(json.dumps(report))
    args = regrade_args(path, source, tmp_path / "regraded")
    assert main(args) == 0
    fixture = yaml.safe_load(path.read_text())
    fixture["expect"]["final_contains"] = ["a new requirement"]
    path.write_text(yaml.safe_dump(fixture))
    assert main(args) == 2
    assert "source has no execution hash" in capsys.readouterr().err


def test_regrade_uses_current_judge_question(recorded, tmp_path):
    path, source = recorded
    fixture = yaml.safe_load(path.read_text())
    fixture["judge"] = {"question": "Does the summary contain the quoted revenue?"}
    path.write_text(yaml.safe_dump(fixture))
    answer = json.dumps({"pass": False, "evidence": "1,250,000", "reason": "A scripted judge verdict"})
    command = shlex.join([sys.executable, "-c", f"print({answer!r})"])
    output = tmp_path / "judged"
    assert main([*regrade_args(path, source, output), "--judge-cmd", command]) == 1
    report = json.loads((output / "report.json").read_bytes())
    verdicts = report["fixtures"][0]["runs"][0]["verdicts"]
    assert report["judges"] == ["rubric", "llm-command"]
    assert verdicts[0]["passed"] is True
    assert verdicts[1]["passed"] is False
    assert "A scripted judge verdict" in verdicts[1]["checks"][0]["detail"]


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"fixture_id": "different-fixture"}, "fixture id does not match"),
        ({"task": None}, "missing task"),
        ({"events": [None]}, "events must contain a list of objects"),
        ({"answers": {}}, "answers must contain a list of objects"),
        ({"replay": None, "state": []}, "state must be an object"),
        ({"findings": [{"kind": "error"}]}, "invalid transcript"),
    ],
)
def test_regrade_rejects_invalid_transcript(recorded, tmp_path, capsys, changes, message):
    path, source = recorded
    transcript_path = source / "transcripts" / "summary-happy-path.1.json"
    transcript = json.loads(transcript_path.read_bytes())
    transcript.update(changes)
    transcript_path.write_text(json.dumps(transcript))
    output = tmp_path / "regraded"
    assert main(regrade_args(path, source, output)) == 2
    assert message in capsys.readouterr().err
    assert not output.exists()


@pytest.mark.parametrize("problem", ["repeat", "attempt", "pass-k", "extra-fixture"])
def test_regrade_rejects_inconsistent_report(recorded, tmp_path, capsys, problem):
    path, source = recorded
    report_path = source / "report.json"
    report = json.loads(report_path.read_bytes())
    if problem == "repeat":
        report["repeat"] = False
    elif problem == "attempt":
        report["fixtures"][0]["runs"][0]["attempt"] = 2
    elif problem == "pass-k":
        report["reliability"]["mean_pass_k"]["3"] = 0
    else:
        report["fixtures"].append({"id": "extra-case"})
    report_path.write_text(json.dumps(report))
    output = tmp_path / "regraded"
    assert main(regrade_args(path, source, output)) == 2
    assert "regrade error" in capsys.readouterr().err
    assert not output.exists()


def test_regrade_refuses_to_overwrite_source(recorded, capsys):
    path, source = recorded
    original = (source / "report.json").read_bytes()
    assert main(regrade_args(path, source, source)) == 2
    assert "different from --from" in capsys.readouterr().err
    assert (source / "report.json").read_bytes() == original
