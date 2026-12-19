import json
import re
from contextlib import nullcontext
from html import escape
from html.parser import HTMLParser
from pathlib import Path

import pytest

from agent_eval import demo_agent
from agent_eval.cli import main
from agent_eval.judge import Verdict
from agent_eval.report import AttemptResult, FixtureResult, build_report, write_report

FIXTURES = str(Path(__file__).resolve().parents[1] / "agent_eval" / "demo_fixtures")


def test_run_and_regrade_from_saved_files(tmp_path):
    source, graded = tmp_path / "source", tmp_path / "graded"
    flags = ["--fixtures", FIXTURES, "--judge", "none", "--html"]
    assert (
        main(
            [
                "run",
                "--agent",
                "agent_eval.demo_agent:buggy",
                "--report",
                str(source),
                "--repeat",
                "2",
                "--pass-k",
                "2,1",
                "--redact-tool-output",
                *flags,
            ]
        )
        == 1
    )
    page = (source / "report.html").read_text()
    assert "demo-agent 0.1" in page and re.search(r"\d{4}-\d{2}-\d{2}", page)
    assert "1 pass, 0 partial, 1 fail" in page
    assert page.index("<th>pass^1") < page.index("<th>pass^2")
    assert "<td>1/1/1</td>" in page and "Attempt 2" in page
    assert "final_contains" in page.split("</table>")[0]
    assert "no data source covers this period" not in page
    assert "sha256" in page and "fetch_metrics" in page and "2024-Q5" in page
    assert main(["regrade", "--from", str(source), "--report", str(graded), *flags]) == 1
    assert "Regraded from report SHA-256" in (graded / "report.html").read_text()
    for directory in (source, graded):
        out = tmp_path / "copy" / "custom.html"
        assert main(["html", str(directory), "--out", str(out)]) == 0
        assert out.read_bytes() == (directory / "report.html").read_bytes()


class InertPage(HTMLParser):
    def handle_starttag(self, tag, attrs):
        assert tag not in {"script", "img", "iframe", "link", "svg"}
        for key, value in attrs:
            assert not key.startswith("on")
            if key == "href":
                assert value.startswith("#")


def test_untrusted_evidence_is_only_text(tmp_path):
    payload = """"><script>alert('x')</script><img src=x onerror="boom">&"""
    assert (
        main(
            [
                "run",
                "--agent",
                "agent_eval.demo_agent:healthy",
                "--report",
                str(tmp_path),
                "--fixtures",
                FIXTURES,
                "--judge",
                "none",
            ]
        )
        == 0
    )
    assert not (tmp_path / "report.html").exists()
    path = tmp_path / "report.json"
    report = json.loads(path.read_bytes())
    report.update(date="2026-01-02", agent=payload)
    fixture = report["fixtures"][0]
    fixture.update(id=payload, status=payload)
    run = fixture["runs"][0]
    run["findings"] = [{"kind": "unexpected_card", "detail": payload}]
    run["verdicts"].append(
        {
            "judge": "model",
            "passed": True,
            "skipped": False,
            "note": payload,
            "checks": [{"passed": True, "name": "judge_question", "detail": "evidence " + payload}],
        }
    )
    path.write_text(json.dumps(report))
    transcript = tmp_path / run["transcript"]
    data = json.loads(transcript.read_bytes())
    data["task"] = payload
    data["events"] = [
        {"type": "message", "text": "Before approval"},
        {"type": "card", "card_id": "c", "kind": payload, "prompt": "Allow?", "options": [payload]},
        {"type": "card_resolved", "card_id": "c"},
        {"type": "tool_call", "name": payload, "args": {"key": payload}},
        {"type": "tool_result", "name": payload, "status": payload, "output": payload},
        {"type": "card", "card_id": "q", "kind": "question", "prompt": "Anything else?"},
        {"type": "final", "text": payload},
    ]
    data["answers"] = [{"card_id": "c", "choice": "Approved " + payload}]
    transcript.write_text(json.dumps(data))
    assert main(["html", str(tmp_path)]) == 0
    page = (tmp_path / "report.html").read_text()
    InertPage().feed(page)
    assert "2026-01-02" in page and "evidence " + escape(payload) in page
    assert "Approved " + escape(payload) in page and payload not in page
    labels = [
        "unexpected_card",
        "User task",
        "Before approval",
        "Allow?",
        "Scripted answer",
        "Card resolved",
        "Tool call ·",
        "Tool result",
        "Final",
        "Judge verdicts",
        "evidence ",
    ]
    positions = [page.index(label) for label in labels]
    assert positions == sorted(positions)


@pytest.mark.parametrize(
    "reference", ["../private.json", "transcripts/../../private.json", "transcripts/link.json"]
)
def test_unsafe_transcript_paths(tmp_path, reference):
    (tmp_path / "transcripts").mkdir()
    (tmp_path / "transcripts/link.json").symlink_to(tmp_path / "private.json")
    fixture = FixtureResult("test", "Example", attempts=[AttemptResult(1, "error")])
    report = build_report([fixture], "demo", [])
    report["fixtures"][0]["runs"][0]["transcript"] = reference
    (tmp_path / "report.json").write_text(json.dumps(report))
    assert main(["html", str(tmp_path)]) == 2
    assert not (tmp_path / "report.html").exists()


def test_matrix_html(tmp_path, monkeypatch):
    def make_agent(url, headers):
        agent = demo_agent.healthy() if url.endswith("healthy") else demo_agent.buggy()
        agent.session = nullcontext()
        return agent

    monkeypatch.setattr("agent_eval.cli.make_http_agent", make_agent)
    assert (
        main(
            [
                "matrix",
                "--target",
                "healthy=http://healthy",
                "--target",
                "buggy=http://buggy",
                "--fixtures",
                FIXTURES,
                "--report",
                str(tmp_path),
                "--html",
            ]
        )
        == 1
    )
    page = (tmp_path / "report.html").read_bytes()
    for index, name in enumerate(("buggy", "healthy")):
        assert f'<a href="#target-{index}">{name}</a>'.encode() in page
        assert f'<section id="target-{index}">'.encode() in page
    assert page.count(b"User task") == 4
    assert main(["html", str(tmp_path)]) == 0
    assert (tmp_path / "report.html").read_bytes() == page


def test_error_without_transcript_and_blocked_verdict(tmp_path):
    error = AttemptResult(1, "error", error="Could not start")
    blocked = AttemptResult(1, "blocked", verdicts=[Verdict("rubric", True, blocked_by=["publish"])])
    results = [
        FixtureResult("test", "Example", attempts=[error]),
        FixtureResult("other", "Other", attempts=[blocked]),
    ]
    write_report(tmp_path, build_report(results, "demo", ["rubric"]), results)
    assert main(["html", str(tmp_path)]) == 0
    page = (tmp_path / "report.html").read_text()
    assert "Could not start" in page and "No saved transcript" in page
    assert "Missing capabilities: publish" in page
    (tmp_path / "report.json").write_text("[]")
    assert main(["html", str(tmp_path)]) == 2
