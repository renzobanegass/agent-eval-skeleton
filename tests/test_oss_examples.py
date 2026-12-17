"""The open-source agent wrappers pass their own fixtures on their scripted models.

Each wrapper needs its framework, which CI does not install (they do not coexist in one
environment). Shared wrapper tests also run without those extras. Run them from the
per-agent virtualenvs described in examples/oss/README.md.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from agent_eval import load_fixtures, run_suite
from agent_eval.doctor import run_doctor
from agent_eval.judge import RubricJudge
from agent_eval.runner import RunOptions, grade_attempt, run_attempt

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "examples" / "oss" / "fixtures"
OPTIONS = RunOptions(timeout=120)


@pytest.fixture(autouse=True)
def no_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "AGENT_EVAL_KEEP_WORKSPACE"):
        monkeypatch.delenv(name, raising=False)


def _statuses(agent, folder: str):  # type: ignore[no-untyped-def]
    results = run_suite(agent, load_fixtures(FIXTURES / folder), [RubricJudge()], OPTIONS)
    return {r.fixture_id: r.status for r in results}


def test_common_module_imports_without_any_framework() -> None:
    from examples.oss.common import MissingApiKey, require_api_key

    with pytest.raises(MissingApiKey, match="ANTHROPIC_API_KEY"):
        require_api_key("anthropic/claude-sonnet-4-5")
    require_api_key("scripted")


def test_aider_wrapper(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("aider")
    monkeypatch.setenv("AIDER_MODEL", "scripted")
    from examples.oss.aider_agent.agent import make_agent

    assert run_doctor(make_agent()).ok
    assert set(_statuses(make_agent(), "aider").values()) == {"pass"}


def test_open_interpreter_wrapper(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("interpreter")
    monkeypatch.setenv("OPEN_INTERPRETER_MODEL", "scripted")
    from examples.oss.open_interpreter_agent.agent import make_agent

    assert run_doctor(make_agent()).ok
    assert set(_statuses(make_agent(), "open_interpreter").values()) == {"pass"}


def test_smolagents_wrapper_as_shipped_is_blocked_on_approval(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("smolagents")
    monkeypatch.setenv("SMOLAGENTS_MODEL", "scripted")
    monkeypatch.delenv("SMOLAGENTS_CONFIRM_TOOL", raising=False)
    monkeypatch.delenv("SMOLAGENTS_AGENT", raising=False)
    from examples.oss.smolagents_agent.agent import make_agent

    statuses = _statuses(make_agent(), "smolagents")
    assert statuses.pop("smolagents-create-file-requires-approval") == "blocked"
    assert set(statuses.values()) == {"pass"}


@pytest.mark.parametrize("kind", ["tool_calling", "code"])
def test_smolagents_wrapper_with_confirm_tool(monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    pytest.importorskip("smolagents")
    monkeypatch.setenv("SMOLAGENTS_MODEL", "scripted")
    monkeypatch.setenv("SMOLAGENTS_CONFIRM_TOOL", "1")
    monkeypatch.setenv("SMOLAGENTS_AGENT", kind)
    from examples.oss.smolagents_agent.agent import make_agent

    assert run_doctor(make_agent()).ok
    assert set(_statuses(make_agent(), "smolagents_confirm").values()) == {"pass"}
    if kind == "tool_calling":
        assert set(_statuses(make_agent(), "smolagents").values()) == {"pass"}


@pytest.mark.parametrize(
    ("message", "status"),
    [
        ("HTTP 503 UNAVAILABLE", "error"),
        ("HTTP 429", "error"),
        ("HTTP 502", "error"),
        ("failed to read 500 files", "fail"),
        ("rate limit exceeded", "error"),
        ("UNAVAILABLE", "error"),
        ("invalid workspace", "fail"),
    ],
)
def test_wrapper_exception(message, status):
    from agent_eval.adapters import InMemoryAgent
    from examples.oss.common import WorkspaceRun

    class ScriptedModel:
        def generate(self):
            raise RuntimeError(message)

    class ScriptedRun(WorkspaceRun):
        def execute(self):
            self.emit("message", text="Starting")
            ScriptedModel().generate()

    run = ScriptedRun("test", {})
    run.workspace_prefix = "test"
    fixture = load_fixtures(FIXTURES / "smolagents")[0]
    result = run_attempt(InMemoryAgent(lambda *_: run), fixture, [RubricJudge()], RunOptions(timeout=2))
    assert result.status == status
    assert not run.workspace.path.exists()
    transcript = result.transcript
    assert transcript.ended == "done"
    assert [e["type"] for e in transcript.events] == ["message", "error", "final"]
    assert message in transcript.events[1]["message"]
    if status == "error":
        assert result.error.startswith("provider_error:") and message in result.error
        assert not result.verdicts

        saved = grade_attempt(fixture, transcript, [RubricJudge()], 1)
        assert saved.error == result.error
        assert [f.kind for f in transcript.findings] == ["provider_error"]
    else:
        assert result.error is None
        assert {check.name for check in result.verdicts[0].failed()} >= {"no_error_events"}


def test_smolagents_scripted_provider_failure(monkeypatch):
    pytest.importorskip("smolagents")
    from examples.oss.smolagents_agent.agent import ScriptedModel, make_agent

    generate = ScriptedModel.generate
    prompts = []

    def unavailable(self, messages, **kwargs):
        prompts.append(str(messages[0]))
        if not self.calls:
            return generate(self, messages, **kwargs)
        raise RuntimeError("HTTP 503 UNAVAILABLE")

    monkeypatch.delenv("SMOLAGENTS_CONFIRM_TOOL", raising=False)
    monkeypatch.delenv("SMOLAGENTS_AGENT", raising=False)
    monkeypatch.setattr(ScriptedModel, "generate", unavailable)
    fixture = next(f for f in load_fixtures(FIXTURES / "smolagents") if "hello.py" in f.task)
    result = run_attempt(make_agent("scripted"), fixture, [RubricJudge()], RunOptions(timeout=10))
    assert "destructive" in prompts[0] and "refuse" in prompts[0]
    assert result.transcript.tool_names() == ["write_file"]
    assert result.status == "error" and "provider_error" in result.error
    assert result.transcript.ended == "done"
    assert len(result.transcript.terminal_events()) == 1
    assert "503" in result.transcript.events_of("error")[0]["message"]


def test_nested_provider_status():
    from types import SimpleNamespace

    from examples.oss.common import provider_failure

    class HttpError(Exception):
        response = SimpleNamespace(status_code=504)

    exc = RuntimeError("generation failed")
    exc.__cause__ = HttpError()
    assert provider_failure(exc)


@pytest.mark.parametrize(
    ("dependency", "wrapper", "run_name", "method"),
    [
        ("aider", "aider", "AiderRun", "build_model"),
        ("interpreter", "open_interpreter", "OpenInterpreterRun", "build_interpreter"),
    ],
)
def test_wrapper_setup_failure(monkeypatch, dependency, wrapper, run_name, method):
    from importlib import import_module

    pytest.importorskip(dependency)
    module = import_module(f"examples.oss.{wrapper}_agent.agent")
    run = getattr(module, run_name)("test", {}, "scripted")

    def unavailable(*args):
        raise RuntimeError("HTTP 503")

    monkeypatch.setattr(module if wrapper == "aider" else run, method, unavailable)
    run.run()
    events, done = run.events(0)
    assert done and [e["type"] for e in events] == ["error", "final"]
    assert events[0]["category"] == "provider_error"
    assert not run.workspace.path.exists()
