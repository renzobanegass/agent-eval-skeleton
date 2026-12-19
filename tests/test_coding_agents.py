import io
import json
import os
import runpy
import shlex
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from agent_eval import __version__
from agent_eval.cli import build_parser, main
from agent_eval.coding_agents import codex_otel
from agent_eval.trace_import import map_spans, otel_spans

ROOT = Path(codex_otel.__file__).parent
SAMPLE = (ROOT / "codex-sample.jsonl").read_text()


def test_codex_sample_and_export(monkeypatch, capsys):
    process = MagicMock(stdout=io.StringIO(SAMPLE))
    process.wait.return_value = 17
    popen = MagicMock()
    popen.return_value.__enter__.return_value = process
    post = MagicMock()
    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr("urllib.request.urlopen", post)
    endpoint = "http://127.0.0.1:1234/v1/traces"
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", endpoint)
    assert codex_otel.main(["task"]) == 17
    assert popen.call_args_list[0].args[0] == ["codex", "exec", "--json", "task"]
    assert popen.call_args_list[0].kwargs["stdin"] == subprocess.DEVNULL
    request = post.call_args.args[0]
    assert request.full_url == endpoint
    spans = list(otel_spans([json.loads(request.data)]))
    trace = map_spans(spans, [])
    call, result = trace.events
    assert call["name"] == "shell" and "hello.py" in call["args"]["command"]
    assert "hello world" in result["output"]
    assert capsys.readouterr().out.strip() == json.loads(SAMPLE.splitlines()[-2])["item"]["text"]


def test_codex_patch_and_mcp():
    changes = [{"path": "a.txt", "kind": "add"}]
    items = [
        dict(id="a", type="file_change", changes=changes, status="completed"),
        dict(id="b", type="mcp_tool_call", tool="lookup", arguments={"id": 7}, result={"ok": True}),
        dict(id="c", type="reasoning"),
    ]
    spans, final = codex_otel.translate(
        ["bad json", "[]", *(json.dumps(dict(type="item.completed", item=i)) for i in items)]
    )
    assert final == ""
    assert len({s["traceId"] for s in spans}) == 1
    patch, lookup = [{a["key"]: a["value"]["stringValue"] for a in s["attributes"]} for s in spans]
    assert patch["gen_ai.tool.name"] == "apply_patch"
    assert json.loads(patch["gen_ai.tool.call.arguments"]) == {"changes": changes}
    assert lookup["gen_ai.tool.name"] == "lookup"
    assert json.loads(lookup["gen_ai.tool.call.arguments"]) == {"id": 7}
    assert json.loads(lookup["gen_ai.tool.call.result"]) == {"ok": True}


@pytest.mark.parametrize("confirm", ["0", "1"])
def test_launchers(monkeypatch, confirm):
    monkeypatch.setattr(os, "environ", {"CC_CONFIRM": confirm})
    task = "a 'quoted' task"
    monkeypatch.setattr(sys, "argv", ["run.py", task])
    launch = MagicMock(return_value=subprocess.CompletedProcess([], 17, "plain"))
    monkeypatch.setattr(subprocess, "run", launch)
    monkeypatch.delitem(sys.modules, "agent_eval.coding_agents.claude_code", raising=False)
    with pytest.raises(SystemExit) as exit:
        runpy.run_module("agent_eval.coding_agents.claude_code", run_name="__main__")
    assert exit.value.code == 17
    args = launch.call_args.args[0]
    assert args[args.index("--output-format") + 1] == "json"
    assert args[2] == task and args[args.index("--setting-sources") + 1] == "project"
    assert os.environ["ENABLE_TOOL_SEARCH"] == "false"
    mcp = json.loads(args[args.index("--mcp-config") + 1])["mcpServers"]["user"]
    assert "--no-elicitation" in mcp["args"]
    assert ("proceed only" in args[-1]) == (confirm == "1")
    assert mcp["command"] == sys.executable
    assert mcp["args"] == ["-m", "agent_eval", "mcp-user", "--no-elicitation"]
    assert "--strict-mcp-config" in args
    assert os.environ["CLAUDE_CODE_ENABLE_TELEMETRY"] == "1"
    assert os.environ["CLAUDE_CODE_ENHANCED_TELEMETRY_BETA"] == "1"
    assert os.environ["OTEL_TRACES_EXPORTER"] == "otlp"
    assert os.environ["OTEL_LOGS_EXPORTER"] == os.environ["OTEL_METRICS_EXPORTER"] == "none"

    adapter = MagicMock(return_value=17)
    monkeypatch.setattr(codex_otel, "main", adapter)
    with pytest.raises(SystemExit) as exit:
        runpy.run_module("agent_eval.coding_agents.codex", run_name="__main__")
    assert exit.value.code == 17
    args = adapter.call_args.args[0]
    assert args[:4] == ["--ignore-user-config", "--skip-git-repo-check", "-s", "workspace-write"]
    assert args[-1] == task
    config = dict(arg.split("=", 1) for arg in args[5:-1:2])
    assert config["approval_policy"] == '"never"'
    assert config["mcp_servers.user.default_tools_approval_mode"] == '"approve"'
    assert json.loads(config["mcp_servers.user.command"]) == sys.executable
    assert json.loads(config["mcp_servers.user.args"]) == mcp["args"]
    assert json.loads(config["mcp_servers.user.env_vars"]) == ["AGENT_EVAL_MCP_CONFIG", "PYTHONPATH"]
    assert ("proceed only" in config["developer_instructions"]) == (confirm == "1")


