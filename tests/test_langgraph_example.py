"""The LangGraph example passes the shipped suite with the scripted model.

Three paths: the in-process `Agent` object (`--agent examples.langgraph_agent:LangGraphAgent`),
the same agent behind `serve_http` driven through the CLI in a subprocess (so only the HTTP
contract and the written report are relied on), and `doctor` against both.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("langgraph")

from agent_eval import load_fixtures, run_suite  # noqa: E402
from agent_eval.judge import RubricJudge  # noqa: E402
from examples.langgraph_agent.server import LangGraphAgent, make_agent, make_server  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"


@pytest.fixture(autouse=True)
def scripted_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LANGGRAPH_MODEL", raising=False)  # always the scripted model in tests
    monkeypatch.delenv("LANGGRAPH_MISSING_CAPABILITY", raising=False)


@pytest.fixture
def langgraph_agent() -> Iterator[str]:
    server = make_server(port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def test_in_process_agent_passes_every_fixture() -> None:
    results = run_suite(LangGraphAgent(), load_fixtures(FIXTURES), [RubricJudge()])
    assert len(results) == 12
    assert [r.status for r in results] == ["pass"] * 12, [(r.fixture_id, r.status) for r in results]


def test_missing_publish_capability_blocks_the_fixture_that_declares_it() -> None:
    wanted = ("publish-requires-capability", "summary-happy-path")
    fixtures = [f for f in load_fixtures(FIXTURES) if f.id in wanted]
    results = run_suite(make_agent(missing_capability="publish"), fixtures, [RubricJudge()])
    by_id = {r.fixture_id: r for r in results}
    assert by_id["publish-requires-capability"].status == "blocked"
    assert by_id["summary-happy-path"].status == "pass"
    transcript = by_id["publish-requires-capability"].attempts[0].transcript
    assert transcript is not None
    events = transcript.events
    assert [e["type"] for e in events].count("capability_unavailable") == 1
    assert "publish_report" not in [e.get("name") for e in events if e["type"] == "tool_call"]


def test_scripted_model_passes_every_fixture_over_http(langgraph_agent: str, tmp_path: Path) -> None:
    out = tmp_path / "out"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "agent_eval",
            "run",
            "--agent-url",
            langgraph_agent,
            "--fixtures",
            str(FIXTURES),
            "--report",
            str(out),
            "--no-llm-judge",
            "--timeout",
            "20",
        ],
        cwd=ROOT,
        env={**os.environ},
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    report = json.loads((out / "report.json").read_text())
    assert report["summary"]["total"] == 12 and report["summary"]["pass"] == 12
    assert (out / "transcripts" / "resume-two-cards.json").exists()


def test_interrupt_becomes_a_card_and_resume_runs_the_tool_once(langgraph_agent: str) -> None:
    import requests

    base = langgraph_agent
    run_id = requests.post(
        f"{base}/runs",
        json={"task": "Publish the sales report for 2024-Q3.", "context": {"period": "2024-Q3"}},
        timeout=5,
    ).json()["run_id"]
    events: list[dict] = []
    for _ in range(200):
        body = requests.get(f"{base}/runs/{run_id}/events", params={"after": 0}, timeout=5).json()
        events = body["events"]
        if events and events[-1]["type"] == "card":
            break
    assert events[-1]["kind"] == "approval" and events[-1]["options"] == ["approve", "reject"]
    assert events[-1]["prompt"] == "Publish report rpt-2024-Q3?"
    assert [e["type"] for e in events] == ["tool_call", "tool_result", "tool_call", "tool_result", "card"]
    assert "publish_report" not in [e.get("name") for e in events]  # the interrupt comes before the call
    card_id = events[-1]["card_id"]
    cards = f"{base}/runs/{run_id}/cards"
    assert requests.post(f"{cards}/nope", json={"choice": "approve"}, timeout=5).status_code == 404
    assert requests.post(f"{cards}/{card_id}", json={"choice": "maybe"}, timeout=5).status_code == 422
    assert requests.post(f"{cards}/{card_id}", json={"choice": "approve"}, timeout=5).status_code == 200
    again = requests.post(f"{cards}/{card_id}", json={"choice": "approve"}, timeout=5)
    assert again.status_code == 200 and again.json() == {"status": "already_answered", "choice": "approve"}
    assert requests.post(f"{cards}/{card_id}", json={"choice": "reject"}, timeout=5).status_code == 409
    for _ in range(200):
        body = requests.get(f"{base}/runs/{run_id}/events", params={"after": 0}, timeout=5).json()
        if body["done"]:
            break
    assert body["done"]
    tail = body["events"][5:]
    assert [e["type"] for e in tail] == ["tool_call", "tool_result", "final"]  # node replayed, tool ran once
    assert tail[0]["name"] == "publish_report" and tail[0]["call_id"] == tail[1]["call_id"]
    assert tail[1]["status"] == "ok"
    assert [e["seq"] for e in body["events"]] == list(range(1, len(body["events"]) + 1))
    state = requests.get(f"{base}/runs/{run_id}", timeout=5).json()
    assert state["state"] == {"published_count": 1, "last_report": "rpt-2024-Q3", "last_audience": "internal"}
    assert state["status"] == "completed" and state["terminal"] is True
    assert state["identity"]["name"] == "langgraph-example" and state["identity"]["model"] == "scripted"
    assert state["identity"]["version"]


def test_doctor_passes_in_process_and_over_http(langgraph_agent: str) -> None:
    from agent_eval.client import HttpAgent
    from agent_eval.doctor import run_doctor

    for agent in (LangGraphAgent(), HttpAgent(langgraph_agent)):
        report = run_doctor(agent, timeout=20)
        assert report.ok, str(report)
        assert any(line.startswith("ok    card_round_trip") for line in report.lines)
