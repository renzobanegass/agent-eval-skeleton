"""The open-source agent wrappers pass their own fixtures on their scripted models.

Each wrapper needs its framework, which CI does not install (they do not coexist in one
environment); every test skips unless the framework is importable. Run them from the
per-agent virtualenvs described in examples/oss/README.md.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from agent_eval import load_fixtures, run_suite
from agent_eval.doctor import run_doctor
from agent_eval.judge import RubricJudge
from agent_eval.runner import RunOptions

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
