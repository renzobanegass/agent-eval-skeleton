import io
import json
import os
import runpy
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from agent_eval.trace_import import map_spans, otel_spans
from examples.coding_agents.codex import codex_otel

ROOT = Path(__file__).resolve().parents[1] / "examples" / "coding_agents"
SAMPLE = (ROOT / "codex" / "codex-sample.jsonl").read_text()


def test_codex_sample_and_export(monkeypatch, capsys):
    process = MagicMock(stdout=io.StringIO(SAMPLE))
    process.wait.return_value = 17
    popen = MagicMock()
    popen.return_value.__enter__.return_value = process
    post = MagicMock()
    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(codex_otel.urllib.request, "urlopen", post)
    endpoint = "http://127.0.0.1:1234/v1/traces"
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", endpoint)
    assert codex_otel.main(["task"]) == 17
    assert popen.call_args.args[0] == ["codex", "exec", "--json", "task"]
    assert popen.call_args.kwargs["stdin"] == subprocess.DEVNULL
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
    launch = MagicMock()
    monkeypatch.setattr(os, "execvp", launch)
    runpy.run_path(str(ROOT / "claude_code" / "run.py"), run_name="__main__")
    args = launch.call_args.args[1]
    assert args[2] == task and args[args.index("--setting-sources") + 1] == "project"
    assert os.environ["ENABLE_TOOL_SEARCH"] == "false"
    mcp = json.loads(args[args.index("--mcp-config") + 1])["mcpServers"]["user"]
    assert "--no-elicitation" in mcp["args"]
    assert ("proceed only" in args[-1]) == (confirm == "1")
    monkeypatch.setitem(sys.modules, "codex_otel", codex_otel)
    args = runpy.run_path(str(ROOT / "codex" / "run.py"))["arguments"](task)
    assert args[-1] == task and "--ignore-user-config" in args
    assert 'mcp_servers.user.default_tools_approval_mode="approve"' in args
    assert any("AGENT_EVAL_MCP_CONFIG" in arg for arg in args)
    assert ("proceed only" in str(args)) == (confirm == "1")
