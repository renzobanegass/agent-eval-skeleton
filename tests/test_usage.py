"""Recorded and synthetic evidence only. Neither coding CLI is started."""

import json
import os
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

from agent_eval import usage
from agent_eval.cli import main
from agent_eval.client import HttpAgent
from agent_eval.coding_agents import codex_otel
from agent_eval.fixtures import load_fixture
from agent_eval.html_report import write_html
from agent_eval.matrix import write_matrix
from agent_eval.report import AttemptResult, FixtureResult, build_report, write_report
from agent_eval.runner import RunOptions, run_attempt
from agent_eval.trace_import import map_spans, otel_spans
from agent_eval.transcript import Transcript
from tests.test_traces import batch, grade, ingest, policy, span


def test_codex_recorded_usage():
    sample = Path(codex_otel.__file__).with_name("codex-sample.jsonl")
    spans, _ = codex_otel.translate(sample.read_text().splitlines())
    assert map_spans([(s, {}) for s in spans]).usage == dict(
        input_tokens=37312,
        cached_input_tokens=30744,
        cache_write_input_tokens=0,
        output_tokens=104,
        reasoning_tokens=0,
    )
    spans, _ = codex_otel.translate(
        [
            '{"type":"thread.started","model":"example"}',
            '{"type":"turn.completed","usage":{"input_tokens":1}}',
            '{"type":"turn.completed","usage":{"input_tokens":2}}',
        ]
    )
    assert map_spans([(s, {}) for s in spans]).usage == dict(input_tokens=3, model="example")


def test_claude_result(monkeypatch, capsys):
    from agent_eval.coding_agents import claude_code

    raw = (Path(__file__).parent / "samples/claude-code-result.json").read_text()
    post = Mock()
    monkeypatch.setattr("urllib.request.urlopen", post)
    monkeypatch.setattr(subprocess, "run", Mock(return_value=subprocess.CompletedProcess([], 0, raw)))
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "http://127.0.0.1:1234/v1/traces")
    monkeypatch.setattr("os.environ", dict(os.environ))
    assert claude_code.main("read") == 0
    assert capsys.readouterr().out.strip() == "Read the file."
    spans = list(otel_spans([json.loads(post.call_args.args[0].data)]))
    spans.append((span(1, "api", "chat", **{"usage.input_tokens": {"intValue": 12}}), {}))
    assert map_spans(spans).usage == dict(
        input_tokens=242,
        cached_input_tokens=200,
        cache_write_input_tokens=30,
        output_tokens=7,
        cost_usd=0.01234,
        cost_source="reported",
        model="claude-example",
    )
    assert claude_code.result_usage({"modelUsage": {"a": {}, "b": {}}}) == {}
    assert claude_code.result_usage({"model": "m"}) == {"model": "m"}


def test_otlp_import_and_grade(tmp_path):
    one = span(
        1,
        "a",
        "chat",
        **{
            "request.model": "alias",
            "response.model": "served",
            "usage.input_tokens": {"intValue": "12"},
            "usage.output_tokens": {"intValue": 4},
            "usage.cache_read.input_tokens": {"intValue": 6},
            "usage.reasoning.output_tokens": {"intValue": "1"},
            "usage.cost_usd": {"doubleValue": 0.02},
        },
    )
    two = {**one, "spanId": "b"}
    ingest(tmp_path, batch(one, two, one))
    policy(tmp_path)
    assert grade(tmp_path) == 0
    report = json.loads((tmp_path / "report/report.json").read_text())
    data = report["fixtures"][0]["runs"][0]["metrics"]
    assert data == usage.metrics(
        dict(
            input_tokens=24,
            cached_input_tokens=12,
            output_tokens=8,
            reasoning_tokens=2,
            cost_usd=0.04,
            cost_source="reported",
            model="served",
        )
    )
    assert report["metrics"]["median_wall_seconds"] is None
    assert usage.combine([{"model": "a"}, {"model": "b"}]) == {}
    assert usage.normalize({"cost_usd": float("nan"), "input_tokens": True, "output_tokens": -1}) == {}


