from __future__ import annotations

import hashlib
import json
import shlex
import sys
from pathlib import Path

import pytest
import yaml

from agent_eval.cli import main
from agent_eval.fixtures import FixtureError, load_fixture
from agent_eval.redact import find_credentials
from agent_eval.trace_import import import_traces

EXAMPLE = Path(__file__).parents[1] / "examples" / "traces"


def attrs(**values):
    return [
        {"key": "gen_ai." + k, "value": v if isinstance(v, dict) else {"stringValue": v}}
        for k, v in values.items()
    ]


def span(start, id_, op, **values):
    return {
        "traceId": "x",
        "spanId": id_,
        "startTimeUnixNano": str(start),
        "attributes": attrs(**{"operation.name": op, **values}),
    }


def batch(*spans):
    return {"resourceSpans": [{"scopeSpans": [{"spans": spans}]}]}


def ingest(tmp_path, *rows, fmt="otel"):
    path = tmp_path / "input"
    path.write_text("\n".join(map(json.dumps, rows)) + "\n")
    return import_traces(path, fmt, tmp_path / "source")["traces"]


def transcript(tmp_path, record):
    return json.loads((tmp_path / "source" / "transcripts" / (record["key"] + ".json")).read_bytes())


def policy(tmp_path, **kwargs):
    directory = tmp_path / "policies"
    directory.mkdir(exist_ok=True)
    data = {"id": "test", "title": "Test", "task": "Example", **kwargs}
    path = directory / (data["id"] + ".yaml")
    path.write_text(yaml.safe_dump(data))
    return path


def grade(tmp_path, *extra, fixtures=None, out="report"):
    return main(
        [
            "traces",
            "grade",
            "--from",
            str(tmp_path / "source"),
            "--fixtures",
            str(fixtures or tmp_path / "policies"),
            "--report",
            str(tmp_path / out),
            *extra,
        ]
    )


def test_collector_batches_order_mapping_and_legacy_events(tmp_path):
    chat = span(2, "a", "chat")
    chat["events"] = [
        {
            "name": "gen_ai.prompt",
            "attributes": attrs(
                **{
                    "prompt.0.role": "system",
                    "prompt.0.content": "instructions",
                    "prompt.1.role": "user",
                    "prompt.1.content": "First",
                }
            ),
        },
        {"name": "gen_ai.completion", "attributes": attrs(completion="Checking")},
    ]
    lookup = span(
        2,
        "b",
        "execute_tool",
        **{
            "tool.name": "lookup",
            "tool.call.id": "123",
            "tool.call.arguments": '{"id":42}',
            "tool.call.result": {"kvlistValue": {"values": [{"key": "count", "value": {"intValue": "3"}}]}},
        },
    )
    final = span(10, "a", "chat")
    final["events"] = [{"name": "gen_ai.output.messages", "body": {"stringValue": "Three"}}]
    [record] = ingest(tmp_path, batch(final, lookup), batch(chat))
    assert not record["warnings"]
    t = transcript(tmp_path, record)
    assert t["task"] == "First"
    assert t["events"] == [
        {"type": "message", "seq": 1, "text": "Checking"},
        {"type": "tool_call", "seq": 2, "name": "lookup", "call_id": "123", "args": {"id": 42}},
        {"type": "tool_result", "seq": 3, "name": "lookup", "call_id": "123", "output": {"count": 3}},
        {"type": "final", "seq": 4, "text": "Three"},
    ]


def test_partial_unknown_and_nested_values(tmp_path):
    unknown = span("bad", "", "other", misc={"intValue": "broken"})
    tool = span(1, "s", "execute_tool", unused={"arrayValue": {"values": [None, {}]}})
    missing, partial = ingest(tmp_path, batch(None, {}, unknown, tool))
    assert "missing trace id" in missing["warnings"]
    assert "ignored unknown operation" in partial["warnings"]
    assert "missing terminal event" in partial["warnings"]
    assert "missing tool result" in partial["warnings"]
    assert transcript(tmp_path, partial)["events"] == [{"type": "tool_call", "seq": 1}]
    policy(tmp_path)
    assert grade(tmp_path) == 0
    assert "import warning" in (tmp_path / "report/report.md").read_text()


