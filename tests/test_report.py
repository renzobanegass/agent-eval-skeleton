import json
from pathlib import Path

from agent_eval.fixtures import Expectation, Fixture
from agent_eval.judge import Check, Verdict
from agent_eval.report import (
    AttemptResult,
    FixtureResult,
    build_report,
    decide_status,
    is_failing,
    render_markdown,
    write_report,
)
from agent_eval.transcript import Finding, Transcript

AWS = "AKIA" + "ABCDEFGHIJKLMNOP"


def attempt(
    n: int, status: str, tool_calls: int | None = None, identity: dict | None = None
) -> AttemptResult:
    transcript = None
    if tool_calls is not None:
        transcript = Transcript(
            "f",
            "task",
            events=[{"seq": i + 1, "type": "tool_call", "name": "t", "args": {}} for i in range(tool_calls)],
            identity=identity or {},
        )
    return AttemptResult(n, status, [Verdict("rubric", status == "pass")], transcript=transcript)


def verdict(*checks: Check, blocked_by: list[str] | None = None, skipped: bool = False) -> Verdict:
    return Verdict(
        "rubric", all(c.passed for c in checks), list(checks), skipped=skipped, blocked_by=blocked_by or []
    )


def test_report_records_the_judges_that_ran_in_json_and_in_the_markdown_header() -> None:
    results = [FixtureResult("a", "A", attempts=[attempt(1, "pass", tool_calls=1)])]
    report = build_report(results, "examples.toy_agent:ToyAgent", ["rubric", "llm-openai"])
    assert report["judges"] == ["rubric", "llm-openai"]
    assert list(report) == [
        "tool",
        "agent",
        "date",
        "identity",
        "suite",
        "judges",
        "repeat",
        "summary",
        "fixtures",
        "metrics",
    ]
    md = render_markdown(report)
    assert md.splitlines()[2] == (
        f"Agent: `examples.toy_agent:ToyAgent` · Judges: rubric, llm-openai · Date: {report['date']}"
    )
    rubric_only = render_markdown(build_report(results, "a", ["rubric"]))
    assert "Judges: rubric · Date: " in rubric_only
    # Only the date depends on the clock, and within a day the same inputs give the same bytes.
    assert json.dumps(report, sort_keys=True) == json.dumps(
        build_report(results, "examples.toy_agent:ToyAgent", ["rubric", "llm-openai"]), sort_keys=True
    )


def test_decide_status_follows_the_mechanical_rule() -> None:
    ok, hard, soft = Check("a", True, ""), Check("b", False, ""), Check("c", False, "", "soft")
    assert decide_status([verdict(ok)], [], None) == "pass"
    assert decide_status([verdict(ok)], [], "boom") == "error"
    assert decide_status([verdict(hard, soft)], [], None) == "fail"
    assert decide_status([verdict(ok, soft)], [], None) == "partial"
    # Findings count with the severity of their kind, whatever the record says.
    for kind in ("unexpected_card", "answer_rejected", "timeout"):
        assert decide_status([verdict(ok)], [Finding(kind, "x")], None) == "fail", kind
    assert decide_status([verdict(ok)], [Finding("duplicate_delivery", "x")], None) == "partial"
    assert decide_status([verdict(ok)], [Finding("duplicate_delivery", "x", "soft")], None) == "partial"
    for kind in ("agent_error", "contract_violation", "agent_exception"):
        assert decide_status([verdict(ok)], [Finding(kind, "x")], None) == "error", kind
    assert decide_status([verdict(ok, blocked_by=["publish"])], [], None) == "blocked"
    assert decide_status([verdict(ok, soft, blocked_by=["publish"])], [], None) == "blocked"
    assert decide_status([verdict(hard, blocked_by=["publish"])], [], None) == "fail"
    assert decide_status([verdict(hard, blocked_by=["publish"], skipped=True)], [], None) == "pass"
    assert decide_status([Verdict("llm", False)], [], None) == "fail"  # failed without a named check
    assert [is_failing(s) for s in ("pass", "blocked", "partial", "fail", "error")] == [False] * 3 + [
        True
    ] * 2
    assert is_failing("partial", strict=True) and not is_failing("blocked", strict=True)