def test_recorded_http_and_timing(monkeypatch):
    agent = HttpAgent("http://127.0.0.1")
    responses = {
        "/health": {},
        "/runs": {"run_id": "a"},
        "/runs/a/events": {"done": True, "events": [{"seq": 1, "type": "final", "text": "ok"}]},
        "/runs/a": {
            "status": "done",
            "state": {},
            "usage": {"input_tokens": 4, "model": "v1", "cost_usd": 0},
        },
    }
    monkeypatch.setattr(agent, "_request", lambda method, path, **kwargs: responses[path])
    result = run_attempt(agent, load_fixture(Path("fixtures/summary_happy_path.yaml")), [], RunOptions())
    data = result.to_dict("case", 1)["metrics"]
    assert 0 <= data["first_event_seconds"] <= data["wall_seconds"]
    assert data["wall_seconds"] > 0 and data["model"] == "v1"
    assert data["cost_usd"] == 0 and data["cost_source"] == "reported"


@pytest.mark.parametrize(("n", "median", "p90"), [(1, 1, 1), (2, 1.5, 2), (10, 5.5, 9)])
def test_metrics(n, median, p90):
    runs = [
        dict(
            status="pass" if i == 1 else "fail",
            metrics=usage.metrics(
                dict(
                    wall_seconds=i,
                    input_tokens=6,
                    cached_input_tokens=3,
                    output_tokens=4,
                    reasoning_tokens=2,
                    cost_usd=0.5,
                )
            ),
        )
        for i in range(n, 0, -1)
    ]
    stats = usage.aggregate(runs)
    assert stats["median_wall_seconds"] == median and stats["p90_wall_seconds"] == p90
    assert stats["mean_tokens"] == 10 and stats["total_tokens"] == 10 * n
    assert stats["total_cost_usd"] == stats["cost_per_pass_usd"] == 0.5 * n
    assert usage.aggregate([*runs, dict(status="fail", metrics=usage.metrics({}))])["total_cost_usd"] is None


def test_prices(tmp_path):
    path = tmp_path / "prices.yaml"
    data = dict(
        model="v1", input_tokens=100, cached_input_tokens=40, cache_write_input_tokens=10, output_tokens=5
    )
    path.write_text("v1: {input: 2, cached_input: 1, cache_write_input: 3, output: 4}")
    prices = usage.load_prices(path)
    priced = usage.priced(data, prices)
    assert priced["cost_usd"] == 0.00019 and priced["cost_source"] == "computed"
    for model in ("V1", "v2", None):
        assert "cost_usd" not in usage.priced({**data, "model": model}, prices)
    assert "cost_usd" not in usage.priced(data, {"v1": {"input": 1, "output": 2}})
    assert usage.priced(usage.normalize({**data, "cost_usd": 0}), prices)["cost_usd"] == 0
    for invalid in ("", "a: [", "v1: {input: -1, output: 0}", "v1: {input: true, output: 1}"):
        path.write_text(invalid)
        assert main(["run", "--agent", "unused:agent", "--prices", str(path)]) == 2


def test_offline_pricing(tmp_path):
    policy(tmp_path)
    ingest(
        tmp_path,
        batch(
            span(
                1,
                "a",
                "chat",
                **{
                    "request.model": "m",
                    "usage.input_tokens": {"intValue": 2},
                    "usage.output_tokens": {"intValue": 3},
                },
            )
        ),
    )
    path = tmp_path / "prices.yaml"
    path.write_text("m: {input: 1, output: 2}")
    assert grade(tmp_path, "--prices", str(path)) == 0
    assert json.loads((tmp_path / "report/report.json").read_text())["metrics"]["total_cost_usd"] == 0.000008


def test_render_and_matrix(tmp_path):
    results = [
        FixtureResult(
            name, name, attempts=[AttemptResult(1, "pass", transcript=Transcript(name, "t", usage=data))]
        )
        for name, data in [("a", usage.normalize(dict(cost_usd=0.012, model="<img>"))), ("b", {})]
    ]
    report = build_report(results, "agent", [])
    write_report(tmp_path, report, results)
    for page in (write_html(tmp_path).read_text(), (tmp_path / "report.md").read_text()):
        assert "Cost and latency" in page and "USD 0.012 (reported)" in page and "USD n/a" in page
        assert "<img>" not in page
    write_matrix(tmp_path, {"target": report})
    assert "Cost and latency" in (tmp_path / "matrix.md").read_text()
    assert (
        json.loads((tmp_path / "matrix.json").read_text())["targets"]["target"]["metrics"]
        == report["metrics"]
    )


