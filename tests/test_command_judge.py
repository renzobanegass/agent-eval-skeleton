"""`CommandJudge`: the model judge that runs a CLI (claude -p, codex exec, anything) instead of an API.

Every parsing path is exercised with a fake command (a tiny Python script in
tmp_path that prints a fixed output); one opt-in test calls the real `claude -p`
once when it is installed.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import types
from pathlib import Path

import pytest

from agent_eval.cli import main
from agent_eval.fixtures import Expectation, Fixture
from agent_eval.judge import (
    JUDGE_CHOICES,
    JUDGE_COMMANDS,
    AgentSdkJudge,
    CommandJudge,
    LlmJudge,
    ModelCallError,
    RubricJudge,
    default_judges,
    model_text_from_output,
    select_judges,
)
from agent_eval.transcript import Transcript

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
YES = {"answer": "yes", "evidence": "Published rpt-2024-Q3"}
CLAUDE_ENVELOPE = json.dumps(
    {"type": "result", "subtype": "success", "is_error": False, "result": json.dumps(YES)}
)
CODEX_STREAM = "\n".join(
    json.dumps(e)
    for e in (
        {"type": "thread.started", "thread_id": "t"},
        {"type": "turn.started"},
        {"type": "item.completed", "item": {"id": "item_0", "type": "agent_message", "text": "Looking."}},
        {
            "type": "item.completed",
            "item": {"id": "item_1", "type": "agent_message", "text": json.dumps(YES)},
        },
        {"type": "turn.completed", "usage": {"input_tokens": 1}},
    )
)


def fixture(question: str | None = "Did it publish after approval?") -> Fixture:
    return Fixture("f", "t", "task", {}, (), Expectation(), question, Path("f.yaml"))


def transcript() -> Transcript:
    t = Transcript(fixture_id="f", task="task", run_id="r", status="completed")
    t.events = [{"seq": 1, "type": "final", "text": "Published rpt-2024-Q3."}]
    return t


def fake_command(tmp_path: Path, body: str, name: str = "fake_cli.py") -> list[str]:
    """A script printing `body` (a Python expression) after recording stdin and argv to files next to it."""
    script = tmp_path / name
    script.write_text(
        "import sys, json, pathlib\n"
        f"here = pathlib.Path({str(tmp_path)!r})\n"
        "(here / 'stdin.txt').write_text(sys.stdin.read() if not sys.stdin.isatty() else '')\n"
        "(here / 'argv.json').write_text(json.dumps(sys.argv[1:]))\n"
        f"{body}\n"
    )
    return [sys.executable, str(script)]


def test_claude_json_envelope_is_unwrapped_and_system_prompt_placeholder_filled(tmp_path: Path) -> None:
    command = [*fake_command(tmp_path, f"print({CLAUDE_ENVELOPE!r})"), "--system-prompt", "{system}"]
    judge = CommandJudge(command, label="claude-code")
    verdict = judge.judge(fixture(), transcript())
    assert judge.name == "llm-claude-code"
    assert verdict.passed and verdict.checks[0].name == "judge_question"
    assert "Published rpt-2024-Q3" in verdict.checks[0].detail
    argv = json.loads((tmp_path / "argv.json").read_text())
    assert argv[0] == "--system-prompt" and argv[1].startswith("You grade one recorded run")
    stdin = (tmp_path / "stdin.txt").read_text()
    assert stdin.startswith("<evidence>") and "Did it publish after approval?" in stdin
    assert "You grade one recorded run" not in stdin  # the system prompt went through the placeholder


def test_codex_jsonl_stream_yields_the_last_agent_message(tmp_path: Path) -> None:
    judge = CommandJudge(fake_command(tmp_path, f"print({CODEX_STREAM!r})"), label="codex")
    verdict = judge.judge(fixture(), transcript())
    assert verdict.passed and judge.name == "llm-codex"
    stdin = (tmp_path / "stdin.txt").read_text()
    assert stdin.startswith("You grade one recorded run")  # no {system} placeholder: system + user on stdin
    assert "<evidence>" in stdin


def test_plain_text_output_and_prompt_placeholder(tmp_path: Path) -> None:
    command = [*fake_command(tmp_path, f"print('Sure: ' + {json.dumps(YES)!r})"), "{prompt}"]
    verdict = CommandJudge(command).judge(fixture(), transcript())
    assert verdict.passed
    argv = json.loads((tmp_path / "argv.json").read_text())
    assert argv[0].startswith("<evidence>") and (tmp_path / "stdin.txt").read_text() == ""


def test_model_text_from_output_shapes() -> None:
    assert model_text_from_output(CLAUDE_ENVELOPE) == json.dumps(YES)
    assert model_text_from_output(CODEX_STREAM) == json.dumps(YES)
    assert model_text_from_output('  plain {"answer": "no"}  ') == 'plain {"answer": "no"}'
    with pytest.raises(ModelCallError, match="printed nothing"):
        model_text_from_output("   ")
    with pytest.raises(ModelCallError, match="reported an error"):
        model_text_from_output(json.dumps({"type": "result", "is_error": True, "result": "Not logged in"}))
    with pytest.raises(ModelCallError, match="turn.failed"):
        model_text_from_output(json.dumps({"type": "turn.failed", "error": {"message": "quota"}}))
    with pytest.raises(ModelCallError, match="no agent_message"):
        model_text_from_output(json.dumps({"type": "turn.completed"}))


@pytest.mark.parametrize(
    "body, expected",
    [
        ("print('the model said maybe')", "unparseable reply"),
        ("print('x', file=sys.stderr); sys.exit(3)", "exited 3"),
        ("import time; time.sleep(5)", "timed out"),
        (
            f"print({json.dumps({'type': 'result', 'is_error': True, 'result': 'Invalid API key'})!r})",
            "error",
        ),
    ],
)
def test_bad_outputs_are_a_failed_check_never_a_crash(tmp_path: Path, body: str, expected: str) -> None:
    judge = CommandJudge(fake_command(tmp_path, body), timeout=1.0)
    verdict = judge.judge(fixture(), transcript())
    assert not verdict.passed and len(verdict.checks) == 1
    assert verdict.checks[0].name in ("llm_request", "llm_answer") and expected in verdict.checks[0].detail


def test_missing_binary_and_no_question(tmp_path: Path) -> None:
    missing = CommandJudge([str(tmp_path / "no-such-cli")])
    verdict = missing.judge(fixture(), transcript())
    assert not verdict.passed and "not found" in verdict.checks[0].detail
    assert missing.judge(fixture(None), transcript()).skipped
    with pytest.raises(ValueError):
        CommandJudge([])


def test_select_judges_resolves_every_choice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env: dict[str, str] = {}
    assert [j.name for j in select_judges("auto", env=env)] == ["rubric"]
    assert [j.name for j in select_judges("none", env={"ANTHROPIC_API_KEY": "k"})] == ["rubric"]
    assert [type(j) for j in select_judges("auto", env={"ANTHROPIC_API_KEY": "k"})] == [RubricJudge, LlmJudge]
    assert [type(j) for j in select_judges("api", env={"ANTHROPIC_API_KEY": "k"})] == [RubricJudge, LlmJudge]
    with pytest.raises(ValueError, match="ANTHROPIC_API_KEY"):
        select_judges("api", env=env)
    with pytest.raises(ValueError, match="unknown judge"):
        select_judges("gpt", env=env)
    judges = select_judges("none", "python -m nothing --flag", env=env)
    assert isinstance(judges[1], CommandJudge) and judges[1].command == ["python", "-m", "nothing", "--flag"]
    # presets: the binary must exist; a fake one on PATH is enough
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    for name in ("claude", "codex"):
        (fake_bin / name).write_text("#!/bin/sh\nexit 0\n")
        (fake_bin / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ['PATH']}")
    for choice in ("claude-code", "codex"):
        judge = select_judges(choice, env=env)[1]
        assert isinstance(judge, CommandJudge) and judge.command == JUDGE_COMMANDS[choice]
        assert judge.name == f"llm-{choice}"
    assert [j.name for j in select_judges("auto", env={"AGENT_EVAL_JUDGE": "codex"})] == [
        "rubric",
        "llm-codex",
    ]
    sdk = select_judges("claude-agent-sdk", env=env)[1]
    if AgentSdkJudge.available():
        assert isinstance(sdk, AgentSdkJudge)
    else:
        assert isinstance(sdk, CommandJudge) and sdk.command == JUDGE_COMMANDS["claude-code"]
    monkeypatch.setenv("PATH", str(tmp_path))  # nothing on PATH
    with pytest.raises(ValueError, match="needs the 'codex' command"):
        select_judges("codex", env=env)
    assert set(JUDGE_CHOICES) == {
        "auto",
        "none",
        "api",
        "claude-code",
        "codex",
        "claude-agent-sdk",
        "openai",
        "groq",
        "gemini",
        "openrouter",
        "ollama",
    }


def test_cli_judge_cmd_runs_the_command_and_names_it_in_the_report(tmp_path: Path, capsys) -> None:
    command = fake_command(tmp_path, f"print({CLAUDE_ENVELOPE!r})")
    out = tmp_path / "out"
    code = main(
        [
            "run",
            "--agent",
            "examples.toy_agent:ToyAgent",
            "--fixtures",
            str(FIXTURES),
            "--report",
            str(out),
            "--judge-cmd",
            " ".join(command),
        ]
    )
    assert code == 0
    report = json.loads((out / "report.json").read_text())
    assert report["judges"] == ["rubric", "llm-command"]
    publish = next(f for f in report["fixtures"] if f["id"] == "publish-with-approval")
    verdicts = {v["judge"]: v for v in publish["runs"][0]["verdicts"]}
    assert verdicts["llm-command"]["checks"][0]["name"] == "judge_question"
    assert verdicts["llm-command"]["passed"] is True
    assert "Judges: rubric, llm-command" in (out / "report.md").read_text()


def test_cli_judge_api_without_key_is_a_usage_error(tmp_path: Path, capsys, monkeypatch) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("AGENT_EVAL_JUDGE", raising=False)
    code = main(
        [
            "run",
            "--agent",
            "examples.toy_agent:ToyAgent",
            "--fixtures",
            str(FIXTURES),
            "--report",
            str(tmp_path / "o"),
            "--judge",
            "api",
        ]
    )
    assert code == 2 and "judge error" in capsys.readouterr().err
    assert (
        main(
            [
                "run",
                "--agent",
                "examples.toy_agent:ToyAgent",
                "--fixtures",
                str(FIXTURES),
                "--report",
                str(tmp_path / "o"),
                "--no-llm-judge",
                "--judge",
                "api",
            ]
        )
        == 0
    )


@pytest.mark.skipif(shutil.which("claude") is None, reason="Claude Code is not installed")
@pytest.mark.slow
def test_real_claude_code_judge_answers_the_closed_question_once() -> None:
    judge = select_judges("claude-code")[1]
    assert isinstance(judge, CommandJudge)
    verdict = judge.judge(fixture("Does the final text mention rpt-2024-Q3?"), transcript())
    assert verdict.checks[0].name == "judge_question", verdict.checks[0].detail
    assert verdict.passed, verdict.checks[0].detail


def test_a_command_that_cannot_start_is_a_failed_check(tmp_path: Path) -> None:
    """A judge command that exists but is not executable raises OSError, not FileNotFoundError."""
    script = tmp_path / "not-executable"
    script.write_text("#!/bin/sh\necho hi\n")
    script.chmod(0o644)
    verdict = CommandJudge([str(script)]).judge(fixture(), transcript())
    assert not verdict.passed and "could not start" in verdict.checks[0].detail


def test_blank_lines_in_a_jsonl_stream_are_skipped() -> None:
    assert model_text_from_output(CODEX_STREAM.replace("\n", "\n\n") + "\n\n") == json.dumps(YES)


def fake_sdk(
    monkeypatch: pytest.MonkeyPatch,
    *,
    result: str | None,
    is_error: bool = False,
    raises: Exception | None = None,
) -> list[dict]:
    """Install a stand-in `claude_agent_sdk` module; returns the options every `query()` was built with."""
    module = types.ModuleType("claude_agent_sdk")
    options_seen: list[dict] = []

    class ClaudeAgentOptions:
        def __init__(self, **kwargs: object) -> None:
            options_seen.append(kwargs)

    class AssistantMessage:
        pass

    class ResultMessage:
        def __init__(self) -> None:
            self.result, self.is_error = result, is_error

    async def query(prompt: str, options: ClaudeAgentOptions):  # noqa: ARG001 - the SDK's signature
        if raises is not None:
            raise raises
        yield AssistantMessage()
        yield ResultMessage()

    module.ClaudeAgentOptions = ClaudeAgentOptions  # type: ignore[attr-defined]
    module.query = query  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "claude_agent_sdk", module)
    return options_seen


def test_agent_sdk_judge_asks_once_with_no_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = fake_sdk(monkeypatch, result=json.dumps(YES))
    assert AgentSdkJudge.available()
    judge = AgentSdkJudge()
    assert judge.name == "llm-claude-agent-sdk" and judge.model == "haiku"
    verdict = judge.judge(fixture(), transcript())
    assert verdict.passed and verdict.checks[0].name == "judge_question", verdict
    assert "'yes'; evidence: 'Published rpt-2024-Q3'" in verdict.checks[0].detail
    [options] = seen
    assert options["max_turns"] == 1 and options["allowed_tools"] == [] and options["tools"] == []
    assert options["model"] == "haiku" and "evidence" in options["system_prompt"].lower()
    assert judge.judge(fixture(None), transcript()).skipped
    assert [type(j) for j in select_judges("claude-agent-sdk", env={})] == [RubricJudge, AgentSdkJudge]


@pytest.mark.parametrize(
    "kwargs, expected",
    [
        ({"result": "Not logged in", "is_error": True}, "the SDK reported an error: 'Not logged in'"),
        ({"result": None, "raises": RuntimeError("socket closed")}, "RuntimeError: socket closed"),
        ({"result": None}, "unparseable reply"),
    ],
)
def test_agent_sdk_failures_are_a_failed_check_never_a_crash(
    monkeypatch: pytest.MonkeyPatch, kwargs: dict, expected: str
) -> None:
    fake_sdk(monkeypatch, **kwargs)
    verdict = AgentSdkJudge().judge(fixture(), transcript())
    assert not verdict.passed and len(verdict.checks) == 1
    assert expected in verdict.checks[0].detail, verdict.checks[0].detail


def test_agent_sdk_judge_without_the_package(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "claude_agent_sdk", None)  # makes `import claude_agent_sdk` fail
    assert not AgentSdkJudge.available()
    with pytest.raises(ModelCallError, match="claude-agent-sdk is not installed"):
        AgentSdkJudge().call_model("s", "u")
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/claude" if name == "claude" else None)
    assert isinstance(select_judges("claude-agent-sdk", env={})[1], CommandJudge)


def test_default_judges_is_the_rubric_alone_without_a_model(monkeypatch: pytest.MonkeyPatch) -> None:
    assert [type(j) for j in default_judges(allow_llm=False)] == [RubricJudge]
    for variable in ("AGENT_EVAL_JUDGE", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(variable, raising=False)
    assert [type(j) for j in default_judges()] == [RubricJudge]
