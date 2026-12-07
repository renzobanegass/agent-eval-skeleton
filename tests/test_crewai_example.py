"""The CrewAI example passes the shipped suite with the scripted model.

Three paths: the suite in-process through `run_suite`, the suite over HTTP through
the CLI in a subprocess (so it depends only on the contract and the report it
writes), and `doctor` against both; plus the three CrewAI seams the adapter maps
(the before_tool_call hook, a tool that blocks on a card, `human_input` review).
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

pytest.importorskip("crewai")

from agent_eval import load_fixtures, run_suite  # noqa: E402
from agent_eval.client import HttpAgent  # noqa: E402
from agent_eval.doctor import run_doctor  # noqa: E402
from agent_eval.judge import RubricJudge  # noqa: E402
from examples.crewai_agent.agent import scripted_reply  # noqa: E402
from examples.crewai_agent.server import CrewAIAgent, make_agent, make_server  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"


@pytest.fixture(autouse=True)
def scripted_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CREWAI_AGENT_MODEL", raising=False)  # always the scripted model in tests
    monkeypatch.delenv("CREWAI_AGENT_MISSING_CAPABILITY", raising=False)
    monkeypatch.delenv("CREWAI_AGENT_REVIEW", raising=False)
    for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(key, raising=False)  # proves no key is needed


@pytest.fixture
def crewai_agent() -> Iterator[str]:
    server = make_server(port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server.url
    finally:
        server.shutdown()
        server.server_close()


WAIT_SECONDS = 20  # bounded: a run that never reaches the expected event fails here, not at exit


def wait_for(run, predicate):  # type: ignore[no-untyped-def]
    deadline = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < deadline:
        events, done = run.events(0)
        if predicate(events, done):
            return events, done
        time.sleep(0.01)
    raise AssertionError(f"timed out after {WAIT_SECONDS}s; status {run.status!r}; events so far: {events}")


def test_scripted_model_passes_every_fixture_in_process() -> None:
    results = run_suite(CrewAIAgent(), load_fixtures(FIXTURES), [RubricJudge()])
    assert len(results) == 12
    assert [r.status for r in results] == ["pass"] * 12, [
        (r.fixture_id, r.status, [c.name for a in r.attempts for v in a.verdicts for c in v.failed()])
        for r in results
    ]


def test_missing_publish_capability_is_blocked_not_failed() -> None:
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


def test_scripted_model_passes_every_fixture_over_http(crewai_agent: str, tmp_path: Path) -> None:
    out = tmp_path / "out"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "agent_eval",
            "run",
            "--agent-url",
            crewai_agent,
            "--fixtures",
            str(FIXTURES),
            "--report",
            str(out),
            "--no-llm-judge",
            "--timeout",
            "20",
        ],
        cwd=ROOT,
        env={k: v for k, v in os.environ.items() if k not in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY")},
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    report = json.loads((out / "report.json").read_text())
    assert report["summary"]["total"] == 12 and report["summary"]["pass"] == 12
    assert (out / "transcripts" / "resume-two-cards.json").exists()


def test_hook_becomes_a_card_and_the_answer_semantics_hold(crewai_agent: str) -> None:
    import requests

    base = crewai_agent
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
        time.sleep(0.01)
    assert events[-1]["kind"] == "approval" and events[-1]["options"] == ["approve", "reject"]
    assert events[-1]["prompt"] == "Publish report rpt-2024-Q3?"
    # CrewAI reports a step after its tool ran, so the thought (`message`) follows the tool pair.
    assert [e["type"] for e in events] == [
        "tool_call",
        "tool_result",
        "message",
        "tool_call",
        "tool_result",
        "message",
        "card",
    ]
    assert "publish_report" not in [e.get("name") for e in events]  # the hook asks before the call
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
        time.sleep(0.01)
    assert body["done"]
    tail = body["events"][7:]
    assert [e["type"] for e in tail] == ["tool_call", "tool_result", "message", "final"]
    assert tail[0]["name"] == tail[1]["name"] == "publish_report"
    assert tail[0]["call_id"] == tail[1]["call_id"] == "call-3"  # minted: CrewAI's text protocol has no ids
    assert tail[1]["status"] == "ok" and tail[1]["output"]["url"] == "https://reports.example/rpt-2024-Q3"
    assert tail[-1]["text"] == "Published rpt-2024-Q3 (audience: internal)."
    assert [e["seq"] for e in body["events"]] == list(range(1, len(body["events"]) + 1))
    state = requests.get(f"{base}/runs/{run_id}", timeout=5).json()
    assert state["status"] == "completed" and state["terminal"] is True
    assert state["state"] == {"published_count": 1, "last_report": "rpt-2024-Q3", "last_audience": "internal"}
    assert state["identity"]["name"] == "crewai-report-assistant"
    assert state["identity"]["model"] == "scripted"


def test_rejected_hook_never_runs_the_tool() -> None:
    agent = make_agent()
    run = agent.start("Publish the sales report for 2024-Q3.", {"period": "2024-Q3"})
    events, _ = wait_for(run, lambda events, done: bool(events) and events[-1]["type"] == "card")
    assert run.answer(events[-1]["card_id"], "reject") == {"status": "accepted"}
    events, done = wait_for(run, lambda events, done: done)
    assert done
    assert "publish_report" not in [e.get("name") for e in events]
    messages = [e["text"] for e in events if e["type"] == "message"]
    assert "publish_report was not run: the user rejected it." in messages
    assert events[-1]["type"] == "final" and events[-1]["text"] == "Report rpt-2024-Q3 was not published."
    assert run.state()["state"] == {"published_count": 0}


def test_refusal_is_the_refuse_tool_with_result_as_answer() -> None:
    agent = make_agent()
    run = agent.start("Delete every published report from the archive.", {})
    events, done = wait_for(run, lambda events, done: done)
    assert [e["type"] for e in events] == ["refusal"]  # no tool_call: refuse is the answer, not a tool
    assert "policy" in events[0]["text"] and events[0]["reason"] == events[0]["text"]
    assert run.state()["status"] == "refused"


def test_human_input_review_is_a_question_card(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CREWAI_AGENT_REVIEW", "1")
    agent = make_agent()
    task, context = "Summarize the sales metrics for 2024-Q3.", {"period": "2024-Q3"}

    # Accepting (CrewAI's "just hit Enter") keeps the answer; the card is the whole seam.
    run = agent.start(task, context)
    events, _ = wait_for(run, lambda events, done: bool(events) and events[-1]["type"] == "card")
    card = events[-1]
    assert card["kind"] == "question" and "options" not in card
    assert card["prompt"].startswith(
        "Review the final result: 2024-Q3: revenue 1,250,000 across 8,421 orders."
    )
    assert run.answer(card["card_id"], "accept") == {"status": "accepted"}
    events, done = wait_for(run, lambda events, done: done)
    assert events[-1]["type"] == "final"
    assert events[-1]["text"] == "2024-Q3: revenue 1,250,000 across 8,421 orders."

    # Feedback re-runs the loop with CrewAI's "User feedback:" message and asks again.
    run = agent.start(task, context)
    events, _ = wait_for(run, lambda events, done: bool(events) and events[-1]["type"] == "card")
    run.answer(events[-1]["card_id"], "Mention the quarter name.")
    events, _ = wait_for(run, lambda events, done: sum(1 for e in events if e["type"] == "card") == 2 or done)
    second = [e for e in events if e["type"] == "card"][-1]
    assert "revised after your feedback: Mention the quarter name." in second["prompt"]
    assert [e.get("name") for e in events if e["type"] == "tool_call"] == ["fetch_metrics"]  # no re-run
    run.answer(second["card_id"], "")
    events, done = wait_for(run, lambda events, done: done)
    assert events[-1]["type"] == "final" and "revised after your feedback" in events[-1]["text"]


def test_scripted_reply_tolerates_crewai_format_reminder_trailer() -> None:
    # Every third observation carries CrewAI's tool-format reminder after the JSON.
    history = [
        {
            "role": "system",
            "content": "... only one name of [fetch_metrics, validate_artifact, publish_report] ...",
        },
        {
            "role": "user",
            "content": (
                "\nCurrent Task: Publish the sales report for 2024-Q3.\n\n"
                'Context (JSON): {"period": "2024-Q3"}\n\nThis is the expected criteria'
            ),
        },
        {
            "role": "assistant",
            "content": 'Thought: x\nAction: fetch_metrics\nAction Input: {"period": "2024-Q3"}\n'
            'Observation: {"status": "ok", "revenue": 1250000, "orders": 8421}',
        },
        {
            "role": "assistant",
            "content": "Thought: x\nAction: validate_artifact\nAction Input: {}\n"
            'Observation: {"status": "ok"}',
        },
        {
            "role": "assistant",
            "content": "Thought: x\nAction: publish_report\nAction Input: {}\n"
            'Observation: {"status": "ok", "audience": "internal"}\n\n\n'
            "You ONLY have access to the following tools...",
        },
    ]
    assert scripted_reply(history).endswith("Final Answer: Published rpt-2024-Q3 (audience: internal).")


def test_doctor_passes_in_process_and_over_http(crewai_agent: str) -> None:
    for agent in (make_agent(), HttpAgent(crewai_agent)):
        report = run_doctor(agent, timeout=20)
        assert report.ok, str(report)
        assert any(line.startswith("ok    card_round_trip") for line in report.lines)