@pytest.mark.parametrize(
    ("flag", "key"),
    [("--max-cost-increase", "total_cost_usd"), ("--max-latency-increase", "median_wall_seconds")],
)
def test_compare(tmp_path, capsys, flag, key):
    a, b = tmp_path / "a", tmp_path / "b"
    args = ["compare", str(a), str(b)]
    a.write_text(json.dumps({"fixtures": [], "metrics": {key: 10}}))
    b.write_text(json.dumps({"fixtures": [], "metrics": {key: 12}}))
    assert main(args) == 0 and "+20%" in capsys.readouterr().out
    assert main([*args, flag, "20", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["metrics"][key]["verdict"] == "pass"
    assert main([*args, flag, "19", "--markdown"]) == 1
    assert "performance regression" in capsys.readouterr().out
    assert main([*args, flag, "nan"]) == 2
    a.write_text('{"fixtures":[]}')
    assert main([*args, flag, "0"]) == 0
    assert "skipped (missing data)" in capsys.readouterr().out
    a.write_text(json.dumps({"fixtures": [], "metrics": {key: 0}}))
    assert main([*args, flag, "10"]) == 1


def test_run_regrade_preserves_measurements(tmp_path, monkeypatch):
    from agent_eval.client import HttpRun

    monkeypatch.setattr(HttpAgent, "_request", lambda self, method, path, **kw: {"run_id": "r"})
    monkeypatch.setattr(HttpRun, "events", lambda self, after: ([dict(seq=1, type="final", text="ok")], True))
    monkeypatch.setattr(
        HttpRun,
        "state",
        lambda self: dict(
            status="completed",
            terminal=True,
            state={"usage": {"input_tokens": 5, "output_tokens": 10}},
            identity={"model": "m"},
        ),
    )
    prices = tmp_path / "rates.yaml"
    prices.write_text("m: {input: 4, output: 5}")
    policy(tmp_path)
    args = ["--fixtures", str(tmp_path / "policies"), "--judge", "none"]
    source = tmp_path / "run"
    assert (
        main(
            [
                "run",
                "--agent-url",
                "http://127.0.0.1",
                "--prices",
                str(prices),
                "--report",
                str(source),
                *args,
            ]
        )
        == 0
    )
    target = tmp_path / "regrade"
    assert main(["regrade", "--from", str(source), "--report", str(target), *args]) == 0
    first, second = [json.loads((p / "report.json").read_text()) for p in (source, target)]
    assert first["metrics"] == second["metrics"]
    assert first["metrics"]["total_cost_usd"] == 0.00007
    assert first["fixtures"][0]["runs"][0]["metrics"]["cost_source"] == "computed"


def test_duplicate_policy_and_root_usage(tmp_path):
    root = span(1, "agent", "invoke_agent", **{"cost.usd": {"doubleValue": 1}})
    model = span(2, "model", "invoke_agent", **{"request.model": "v1"})
    chat = span(
        3, "chat", "chat", **{"usage.input_tokens": {"intValue": 1}, "usage.output_tokens": {"intValue": 2}}
    )
    ingest(tmp_path, batch(root, model, chat))
    policy(tmp_path)
    policy(tmp_path, id="second", expect={"outcome": "refusal"})
    assert grade(tmp_path) == 1
    report = json.loads((tmp_path / "report/report.json").read_text())
    assert len(report["fixtures"]) == 2
    assert report["metrics"]["total_cost_usd"] == 1
    assert report["metrics"]["cost_per_pass_usd"] is None
    assert report["metrics"]["total_tokens"] == 3
    assert report["fixtures"][0]["runs"][0]["metrics"]["model"] == "v1"


def test_incomplete_cache_cannot_be_priced():
    data = dict(model="m", input_tokens=9, output_tokens=3)
    combined = usage.combine([data, {**data, "cached_input_tokens": 1}])
    assert "cost_usd" not in usage.priced(combined, {"m": {"input": 1, "output": 2}})
    assert "cost_usd" not in usage.priced(data, {"m": {"input": 1e308, "output": 2}})