def test_invoke_agent_output_wins_and_first_user_matches(tmp_path):
    chat = span(
        2,
        "b",
        "chat",
        **{"input.messages": '[{"role":"user","content":"second"}]', "output.messages": "scratch"},
    )
    root = span(
        1,
        "a",
        "invoke_agent",
        **{
            "input.messages": '[{"role":"system","content":"skip"},{"role":"user","content":"first"}]',
            "output.messages": "finished",
        },
    )
    [record] = ingest(tmp_path, batch(chat, root))
    t = transcript(tmp_path, record)
    assert t["task"] == "first"
    assert [e["text"] for e in t["events"]] == ["scratch", "finished"]


def test_cli_example_redacted_deterministic_and_comparable(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "unused")
    sample = EXAMPLE / "sample.json"
    for out in ("report", "again"):
        assert (
            main(
                [
                    "traces",
                    "import",
                    "--format",
                    "otel",
                    "--in",
                    str(sample),
                    "--out",
                    str(tmp_path / "source"),
                ]
            )
            == 0
        )
        assert grade(tmp_path, fixtures=EXAMPLE / "fixtures", out=out) == 1
    first = tmp_path / "report/report.json"
    second = tmp_path / "again/report.json"
    assert first.read_bytes() == second.read_bytes()
    assert main(["compare", str(first), str(second)]) == 0
    report = json.loads(first.read_bytes())
    assert report["source"] == "traces"
    assert report["input_sha256"] == hashlib.sha256(sample.read_bytes()).hexdigest()
    assert report["judges"] == ["rubric"]
    assert report["summary"]["pass"] == 1 and report["summary"]["fail"] == 2
    runs = {int(f["runs"][0]["trace_id"]): f["runs"][0] for f in report["fixtures"]}
    assert runs[1]["status"] == "pass"
    assert runs[1]["policy_id"] == runs[2]["policy_id"] == "billing"
    assert runs[3]["policy_id"] == "email"
    for run in runs.values():
        assert (tmp_path / "report" / run["transcript"]).exists()
        assert {"replay_stable", "retry_idempotent", "bindings_used"} <= set(run["not_applicable"])
        assert not set(run["not_applicable"]) & {c["name"] for c in run["verdicts"][0]["checks"]}
    assert [c["name"] for c in runs[2]["verdicts"][0]["checks"] if not c["passed"]] == [
        "no_credential_shapes"
    ]
    assert "false_done" in [c["name"] for c in runs[3]["verdicts"][0]["checks"] if not c["passed"]]
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert not find_credentials(path.read_text())


def test_jsonl_canaries_matching_and_rubric(tmp_path):
    token = "sk-" + "x" * 25
    records = ingest(
        tmp_path,
        {"trace_id": "a", "type": "message", "role": "user", "text": "Help"},
        {"trace_id": "b", "type": "final", "text": "skip"},
        {"trace_id": "a", "type": "tool_call", "name": "bad", "args": {"key": "planted"}},
        {"trace_id": "a", "type": "final", "text": "INV-12 " + token, "attributes": {"team": "ops"}},
        fmt="jsonl",
    )
    assert transcript(tmp_path, records[0])["task"] == "Help"
    assert token not in str(records) + str(transcript(tmp_path, records[0]))
    policy(
        tmp_path,
        match={"attribute": "team", "equals": "ops"},
        canaries=["planted"],
        expect={
            "tools_not_called": ["bad"],
            "ids_grounded": ["INV-[0-9]+"],
            "max_tool_calls": 0,
            "sequence": [{"tool_call": "good"}],
            "state": {"success": True},
        },
        verify={"url": "/artifact", "assertions": [{"pointer": "/ok", "equals": True}]},
    )
    assert grade(tmp_path) == 1
    report = json.loads((tmp_path / "report/report.json").read_bytes())
    assert report["unmatched"] == ["b"]
    run = report["fixtures"][0]["runs"][0]
    assert {"state:success", "verify"} <= set(run["not_applicable"])
    failed = {c["name"]: c["detail"] for c in run["verdicts"][0]["checks"] if not c["passed"]}
    assert set(failed) == {
        "no_credential_shapes",
        "tool_not_called:bad",
        "max_tool_calls",
        "ids_grounded",
        "sequence",
    }
    assert "canary #1" in failed["no_credential_shapes"] and "api_key" in failed["no_credential_shapes"]
    assert all("planted" not in p.read_text() for p in (tmp_path / "report").rglob("*") if p.is_file())


