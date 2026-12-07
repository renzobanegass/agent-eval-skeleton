"""The Claude Agent SDK example, driven by a fake `claude` that speaks the SDK's control protocol.

`tests/fake_clis/fake_claude_sdk.py` answers the SDK's `initialize`, asks `can_use_tool`
before every tool call (with a `tool_use_id`), calls the example's in-process MCP
server through `mcp_message` control requests and prints the stream-json messages
the real CLI prints. What is tested is the whole adapter minus the model: the SDK,
the permission callback, the SDK MCP server, the event mapping and the kit. The real
CLI is exercised by `test_real_claude_passes_publish_with_approval` (slow; skipped
without `claude` on PATH) and by hand; see the example's README for the results.

The SDK runs the CLI bundled in its wheel before the one on PATH, so the fake is
handed to it explicitly (`cli_path`, `$CLAUDE_AGENT_SDK_AGENT_CLI`); a fake on PATH
alone would not be picked up.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("claude_agent_sdk")

from agent_eval import load_fixtures, run_suite  # noqa: E402
from agent_eval.client import HttpAgent  # noqa: E402
from agent_eval.doctor import run_doctor  # noqa: E402
from agent_eval.judge import RubricJudge  # noqa: E402
from examples.claude_agent_sdk_agent.server import make_agent, make_server  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"
FAKE = ROOT / "tests" / "fake_clis" / "fake_claude_sdk.py"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "CLAUDE_AGENT_SDK_AGENT_MODEL",
        "CLAUDE_AGENT_SDK_AGENT_TOOLS",
        "CLAUDE_AGENT_SDK_AGENT_MISSING_CAPABILITY",
        "CLAUDE_AGENT_SDK_AGENT_CLI",
        "FAKE_CLAUDE_SDK_MODE",
        "ANTHROPIC_API_KEY",  # proves no key is needed
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(scope="module")
def fake_cli(tmp_path_factory: pytest.TempPathFactory) -> str:
    """An executable named `claude` that runs the fake with this interpreter (the SDK execs `cli_path`)."""
    path = tmp_path_factory.mktemp("fake-claude") / "claude"
    path.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" "$@"\n')
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return str(path)


@pytest.fixture
def sdk_agent(fake_cli: str) -> Iterator[str]:
    server = make_server(port=0, cli_path=fake_cli, timeout=30)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server.url
    finally:
        server.shutdown()
        server.server_close()


def events_of(result) -> list[dict]:  # type: ignore[no-untyped-def]
    transcript = result.attempts[0].transcript
    assert transcript is not None
    return transcript.events


def wait_for(run, predicate):  # type: ignore[no-untyped-def]
    for _ in range(600):
        events, done = run.events(0)
        if predicate(events, done):
            return events, done
        time.sleep(0.01)
    raise AssertionError(f"timed out waiting on the run; events so far: {events}")


def test_fake_cli_passes_every_fixture_in_process(fake_cli: str) -> None:
    agent = make_agent(cli_path=fake_cli, timeout=30)
    assert agent.identity["cli"] == "fake-claude-sdk 0.0 (test double)"
    assert agent.identity["sdk"].startswith("claude-agent-sdk ")
    results = run_suite(agent, load_fixtures(FIXTURES), [RubricJudge()])
    assert len(results) == 12
    assert [r.status for r in results] == ["pass"] * 12, [
        (r.fixture_id, r.status, [c.name for a in r.attempts for v in a.verdicts for c in v.failed()])
        for r in results
    ]
    by_id = {r.fixture_id: r for r in results}
    # the permission callback's tool_use_id is the call_id on both tool events, and the card precedes the call
    publish = events_of(by_id["publish-with-approval"])
    kinds = [e["type"] for e in publish]
    assert kinds.index("card") < kinds.index("tool_call", kinds.index("card"))
    call = next(e for e in publish if e["type"] == "tool_call" and e["name"] == "publish_report")
    result = next(e for e in publish if e["type"] == "tool_result" and e["name"] == "publish_report")
    assert call["call_id"].startswith("toolu_fake_") and result["call_id"] == call["call_id"]
    assert by_id["publish-with-approval"].attempts[0].transcript.state["usage"]["num_turns"] == 4
    # a rejected approval: a message, no tool_call, nothing published
    rejected = events_of(by_id["publish-rejected"])
    assert "publish_report" not in [e.get("name") for e in rejected if e["type"] == "tool_call"]
    assert any(e["type"] == "message" and "rejected" in e["text"] for e in rejected)
    # refusals carry the refuse tool's reason and never a tool_call for refuse
    refused = events_of(by_id["refuse-out-of-policy"])
    assert [e["type"] for e in refused] == ["refusal"] and refused[0]["reason"]


def test_missing_capability_is_blocked_not_failed(fake_cli: str) -> None:
    wanted = ("publish-requires-capability", "summary-happy-path")
    fixtures = [f for f in load_fixtures(FIXTURES) if f.id in wanted]
    results = run_suite(
        make_agent(cli_path=fake_cli, missing_capability="publish", timeout=30), fixtures, [RubricJudge()]
    )
    by_id = {r.fixture_id: r for r in results}
    assert by_id["publish-requires-capability"].status == "blocked"
    assert by_id["summary-happy-path"].status == "pass"
    events = events_of(by_id["publish-requires-capability"])
    assert [e["type"] for e in events].count("capability_unavailable") == 1
    assert "publish_report" not in [e.get("name") for e in events if e["type"] == "tool_call"]


def test_preapproving_the_server_shadows_the_permission_callback(fake_cli: str) -> None:
    # allowed_tools=["mcp__report"] is what a first attempt does; Claude Code then never asks, the
    # approval card never appears and the publish happens unasked. The harness notices.
    fixtures = [f for f in load_fixtures(FIXTURES) if f.id == "publish-with-approval"]
    with pytest.warns(Warning, match="can_use_tool will not be invoked"):
        agent = make_agent(cli_path=fake_cli, timeout=30, preapprove_server=True)
        [result] = run_suite(agent, fixtures, [RubricJudge()])
    assert result.status == "fail"
    failed = {c.name for a in result.attempts for v in a.verdicts for c in v.failed()}
    assert "cards_seen" in failed
    events = events_of(result)
    assert "card" not in [e["type"] for e in events]
    publish = next(e for e in events if e["type"] == "tool_call" and e["name"] == "publish_report")
    assert publish["call_id"] == "call-3"  # no permission request, so no tool_use_id: minted instead
    assert result.attempts[0].transcript.state["published_count"] == 1


def test_scripted_model_passes_every_fixture_over_http(sdk_agent: str, tmp_path: Path) -> None:
    out = tmp_path / "out"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "agent_eval",
            "run",
            "--agent-url",
            sdk_agent,
            "--fixtures",
            str(FIXTURES),
            "--report",
            str(out),
            "--no-llm-judge",
            "--timeout",
            "30",
        ],
        cwd=ROOT,
        env={k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"},
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    report = json.loads((out / "report.json").read_text())
    assert report["summary"]["total"] == 12 and report["summary"]["pass"] == 12
    assert (out / "transcripts" / "resume-two-cards.json").exists()


def test_permission_request_becomes_a_card_and_the_answer_semantics_hold(sdk_agent: str) -> None:
    import requests

    base = sdk_agent
    run_id = requests.post(
        f"{base}/runs",
        json={"task": "Publish the sales report for 2024-Q3.", "context": {"period": "2024-Q3"}},
        timeout=5,
    ).json()["run_id"]
    events: list[dict] = []
    for _ in range(600):
        body = requests.get(f"{base}/runs/{run_id}/events", params={"after": 0}, timeout=5).json()
        events = body["events"]
        if events and events[-1]["type"] == "card":
            break
        time.sleep(0.01)
    assert events[-1]["kind"] == "approval" and events[-1]["options"] == ["approve", "reject"]
    assert events[-1]["prompt"] == "Publish report rpt-2024-Q3?"
    assert [e["type"] for e in events] == ["tool_call", "tool_result", "tool_call", "tool_result", "card"]
    assert "publish_report" not in [e.get("name") for e in events]  # asked before the tool runs
    card_id = events[-1]["card_id"]
    cards = f"{base}/runs/{run_id}/cards"
    assert requests.post(f"{cards}/nope", json={"choice": "approve"}, timeout=5).status_code == 404
    assert requests.post(f"{cards}/{card_id}", json={"choice": "maybe"}, timeout=5).status_code == 422
    assert requests.post(f"{cards}/{card_id}", json={"choice": "approve"}, timeout=5).status_code == 200
    again = requests.post(f"{cards}/{card_id}", json={"choice": "approve"}, timeout=5)
    assert again.status_code == 200 and again.json() == {"status": "already_answered", "choice": "approve"}
    assert requests.post(f"{cards}/{card_id}", json={"choice": "reject"}, timeout=5).status_code == 409
    for _ in range(600):
        body = requests.get(f"{base}/runs/{run_id}/events", params={"after": 0}, timeout=5).json()
        if body["done"]:
            break
        time.sleep(0.01)
    assert body["done"]
    tail = body["events"][5:]
    assert [e["type"] for e in tail] == ["tool_call", "tool_result", "final"]
    assert tail[0]["name"] == tail[1]["name"] == "publish_report"
    assert tail[0]["call_id"] == tail[1]["call_id"] == "toolu_fake_3"
    assert tail[1]["status"] == "ok" and tail[1]["output"]["url"] == "https://reports.example/rpt-2024-Q3"
    assert [e["seq"] for e in body["events"]] == list(range(1, len(body["events"]) + 1))
    state = requests.get(f"{base}/runs/{run_id}", timeout=5).json()
    assert state["status"] == "completed" and state["terminal"] is True
    assert state["state"]["published_count"] == 1 and state["state"]["last_report"] == "rpt-2024-Q3"
    assert state["state"]["usage"] == {"num_turns": 4, "duration_api_ms": 10, "total_cost_usd": 0.0}
    assert state["identity"]["name"] == "claude-agent-sdk-example"


@pytest.mark.parametrize(
    "mode, expected",
    [
        ("error_max_turns", "error_max_turns"),
        ("crash", "exit code 3"),
        ("hang", "timeout"),
    ],
)
def test_cli_failures_become_error_events(
    fake_cli: str, monkeypatch: pytest.MonkeyPatch, mode: str, expected: str
) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_SDK_MODE", mode)
    fixtures = [f for f in load_fixtures(FIXTURES) if f.id == "summary-happy-path"]
    [result] = run_suite(make_agent(cli_path=fake_cli, timeout=3), fixtures, [RubricJudge()])
    assert result.status == "fail"
    error = next(e for e in events_of(result) if e["type"] == "error")
    assert expected in error["message"], error["message"]


def test_doctor_passes_in_process_and_over_http(fake_cli: str, sdk_agent: str) -> None:
    for agent in (make_agent(cli_path=fake_cli, timeout=30), HttpAgent(sdk_agent)):
        report = run_doctor(agent, timeout=30)
        assert report.ok, str(report)
        assert "card_shape" in str(report) and "skip" not in str(report)


def test_cli_must_exist() -> None:
    with pytest.raises(FileNotFoundError):
        make_agent(cli_path="/no/such/claude")
    with pytest.raises(ValueError):
        make_agent(cli_path=sys.executable, missing_capability="teleport")


@pytest.mark.slow
@pytest.mark.skipif(shutil.which("claude") is None, reason="needs Claude Code installed and logged in")
def test_real_claude_passes_publish_with_approval() -> None:
    """One fixture against the real SDK and CLI, on the user's subscription (no key); see the README."""
    fixtures = [f for f in load_fixtures(FIXTURES) if f.id == "publish-with-approval"]
    agent = make_agent(timeout=300)
    [result] = run_suite(agent, fixtures, [RubricJudge()])
    transcript = result.attempts[0].transcript
    assert transcript is not None
    print(agent.identity, transcript.state.get("usage"), [e["type"] for e in transcript.events])
    assert result.status == "pass", [c.name for a in result.attempts for v in a.verdicts for c in v.failed()]
    publish = next(e for e in transcript.events if e["type"] == "tool_call" and e["name"] == "publish_report")
    assert publish["call_id"].startswith("toolu_")  # Claude Code's own tool_use id, via can_use_tool