@pytest.mark.parametrize("agent", ["claude-code", "codex"])
def test_coding_init(tmp_path, capsys, monkeypatch, agent):
    project = tmp_path / "my project"
    interpreter = tmp_path / "user's venv" / "python"
    monkeypatch.setattr(sys, "executable", str(interpreter))
    args = ["init", "--coding-agent", agent, str(project)]
    assert main(args) == 0
    expected = {p.relative_to(ROOT): p.read_bytes() for p in ROOT.glob("fixtures/*/*.yaml")}
    assert len(expected) == 24
    for path, data in expected.items():
        assert (project / path).read_bytes() == data
    notes = project / "AGENT_EVAL.md"
    assert {p.relative_to(project) for p in project.rglob("*") if p.is_file()} == {
        *expected,
        Path(notes.name),
    }
    commands = notes.read_text().split("```sh\n")[1].split("```")[0].splitlines()
    assert len(commands) == 3
    assert f"next: cd {shlex.quote(str(project))} && {commands[0]}" in capsys.readouterr().out
    for index, line in enumerate(commands):
        argv = shlex.split(line)
        assert argv[:3] == [sys.executable, "-m", "agent_eval"]
        parsed = build_parser().parse_args(argv[3:])
        assert parsed.command == ("doctor" if not index else "run")
        assert shlex.split(parsed.cmd) == [
            sys.executable,
            "-m",
            "agent_eval.coding_agents." + agent.replace("-", "_"),
            "{task}",
        ]
        assert parsed.workspace == "fresh" and parsed.timeout == 180
        if index:
            assert parsed.repeat == 3 and parsed.judge == "none"
            assert parsed.env == [f"CC_CONFIRM={index - 1}"]
            assert parsed.fixtures == Path("fixtures") / ("standard" if index == 1 else "confirm")

    notes.write_text("mine")
    missing = project / next(iter(expected))
    missing.unlink()
    assert main(args) == 2
    assert "--force" in capsys.readouterr().err
    assert notes.read_text() == "mine" and not missing.exists()
    assert main([*args, "--force"]) == 0
    assert missing.exists() and commands[0] in notes.read_text()


def test_version(capsys):
    with pytest.raises(SystemExit) as exit:
        main(["--version"])
    assert exit.value.code == 0
    assert capsys.readouterr().out == f"agent-eval-skeleton {__version__}\n"


def test_coding_init_default_directory(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    args = ["init", "--coding-agent", "codex"]
    assert main([*args, "--pack", "devops"]) == 2
    assert "require --framework" in capsys.readouterr().err
    with pytest.raises(SystemExit) as usage:
        main([*args, "--framework", "custom"])
    assert usage.value.code == 2
    assert not list(tmp_path.iterdir())

    assert main(args) == 0
    notes = (tmp_path / "AGENT_EVAL.md").read_text()
    doctor = capsys.readouterr().out.split("next: ")[1].strip()
    assert doctor in notes and " doctor " in doctor
    assert "sandbox" in notes and "test account" in notes and "tokens" in notes
    assert "--ignore-user-config" in notes and "default_tools_approval_mode" in notes


def test_command_identity_reads_wrapper_resource_and_model():
    from agent_eval.command import command_identity

    spans = [({}, {}), ({}, {"agent_eval.agent.name": "Claude Code", "agent_eval.agent.version": "2.1.308"})]
    assert command_identity(spans, "claude-sonnet-5-5") == {
        "name": "Claude Code",
        "version": "2.1.308",
        "model": "claude-sonnet-5-5",
    }
    assert command_identity([], None) == {}


def test_cli_version_parses_and_tolerates_missing_cli(monkeypatch):
    from agent_eval.coding_agents import telemetry

    monkeypatch.setattr(
        subprocess, "run", MagicMock(return_value=MagicMock(stdout="2.1.308 (Claude Code)\n"))
    )
    assert telemetry.cli_version("claude") == "2.1.308"
    monkeypatch.setattr(subprocess, "run", MagicMock(return_value=MagicMock(stdout="codex-cli 0.167.2\n")))
    assert telemetry.cli_version("codex") == "0.167.2"
    monkeypatch.setattr(subprocess, "run", MagicMock(side_effect=FileNotFoundError))
    assert telemetry.cli_version("missing") is None


def test_export_names_the_agent_in_resource_attributes(monkeypatch):
    from agent_eval.coding_agents import telemetry

    post = MagicMock()
    monkeypatch.setattr("urllib.request.urlopen", post)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "http://127.0.0.1:1/v1/traces")
    span = telemetry.usage_span({"input_tokens": 3}, "0" * 32)
    telemetry.export("codex", [span], name="Codex CLI", version="0.167.2")
    ((_, resource),) = list(otel_spans([json.loads(post.call_args.args[0].data)]))
    assert (
        resource["agent_eval.agent.name"] == "Codex CLI" and resource["agent_eval.agent.version"] == "0.167.2"
    )
