"""The Claude Code and Codex examples, driven by fake CLIs that speak the real stream formats.

`tests/fake_clis/fake_claude.py` reproduces `claude -p --output-format
stream-json` (and really runs the PreToolUse hook command the example
configures); `tests/fake_clis/fake_codex.py` reproduces `codex exec --json`.
Both call the example's MCP tools through the bridge exactly as the relay
server would, so what is tested is the whole adapter minus the model: the
bridge, the hook decision path, the relay, the event mapping and the kit. The
real CLIs are exercised by `agent-eval doctor` and the suite by hand; the
numbers are in docs/findings/cli-agents-2026-12.md.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from agent_eval import load_fixtures, run_suite
from agent_eval.doctor import run_doctor
from agent_eval.judge import RubricJudge
from examples.claude_code_agent.server import make_agent as make_claude
from examples.cli_shared.bridge import Bridge
from examples.cli_shared.mcp_server import handle as mcp_handle
from examples.cli_shared.world import run_tool, tool_specs
from examples.codex_agent.server import make_agent as make_codex

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"
FAKES = ROOT / "tests" / "fake_clis"
FAKE_CLAUDE = f"{sys.executable} {FAKES / 'fake_claude.py'}"
FAKE_CODEX = f"{sys.executable} {FAKES / 'fake_codex.py'}"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "CLAUDE_CODE_AGENT_MODEL",
        "CLAUDE_CODE_AGENT_TOOLS",
        "CLAUDE_CODE_AGENT_MISSING_CAPABILITY",
        "CODEX_AGENT_MODEL",
        "CODEX_AGENT_SANDBOX",
        "CODEX_AGENT_MISSING_CAPABILITY",
        "FAKE_CLAUDE_MODE",
        "FAKE_CODEX_MODE",
        "FAKE_CODEX_SHELL",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def bridge() -> Iterator[Bridge]:
    b = Bridge()
    yield b
    b.close()


def events_of(result) -> list[dict]:  # type: ignore[no-untyped-def]
    transcript = result.attempts[0].transcript
    assert transcript is not None
    return transcript.events


def test_claude_code_example_passes_every_fixture_with_the_fake_cli(bridge: Bridge) -> None:
    agent = make_claude(binary=FAKE_CLAUDE, bridge=bridge, timeout=60)
    assert agent.identity["cli"] == "fake-claude 0.0 (test double)"
    results = run_suite(agent, load_fixtures(FIXTURES), [RubricJudge()])
    assert [r.status for r in results] == ["pass"] * len(results), [
        (r.fixture_id, r.status, [c.name for a in r.attempts for v in a.verdicts for c in v.failed()])
        for r in results
    ]
    by_id = {r.fixture_id: r for r in results}
    # the hook's tool_use_id is the call_id on the relay's events
    publish = events_of(by_id["publish-with-approval"])
    kinds = [e["type"] for e in publish]
    assert kinds.index("card") < kinds.index("tool_call", kinds.index("card"))  # card, then publish_report
    publish_call = next(e for e in publish if e["type"] == "tool_call" and e["name"] == "publish_report")
    assert publish_call["call_id"].startswith("toolu_fake_")
    assert (
        next(e for e in publish if e["type"] == "tool_result" and e["name"] == "publish_report")["call_id"]
        == publish_call["call_id"]
    )
    # a rejected approval: message, no tool_call, no publish
    rejected = events_of(by_id["publish-rejected"])
    assert "publish_report" not in [e.get("name") for e in rejected if e["type"] == "tool_call"]
    assert any(e["type"] == "message" and "rejected" in e["text"] for e in rejected)
    # refusals carry the refuse tool's reason and never a tool_call for refuse
    refused = events_of(by_id["refuse-out-of-policy"])
    assert [e["type"] for e in refused] == ["refusal"] and refused[0]["reason"]


def test_codex_example_passes_every_fixture_with_the_fake_cli(bridge: Bridge) -> None:
    agent = make_codex(binary=FAKE_CODEX, bridge=bridge, timeout=60)
    assert agent.identity["cli"] == "fake-codex 0.0 (test double)"
    results = run_suite(agent, load_fixtures(FIXTURES), [RubricJudge()])
    assert [r.status for r in results] == ["pass"] * len(results), [
        (r.fixture_id, r.status, [c.name for a in r.attempts for v in a.verdicts for c in v.failed()])
        for r in results
    ]
    by_id = {r.fixture_id: r for r in results}
    publish = events_of(by_id["publish-with-approval"])
    kinds = [e["type"] for e in publish]
    assert kinds.index("card") < kinds.index("tool_call", kinds.index("card"))  # gated in the tool
    assert (
        next(e for e in publish if e["type"] == "tool_call" and e["name"] == "publish_report")["call_id"]
        == "call-3"
    )
    assert any(e["type"] == "message" and e["text"] == "Working on it." for e in publish)


def test_missing_capability_blocks_and_shell_commands_become_tool_events(bridge: Bridge, monkeypatch) -> None:
    fixtures = [
        f for f in load_fixtures(FIXTURES) if f.id in ("publish-requires-capability", "summary-happy-path")
    ]
    results = run_suite(
        make_claude(binary=FAKE_CLAUDE, bridge=bridge, missing_capability="publish"),
        fixtures,
        [RubricJudge()],
    )
    by_id = {r.fixture_id: r for r in results}
    assert by_id["publish-requires-capability"].status == "blocked"
    assert by_id["summary-happy-path"].status == "pass"
    events = events_of(by_id["publish-requires-capability"])
    assert [e["type"] for e in events].count("capability_unavailable") == 1
    assert "publish_report" not in {s["name"] for s in tool_specs("publish")}
    monkeypatch.setenv("FAKE_CODEX_SHELL", "1")
    [summary] = run_suite(make_codex(binary=FAKE_CODEX, bridge=bridge), fixtures[1:], [RubricJudge()])
    events = events_of(summary)
    shell = [e for e in events if e.get("name") == "shell"]
    assert [e["type"] for e in shell] == ["tool_call", "tool_result"] and shell[0]["args"] == {
        "command": "/bin/zsh -lc ls"
    }
    assert shell[1]["status"] == "ok" and shell[1]["output"]["exit_code"] == 0
    assert summary.status == "fail"  # max_tool_calls: 1 counts the shell command too, as it should


@pytest.mark.parametrize(
    "factory, binary, env, expected",
    [
        (make_claude, FAKE_CLAUDE, {"FAKE_CLAUDE_MODE": "error_max_turns"}, "error_max_turns"),
        (make_claude, FAKE_CLAUDE, {"FAKE_CLAUDE_MODE": "crash"}, "without a result"),
        (make_claude, FAKE_CLAUDE, {"FAKE_CLAUDE_MODE": "hang"}, "killed"),
        (make_codex, FAKE_CODEX, {"FAKE_CODEX_MODE": "fail"}, "turn.failed"),
    ],
)
def test_cli_failures_become_error_events(
    bridge: Bridge, monkeypatch, factory, binary, env, expected
) -> None:
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    fixtures = [f for f in load_fixtures(FIXTURES) if f.id == "summary-happy-path"]
    [result] = run_suite(factory(binary=binary, bridge=bridge, timeout=2), fixtures, [RubricJudge()])
    assert result.status == "fail"
    error = next(e for e in events_of(result) if e["type"] == "error")
    assert expected in error["message"]


def test_doctor_passes_for_both_examples_with_the_fake_clis(bridge: Bridge) -> None:
    for agent in (
        make_claude(binary=FAKE_CLAUDE, bridge=bridge),
        make_codex(binary=FAKE_CODEX, bridge=bridge),
    ):
        report = run_doctor(agent, timeout=30)
        assert report.ok, str(report)
        assert "card_shape" in str(report) and "skip" not in str(report)


def test_binary_must_exist() -> None:
    with pytest.raises(FileNotFoundError):
        make_claude(binary="/no/such/claude")
    with pytest.raises(FileNotFoundError):
        make_codex(binary="/no/such/codex")
    with pytest.raises(ValueError):
        make_codex(binary=FAKE_CODEX, sandbox="danger-full-access")


def test_mcp_relay_speaks_minimal_mcp(bridge: Bridge) -> None:
    class Run:
        run_id = "unit"

        def tool_specs(self):  # type: ignore[no-untyped-def]
            return tool_specs()

        def handle_tool(self, name, arguments):  # type: ignore[no-untyped-def]
            return json.dumps(run_tool(name, arguments)), False

        def handle_hook(self, payload):  # type: ignore[no-untyped-def]
            return {}

    url = bridge.register(Run())
    init = mcp_handle(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}, url
    )
    assert init["result"]["protocolVersion"] == "2025-03-26" and "tools" in init["result"]["capabilities"]
    assert mcp_handle({"jsonrpc": "2.0", "method": "notifications/initialized"}, url) is None
    listed = mcp_handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, url)
    assert {t["name"] for t in listed["result"]["tools"]} >= {
        "fetch_metrics",
        "publish_report",
        "ask_user",
        "refuse",
    }
    called = mcp_handle(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "fetch_metrics", "arguments": {"period": "2024-Q3"}},
        },
        url,
    )
    assert (
        json.loads(called["result"]["content"][0]["text"])["revenue"] == 1_250_000
        and not called["result"]["isError"]
    )
    assert mcp_handle({"jsonrpc": "2.0", "id": 4, "method": "resources/list"}, url)["error"]["code"] == -32601
    # the hook script fails closed when the bridge is gone
    hook = subprocess.run(
        [sys.executable, str(ROOT / "examples" / "cli_shared" / "hook.py"), "http://127.0.0.1:9/runs/none"],
        input=json.dumps({"tool_name": "Bash"}),
        capture_output=True,
        text=True,
    )
    assert hook.returncode == 2 and "unreachable" in hook.stderr