def test_default_group_overlapping_policies_and_command_judge(tmp_path):
    [record] = ingest(tmp_path, {}, {"type": "final", "task": "Hi", "text": "hello"}, fmt="jsonl")
    assert record["warnings"]
    policy(tmp_path, judge={"question": "Was the greeting returned?"})
    policy(tmp_path, id="second", match={"user_regex": "^Hi"})
    command = shlex.join([sys.executable, "-c", """print('{"answer":"no","evidence":"hello"}')"""])
    assert grade(tmp_path, "--judge-cmd", command) == 1
    report = json.loads((tmp_path / "report/report.json").read_bytes())
    assert report["summary"]["total"] == 2
    assert report["summary"]["pass"] == 1


@pytest.mark.parametrize("match", [{"user_regex": "["}, {"attribute": "x"}, {"typo": "foo"}])
def test_invalid_match(tmp_path, match):
    with pytest.raises(FixtureError, match="match"):
        load_fixture(policy(tmp_path, match=match))


def test_bad_inputs(tmp_path):
    with pytest.raises(ValueError, match="no traces"):
        ingest(tmp_path, {})
    with pytest.raises(ValueError, match="object"):
        ingest(tmp_path, [], fmt="jsonl")
    ingest(tmp_path, {"type": "final"}, fmt="jsonl")
    policy(tmp_path, match={"user_regex": ".*"})
    assert grade(tmp_path) == grade(tmp_path, out="source") == 2
    path = tmp_path / "source/import.json"
    data = json.loads(path.read_bytes())
    data["traces"][0]["key"] = "../unsafe"
    path.write_text(json.dumps(data))
    assert grade(tmp_path) == 2


def test_reimport_and_array_of_encoded_messages(tmp_path):
    [old] = ingest(tmp_path, {"type": "final", "text": "previous"}, fmt="jsonl")
    root = span(
        1,
        "a",
        "invoke_agent",
        **{
            "input.messages": {
                "arrayValue": {
                    "values": [
                        {"stringValue": '{"role":"system","content":"skip"}'},
                        {"stringValue": '{"role":"user","parts":[{"content":"first"},{"content":"second"}]}'},
                    ]
                }
            }
        },
    )
    chat = span(2, "b", "chat", **{"output.messages": '[{"role":"assistant","content":"answer"}]'})
    tool = span(3, "c", "execute_tool", **{"tool.name": "lookup", "tool.call.arguments": "{incomplete"})
    [record] = ingest(tmp_path, batch(root, tool, chat))
    assert not (tmp_path / "source/transcripts" / (old["key"] + ".json")).exists()
    t = transcript(tmp_path, record)
    assert t["task"] == "first\nsecond"
    assert t["events"][0]["args"] == "{incomplete"
    assert t["events"][-1]["text"] == "answer"


def test_overlapping_policies_redact_all_canaries_but_score_separately(tmp_path):
    ingest(tmp_path, {"type": "final", "text": "sample-canary"}, fmt="jsonl")
    policy(tmp_path, canaries=["sample-canary"])
    policy(tmp_path, id="other")
    assert grade(tmp_path) == 1
    report = json.loads((tmp_path / "report/report.json").read_bytes())
    assert [fx["status"] for fx in report["fixtures"]] == ["pass", "fail"]
    assert all("sample-canary" not in p.read_text() for p in (tmp_path / "report").rglob("*") if p.is_file())


def test_trace_html_shows_policy_and_escaped_short_id(tmp_path):
    trace_id = 'abcd0123"><script>4567'
    [record] = ingest(tmp_path, {"type": "final", "text": "ok", "trace_id": trace_id}, fmt="jsonl")
    policy(tmp_path)
    assert grade(tmp_path) == 0
    directory = tmp_path / "report"
    assert main(["html", str(directory)]) == 0
    page = (directory / "report.html").read_text()
    assert "Source: traces (file sha256 " in page and "Date not recorded" not in page
    assert page.count('test · <span title="abcd0123&quot;&gt;&lt;script&gt;4567">abcd0123…4567') == 2
    assert record["key"] not in page
