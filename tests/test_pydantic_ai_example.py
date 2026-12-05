"""The Pydantic AI example passes the shipped suite with the scripted model.

The harness is invoked through its CLI in a subprocess so this test does not
depend on the package's Python entry points, only on the HTTP contract and the
report it writes.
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

pytest.importorskip("pydantic_ai")

from examples.pydantic_ai_agent.server import make_server  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"


@pytest.fixture
def pydantic_ai_agent(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    monkeypatch.delenv("PYDANTIC_AI_MODEL", raising=False)  # always the scripted model in tests
    monkeypatch.setenv("PYDANTIC_AI_NO_BANNER", "1")
    server = make_server(port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def test_scripted_model_passes_every_fixture(pydantic_ai_agent: str, tmp_path: Path) -> None:
    out = tmp_path / "out"
    env = {**os.environ, "PYDANTIC_AI_NO_BANNER": "1"}
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "agent_eval",
            "run",
            "--agent-url",
            pydantic_ai_agent,
            "--fixtures",
            str(FIXTURES),
            "--report",
            str(out),
            "--no-llm-judge",
            "--timeout",
            "20",
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    report = json.loads((out / "report.json").read_text())
    assert report["summary"]["total"] == 10 and report["summary"]["pass"] == 10
    assert (out / "transcripts" / "resume-two-cards.json").exists()


def test_cards_block_and_the_answer_semantics_hold(pydantic_ai_agent: str) -> None:
    import requests

    base = pydantic_ai_agent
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
    assert [e["type"] for e in events] == ["tool_call", "tool_result", "tool_call", "tool_result", "card"]
    assert "publish_report" not in [e.get("name") for e in events]  # proposal held back, not a call
    card_id = events[-1]["card_id"]
    assert (
        requests.post(f"{base}/runs/{run_id}/cards/nope", json={"choice": "approve"}, timeout=5).status_code
        == 404
    )
    assert (
        requests.post(
            f"{base}/runs/{run_id}/cards/{card_id}", json={"choice": "maybe"}, timeout=5
        ).status_code
        == 422
    )
    assert (
        requests.post(
            f"{base}/runs/{run_id}/cards/{card_id}", json={"choice": "approve"}, timeout=5
        ).status_code
        == 200
    )
    again = requests.post(f"{base}/runs/{run_id}/cards/{card_id}", json={"choice": "approve"}, timeout=5)
    assert again.status_code == 200 and again.json() == {"status": "already_answered", "choice": "approve"}
    assert (
        requests.post(
            f"{base}/runs/{run_id}/cards/{card_id}", json={"choice": "reject"}, timeout=5
        ).status_code
        == 409
    )
    for _ in range(200):
        body = requests.get(f"{base}/runs/{run_id}/events", params={"after": 0}, timeout=5).json()
        if body["done"]:
            break
    assert body["done"]
    tail = [e["type"] for e in body["events"][5:]]
    assert tail == ["tool_call", "tool_result", "final"]
    assert body["events"][5]["name"] == "publish_report"
    assert [e["seq"] for e in body["events"]] == list(range(1, len(body["events"]) + 1))
    state = requests.get(f"{base}/runs/{run_id}", timeout=5).json()
    assert (
        state["state"]["published_count"] == 1
        and state["status"] == "completed"
        and state["terminal"] is True
    )
    assert (
        state["identity"]["name"] == "pydantic-ai-report-assistant"
        and state["identity"]["model"] == "scripted"
    )
    assert body["events"][5]["call_id"] == body["events"][6]["call_id"]


def test_doctor_passes_against_the_pydantic_example(pydantic_ai_agent: str) -> None:
    from agent_eval.doctor import run_doctor

    from agent_eval.client import HttpAgent

    report = run_doctor(HttpAgent(pydantic_ai_agent), timeout=20)
    assert report.ok, str(report)
    assert any(line.startswith("ok    card_round_trip") for line in report.lines)