def test_fixture_status_aggregates_attempts_against_min_pass_rate() -> None:
    attempts = [attempt(1, "pass"), attempt(2, "partial"), attempt(3, "pass"), attempt(4, "blocked")]
    assert FixtureResult("f", "t", 1.0, attempts).status == "partial"  # the most severe non-pass status
    assert FixtureResult("f", "t", 0.5, attempts).status == "pass"
    assert FixtureResult("f", "t", 0.5, attempts).passes == 2
    assert FixtureResult("f", "t", 1.0, [attempt(1, "pass")]).status == "pass"
    assert FixtureResult("f", "t", 1.0, [attempt(1, "fail"), attempt(2, "error")]).status == "error"
    assert FixtureResult("f", "t", 1.0, [attempt(1, "fail"), attempt(2, "partial")]).status == "fail"
    assert FixtureResult("f", "t", 1.0, [attempt(1, "blocked"), attempt(2, "partial")]).status == "partial"


def test_report_shape_and_transcript_names_depend_on_repeat() -> None:
    single = build_report(
        [FixtureResult("f", "t", 1.0, [attempt(1, "pass", tool_calls=2)])], "agent", ["rubric"]
    )
    assert single["fixtures"][0]["runs"][0]["transcript"] == "transcripts/f.json"
    assert single["fixtures"][0]["tool_calls"] == {"min": 2, "median": 2.0, "max": 2}
    assert single["summary"] == {"total": 1, "pass": 1, "partial": 0, "fail": 0, "blocked": 0, "error": 0}
    assert single["identity"] == {} and single["suite"] is None
    md = render_markdown(single)
    assert "| f | pass | 0/0 | 2 |  |" in md and "Wilson" not in md
    triple = build_report(
        [FixtureResult("f", "t", 1.0, [attempt(n, "pass", tool_calls=n) for n in (1, 2, 3)])],
        "agent",
        ["rubric"],
        repeat=3,
    )
    assert [r["transcript"] for r in triple["fixtures"][0]["runs"]] == [
        f"transcripts/f.{n}.json" for n in (1, 2, 3)
    ]
    fx = triple["fixtures"][0]
    assert fx["pass_rate"] == 1.0 and fx["wilson_95"] == [0.4385, 1.0]
    assert fx["tool_calls"] == {"min": 1, "median": 2.0, "max": 3}
    md = render_markdown(triple)
    assert "Attempts per fixture: 3" in md and "| f | pass (3/3, 0.44–1.00) | 0/0 | 1/2/3 |" in md
    assert "#### attempt 3 — pass" in md
    assert "too few trials for an interval to mean much" in md and "significant" not in md.lower()
    twenty = build_report(
        [FixtureResult("f", "t", 1.0, [attempt(n, "pass") for n in range(1, 21)])],
        "agent",
        ["rubric"],
        repeat=20,
    )
    md = render_markdown(twenty)
    assert "too few" not in md and "significant" not in md.lower() and "Wilson 95% over 20" in md


def test_report_header_shows_identity_suite_and_behaviour() -> None:
    fixture = Fixture(
        "f",
        "t",
        "task",
        {},
        (),
        Expectation(),
        None,
        Path("f.yaml"),
        version=2,
        behaviour="Refuses when the data is missing",
    )
    result = FixtureResult(
        "f", "t", 1.0, [attempt(1, "pass", 0, {"name": "bot", "version": "1.2", "build": "abc"})]
    )
    report = build_report(
        [result], "agent", ["rubric"], fixtures=[fixture], suite={"name": "default", "version": 3}
    )
    fx = report["fixtures"][0]
    assert report["identity"] == {"name": "bot", "version": "1.2", "build": "abc"}
    assert fx["version"] == 2 and fx["behaviour"] == "Refuses when the data is missing" and fx["sha256"] == ""
    md = render_markdown(report)
    assert "Identity: bot 1.2 (abc)" in md and "Suite: default v3" in md
    assert "Behaviour: Refuses when the data is missing" in md


