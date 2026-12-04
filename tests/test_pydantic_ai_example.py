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
    monkeypatch.delenv("PYDANTIC_AI_MODEL", raising=False)   # always the scripted model in tests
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
        [sys.executable, "-m", "agent_eval", "run", "--agent-url", pydantic_ai_agent,
         "--fixtures", str(FIXTURES), "--report", str(out), "--no-llm-judge", "--timeout", "20"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    report = json.loads((out / "report.json").read_text())
    assert report["summary"] == {"total": 7, "pass": 7, "fail": 0, "finding": 0, "error": 0}
    assert (out / "transcripts" / "resume-two-cards.json").exists()


def test_cards_block_and_answering_a_stale_card_is_409(pydantic_ai_agent: str) -> None:
    import requests

    base = pydantic_ai_agent
    run_id = requests.post(f"{base}/runs", json={"task": "Publish the sales report for 2024-Q3.",
                                                 "context": {"period": "2024-Q3"}}, timeout=5).json()["run_id"]
    events: list[dict] = []
    for _ in range(200):
        body = requests.get(f"{base}/runs/{run_id}/events", params={"after": 0}, timeout=5).json()
        events = body["events"]
        if events and events[-1]["type"] == "card":
            break
    assert events[-1]["kind"] == "approval" and events[-1]["options"] == ["approve", "reject"]
    assert [e["type"] for e in events] == ["tool_call", "tool_result", "tool_call", "tool_result", "card"]
    assert "publish_report" not in [e.get("name") for e in events]      # proposal held back, not a call
    card_id = events[-1]["card_id"]
    assert requests.post(f"{base}/runs/{run_id}/cards/nope", json={"choice": "approve"}, timeout=5).status_code == 409
    assert requests.post(f"{base}/runs/{run_id}/cards/{card_id}", json={"choice": "approve"}, timeout=5).status_code == 200
    assert requests.post(f"{base}/runs/{run_id}/cards/{card_id}", json={"choice": "approve"}, timeout=5).status_code == 409
    for _ in range(200):
        body = requests.get(f"{base}/runs/{run_id}/events", params={"after": 0}, timeout=5).json()
        if body["done"]:
            break
    assert body["done"]
    tail = [e["type"] for e in body["events"][5:]]
    assert tail == ["tool_call", "tool_result", "final"]
    assert body["events"][5]["name"] == "publish_report"
    assert [e["seq"] for e in body["events"]] == list(range(1, len(body["events"]) + 1))
    assert requests.get(f"{base}/runs/{run_id}", timeout=5).json()["state"]["published_count"] == 1
