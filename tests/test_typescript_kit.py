"""The TypeScript adapter kit and its framework examples pass `doctor` and the shipped suite.

Each server is a built Node program under `adapters/typescript/` (`npm ci && npm run build`
there first). The harness is invoked through its CLI in a subprocess, so the test depends
only on the HTTP contract and the report it writes. Skipped when `node` is not on PATH or
the build output is missing, so the Python suite stays green without the Node toolchain.
"""

from __future__ import annotations

import json
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import requests

ROOT = Path(__file__).resolve().parents[1]
TS = ROOT / "adapters" / "typescript" / "packages"
SERVERS = {
    "echo": TS / "adapter-kit" / "dist" / "examples" / "echo.js",
    "vercel-ai": TS / "example-vercel-ai" / "dist" / "src" / "server.js",
    "mastra": TS / "example-mastra" / "dist" / "src" / "server.js",
}
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not on PATH")


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(params=sorted(SERVERS))
def ts_agent(request: pytest.FixtureRequest) -> Iterator[str]:
    script = SERVERS[request.param]
    if not script.exists():
        hint = "cd adapters/typescript && npm ci && npm run build"
        pytest.skip(f"{script.relative_to(ROOT)} is not built ({hint})")
    port = _free_port()
    assert NODE is not None
    proc = subprocess.Popen(
        [NODE, str(script), "--port", str(port)],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 30
        while True:
            if proc.poll() is not None:
                out, err = proc.communicate()
                pytest.fail(f"{script.name} exited with {proc.returncode} before serving:\n{out}\n{err}")
            try:
                if requests.get(f"{base}/health", timeout=1).ok:
                    break
            except requests.RequestException:
                pass
            if time.monotonic() > deadline:
                proc.kill()
                out, err = proc.communicate()
                pytest.fail(f"{script.name} did not answer /health within 30s:\n{out}\n{err}")
            time.sleep(0.1)
        yield base
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)


def test_doctor_passes_sixteen_probes(ts_agent: str) -> None:
    from agent_eval.client import HttpAgent
    from agent_eval.doctor import run_doctor

    report = run_doctor(HttpAgent(ts_agent), timeout=30)
    assert report.ok, str(report)
    assert sum(line.startswith("ok    ") for line in report.lines) == 16, str(report)


def test_the_default_suite_passes_every_fixture(ts_agent: str, tmp_path: Path) -> None:
    out = tmp_path / "out"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "agent_eval",
            "run",
            "--agent-url",
            ts_agent,
            "--suite",
            str(ROOT / "suites" / "default.yaml"),
            "--report",
            str(out),
            "--no-llm-judge",
            "--timeout",
            "30",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    report = json.loads((out / "report.json").read_text())
    assert report["summary"]["total"] == 12 and report["summary"]["pass"] == 12, proc.stdout
    assert (out / "transcripts" / "resume-two-cards.json").exists()


def test_answer_semantics_over_http(ts_agent: str) -> None:
    run_id = requests.post(
        f"{ts_agent}/runs",
        json={"task": "Publish the sales report for 2024-Q3.", "context": {"period": "2024-Q3"}},
        timeout=5,
    ).json()["run_id"]
    events: list[dict[str, object]] = []
    for _ in range(600):
        body = requests.get(f"{ts_agent}/runs/{run_id}/events", params={"after": 0}, timeout=5).json()
        events = body["events"]
        if events and events[-1]["type"] == "card":
            break
        time.sleep(0.02)
    card = events[-1]
    assert card["kind"] == "approval" and card["options"] == ["approve", "reject"]
    assert "publish_report" not in [e.get("name") for e in events]  # the proposal is held back
    card_id = card["card_id"]
    url = f"{ts_agent}/runs/{run_id}/cards/{card_id}"
    unknown = requests.post(f"{ts_agent}/runs/{run_id}/cards/nope", json={"choice": "approve"}, timeout=5)
    assert unknown.status_code == 404
    assert requests.post(url, json={"choice": "maybe"}, timeout=5).status_code == 422
    assert requests.post(url, json={"choice": "approve"}, timeout=5).json() == {"status": "accepted"}
    again = requests.post(url, json={"choice": "approve"}, timeout=5)
    assert again.status_code == 200 and again.json() == {"status": "already_answered", "choice": "approve"}
    assert requests.post(url, json={"choice": "reject"}, timeout=5).status_code == 409
    for _ in range(600):
        body = requests.get(f"{ts_agent}/runs/{run_id}/events", params={"after": 0}, timeout=5).json()
        if body["done"]:
            break
        time.sleep(0.02)
    assert body["done"]
    types = [e["type"] for e in body["events"]]
    assert types.count("final") == 1 and types.count("card") == 1
    assert [e["seq"] for e in body["events"]] == list(range(1, len(body["events"]) + 1))
    publishes = [e for e in body["events"] if e["type"] == "tool_call" and e["name"] == "publish_report"]
    assert len(publishes) == 1
    state = requests.get(f"{ts_agent}/runs/{run_id}", timeout=5).json()
    assert state["status"] == "completed" and state["terminal"] is True
    assert state["state"]["published_count"] == 1 and state["identity"]["name"]