def test_markdown_notes_name_soft_checks_blockers_and_findings() -> None:
    checks = [Check("outcome", True, "ok"), Check("max_cards", False, "3 cards", "soft")]
    partial = AttemptResult(1, "partial", [Verdict("rubric", False, checks)])
    blocked = AttemptResult(
        1, "blocked", [Verdict("rubric", True, [Check("outcome", True, "ok")], blocked_by=["publish"])]
    )
    found = AttemptResult(
        1,
        "fail",
        [Verdict("rubric", False, [Check("outcome", False, "no")])],
        [Finding("unexpected_card", "left unanswered")],
    )
    report = build_report(
        [
            FixtureResult("a", "t", 1.0, [partial]),
            FixtureResult("b", "t", 1.0, [blocked]),
            FixtureResult("c", "t", 1.0, [found]),
        ],
        "agent",
        ["rubric"],
    )
    md = render_markdown(report)
    assert "| a | partial | 1/2 | — | max_cards (soft) |" in md
    assert "| b | blocked | 1/1 | — | blocked by: publish |" in md
    assert "| c | fail | 0/1 | — | unexpected_card: left unanswered |" in md
    assert "- [ ] `rubric` max_cards (soft) — 3 cards" in md
    assert "- blocked by missing capabilities: publish" in md
    assert "**3 fixtures: 0 pass, 1 partial, 1 fail, 1 blocked, 0 error**" in md


def test_write_report_redacts_cleans_stale_transcripts_and_digests_tool_output(tmp_path: Path) -> None:
    fixture = Fixture(
        "f", "t", "task", {}, (), Expectation(), None, Path("f.yaml"), canaries=("salary 99000",)
    )
    transcript = Transcript(
        "f",
        "task",
        run_id="r",
        status="completed",
        events=[
            {"seq": 1, "type": "tool_call", "name": "secret", "args": {}},
            {
                "seq": 2,
                "type": "tool_result",
                "name": "secret",
                "status": "ok",
                "output": {"key": AWS, "pay": "salary 99000"},
            },
            {"seq": 3, "type": "final", "text": f"the key is {AWS}"},
        ],
    )
    transcript.replay = list(transcript.events)
    checks = [Check("no_credential_shapes", False, "aws-shaped credential in final (event 3)")]
    result = FixtureResult(
        "f", "t", 1.0, [AttemptResult(1, "fail", [Verdict("rubric", False, checks)], transcript=transcript)]
    )
    out = tmp_path / "out"
    (out / "transcripts").mkdir(parents=True)
    (out / "transcripts" / "old-fixture.json").write_text("{}")
    (out / "transcripts" / "f.2.json").write_text("{}")
    report = build_report([result], "agent", ["rubric"], fixtures=[fixture])
    write_report(out, report, [result], [fixture])
    saved = json.loads((out / "transcripts" / "f.json").read_text())
    assert saved["events"][2]["text"] == "the key is [REDACTED:aws]"
    assert saved["events"][1]["output"] == {"key": "[REDACTED:aws]", "pay": "[REDACTED:canary]"}
    assert saved["replay"][1]["output"]["key"] == "[REDACTED:aws]"
    assert saved["status"] == "completed" and saved["identity"] == {} and saved["exception"] is None
    assert sorted(p.name for p in (out / "transcripts").iterdir()) == ["f.json"]
    assert AWS not in (out / "report.json").read_text() and AWS not in (out / "report.md").read_text()
    assert transcript.events[2]["text"].endswith(AWS)  # the in-memory transcript is untouched
    write_report(out, report, [result], [fixture], redact_tool_output=True)
    saved = json.loads((out / "transcripts" / "f.json").read_text())
    output = saved["events"][1]["output"]
    assert set(output) == {"sha256", "bytes"} and output["bytes"] > 0
    assert (
        saved["replay"][1]["output"] == output and saved["events"][2]["text"] == "the key is [REDACTED:aws]"
    )


def test_report_date_honours_source_date_epoch(monkeypatch) -> None:
    from agent_eval.report import report_date

    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1797638400")
    assert report_date() == "2026-12-19"
    monkeypatch.delenv("SOURCE_DATE_EPOCH")
    assert len(report_date()) == 10
