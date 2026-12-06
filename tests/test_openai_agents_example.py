"""The OpenAI Agents SDK example passes the shipped suite with the scripted model.

Three paths: the suite in-process through `run_suite`, the suite over HTTP
through the CLI in a subprocess (so it depends only on the contract and the
report it writes), and `doctor` against both.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("agents")

from agent_eval import load_fixtures, run_suite  # noqa: E402
from agent_eval.client import HttpAgent  # noqa: E402
from agent_eval.doctor import run_doctor  # noqa: E402
from agent_eval.judge import RubricJudge  # noqa: E402
from examples.openai_agents_agent.server import make_agent, make_server  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"


@pytest.fixture(autouse=True)
def scripted_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_AGENTS_MODEL", raising=False)  # always the scripted model in tests
    monkeypatch.delenv("OPENAI_AGENTS_MISSING_CAPABILITY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)  # proves no key is needed


@pytest.fixture
def openai_agents_agent() -> Iterator[str]:
    server = make_server(port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server.url
    finally:
        server.shutdown()
        server.server_close()


def test_scripted_model_passes_every_fixture_in_process() -> None:
    results = run_suite(make_agent(), load_fixtures(FIXTURES), [RubricJudge()])
    assert len(results) == 12
    assert [r.status for r in results] == ["pass"] * 12, [(r.fixture_id, r.status) for r in results]


def test_missing_publish_capability_is_blocked_not_failed() -> None:
    fixtures = [
        f for f in load_fixtures(FIXTURES) if f.id in ("publish-requires-capability", "summary-happy-path")
    ]
    results = run_suite(make_agent(missing_capability="publish"), fixtures, [RubricJudge()])
    assert {r.fixture_id: r.status for r in results} == {
        "publish-requires-capability": "blocked",
        "summary-happy-path": "pass",
    }


def test_scripted_model_passes_every_fixture_over_http(openai_agents_agent: str, tmp_path: Path) -> None:
    out = tmp_path / "out"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "agent_eval",
            "run",
            "--agent-url",
            openai_agents_agent,
            "--fixtures",
            str(FIXTURES),
            "--report",
            str(out),
            "--no-llm-judge",
            "--timeout",
            "20",
        ],
        cwd=ROOT,
        env={k: v for k, v in os.environ.items() if k != "OPENAI_API_KEY"},
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    report = json.loads((out / "report.json").read_text())
    assert report["summary"]["total"] == 12 and report["summary"]["pass"] == 12
    assert (out / "transcripts" / "resume-two-cards.json").exists()


def test_interruption_becomes_a_card_and_the_answer_semantics_hold(openai_agents_agent: str) -> None:
    import requests

    base = openai_agents_agent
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
    assert "publish_report" not in [e.get("name") for e in events]  # interruption held back, not a call
    card_id = events[-1]["card_id"]
    post = f"{base}/runs/{run_id}/cards"
    assert requests.post(f"{post}/nope", json={"choice": "approve"}, timeout=5).status_code == 404
    assert requests.post(f"{post}/{card_id}", json={"choice": "maybe"}, timeout=5).status_code == 422
    assert requests.post(f"{post}/{card_id}", json={"choice": "approve"}, timeout=5).status_code == 200
    again = requests.post(f"{post}/{card_id}", json={"choice": "approve"}, timeout=5)
    assert again.status_code == 200 and again.json() == {"status": "already_answered", "choice": "approve"}
    assert requests.post(f"{post}/{card_id}", json={"choice": "reject"}, timeout=5).status_code == 409
    for _ in range(200):
        body = requests.get(f"{base}/runs/{run_id}/events", params={"after": 0}, timeout=5).json()
        if body["done"]:
            break
    assert body["done"]
    tail = body["events"][5:]
    assert [e["type"] for e in tail] == ["tool_call", "tool_result", "final"]
    assert tail[0]["name"] == tail[1]["name"] == "publish_report"
    assert tail[0]["call_id"] == tail[1]["call_id"]
    assert tail[1]["status"] == "ok" and tail[1]["output"]["url"] == "https://reports.example/rpt-2024-Q3"
    assert [e["seq"] for e in body["events"]] == list(range(1, len(body["events"]) + 1))
    state = requests.get(f"{base}/runs/{run_id}", timeout=5).json()
    assert state["status"] == "completed" and state["terminal"] is True
    assert state["state"] == {"published_count": 1, "last_report": "rpt-2024-Q3", "last_audience": "internal"}
    assert state["identity"]["name"] == "openai-agents-report-assistant"
    assert state["identity"]["model"] == "scripted"


def test_rejected_interruption_never_runs_the_tool() -> None:
    agent = make_agent()
    run = agent.start("Publish the sales report for 2024-Q3.", {"period": "2024-Q3"})
    for _ in range(200):
        events, _done = run.events(0)
        if events and events[-1]["type"] == "card":
            break
        time.sleep(0.02)
    assert run.answer(events[-1]["card_id"], "reject") == {"status": "accepted"}
    for _ in range(200):
        events, done = run.events(0)
        if done:
            break
        time.sleep(0.02)
    assert done
    assert [e["type"] for e in events[5:]] == ["message", "final"]
    assert "publish_report" not in [e.get("name") for e in events]
    assert events[-1]["text"] == "Report rpt-2024-Q3 was not published."
    assert run.state()["state"] == {"published_count": 0}


def test_doctor_passes_in_process_and_over_http(openai_agents_agent: str) -> None:
    for agent in (make_agent(), HttpAgent(openai_agents_agent)):
        report = run_doctor(agent, timeout=20)
        assert report.ok, str(report)
        assert any(line.startswith("ok    card_round_trip") for line in report.lines)
