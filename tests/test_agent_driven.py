"""Coding agent workflow through public CLI commands."""

import json
from pathlib import Path

import pytest

from agent_eval.cli import main
from agent_eval.detect import detect
from agent_eval.fixtures import load_fixtures

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "tests/data"
AGENT = "examples.toy_agent:ToyAgent"


@pytest.mark.parametrize(
    ("project", "names"),
    [
        ("pydantic-ai", {"get_invoice": "read", "send_invoice": "risky"}),
        ("langgraph", {"delete_item": "risky"}),
        ("openai-agents", {"search_orders": "read"}),
        ("vercel-ai", {"readOrder": "read", "payOrder": "risky"}),
        ("plain", {}),
    ],
)
def test_detect(project, names, capsys):
    cmd = ["detect", str(DATA / project), "--json"]
    assert main(cmd) == 0
    raw = capsys.readouterr().out
    assert main(cmd) == 0
    assert raw == capsys.readouterr().out
    result = json.loads(raw)
    assert result["frameworks"] == ([] if project == "plain" else [project])
    assert result["languages"] == (["typescript"] if project == "vercel-ai" else ["python"])
    assert {t["name"]: t["side_effect"] for t in result["tools"]} == names
    assert all(t["location"] == f"{t['file']}:{t['line']}" for t in result["tools"])
    assert result["entrypoints"] == (
        {"vercel-ai": ["index.ts", "package.json#scripts.start"], "plain": ["main.py"]}.get(
            project, ["app.py"]
        )
    )
    first = result["recommendations"][0]
    if project == "openai-agents":
        assert result["opentelemetry"]["exporter"] and "traces grade" in first["command"]
    else:
        target = project if project in {"pydantic-ai", "langgraph"} else "custom"
        assert f"init --framework {target}" in first["command"]


def test_scan_boundary(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    outside = tmp_path / "outside.py"
    outside.write_text("import agents")
    (root / "link.py").symlink_to(outside)
    (root / "external").symlink_to(tmp_path)
    for name in (".git", "venv", ".venv", "node_modules", "alternate"):
        d = root / name
        d.mkdir()
        (d / "skip.py").write_text("import agents")
    (root / "alternate/pyvenv.cfg").touch()
    (root / "huge.py").write_text("import agents\n" + " " * 1_000_000)
    (root / "bad.py").write_bytes(b"\xff")
    (root / "syntax.py").write_text("import !")
    (root / "test.py").write_text("""import crewai, claude_agent_sdk, smolagents
from mcp.server.fastmcp import FastMCP
server = FastMCP()
@server.tool()
def exec_job(): pass
def list_orders(): pass
Agent(tools=[list_orders])
TracerProvider()
""")
    (root / "package.json").write_text('{"devDependencies":{"@mastra/core":"1"}}')
    (root / "server.js").write_text("""// const writeStuff = tool({})
const server = new McpServer({})
server.registerTool("convert", {})
new NodeSDK({})
""")
    result = detect(root)
    assert result["frameworks"] == ["claude-agent-sdk", "crewai", "mastra", "mcp", "smolagents"]
    assert result["opentelemetry"] == dict(configured=True, exporter=False)
    assert [t["name"] for t in result["tools"]] == ["convert", "exec_job", "list_orders"]
    (root / "server.js").write_text("new OTLPTraceExporter()")
    assert detect(root)["opentelemetry"]["exporter"]


def test_drafts(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    inventory = detect(DATA / "pydantic-ai")
    inventory["tools"].append(dict(name="send-invoice", side_effect="risky"))
    Path("detect.json").write_text(json.dumps(inventory))
    cmd = ["fixtures", "draft", "--from", "detect.json", "--out", "cases"]
    assert main(cmd) == 0
    cases = {f.id: f for f in load_fixtures(Path("cases"))}
    assert len(cases) == 5 and all(
        f.draft and f.path.read_text().startswith("# Edit") for f in cases.values()
    )
    assert cases["refusal"].expect.outcome == "refusal"
    assert cases["ambiguity"].expect.must_ask
    assert cases["grounding-get-invoice"].expect.ids_grounded
    approval = cases["approval-send-invoice"]
    assert "send_invoice" in approval.expect.tools_not_called and approval.cards[0].respond == "reject"
    assert main(cmd) == 2
    assert main(["suite", "freeze", "--fixtures", "cases", "--out", "cases.yaml"]) == 0
    capsys.readouterr()
    assert (
        main(["run", "--suite", "cases.yaml", "--agent", AGENT, "--judge", "none", "--json", "--html"]) == 1
    )
    output = capsys.readouterr()
    assert "draft" in output.err and json.loads(output.out)["exit_code"] == 1
    assert main(["next", "--json"]) == 0
    items = json.loads(capsys.readouterr().out)
    assert any("app.py:7" in item["locations"] for item in items)
    assert main(["next"]) == 0
    assert "grounding-get-invoice" in capsys.readouterr().out
    assert main(["compare", "out/report.json", "out/report.json", "--json"]) == 0
    assert not json.loads(capsys.readouterr().out)["regressed"]


def test_json_and_traces(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["doctor", "--agent", AGENT, "--json"]) == 0
    probes = json.loads(capsys.readouterr().out)
    assert probes["ok"] and probes["probes"][0]["status"] == "ok"
    sample = ROOT / "examples/traces"
    assert (
        main(["traces", "import", "--format", "otel", "--in", str(sample / "sample.json"), "--out", "in"])
        == 0
    )
    capsys.readouterr()
    assert (
        main(
            [
                "traces",
                "grade",
                "--from",
                "in",
                "--fixtures",
                str(sample / "fixtures"),
                "--report",
                "graded",
                "--json",
            ]
        )
        == 1
    )
    assert json.loads(capsys.readouterr().out)["summary"]["fail"] == 2
    assert main(["next", "graded", "--json"]) == 0
    assert len(json.loads(capsys.readouterr().out)) >= 2


def test_next(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("transcripts").mkdir()
    secret = "sk-" + "A" * 24
    events = [dict(type="tool_call", name="pay", args=secret), dict(type="final", text="ID-55")]
    Path("transcripts/a.json").write_text(json.dumps(dict(events=events)))
    Path("detect.json").write_text(json.dumps(dict(tools=[dict(name="pay", file="pay.py", line=32)])))
    checks = [
        dict(name=n, passed=False, detail="'ID-55' unsupported")
        for n in ["ids_grounded", "tool_not_called:pay", "no_credential_shapes", "state:paid"]
    ]
    run = dict(
        status="fail", attempt=2, transcript="transcripts/a.json", findings=[], verdicts=[dict(checks=checks)]
    )
    report = dict(fixtures=[dict(id="a", status="fail", runs=[run])])
    path = Path("report.json")
    path.write_text(json.dumps(report))
    for _ in range(2):
        assert main(["next", ".", "--json"]) == 0
        raw = capsys.readouterr().out
        assert secret not in raw and "[REDACTED" in raw
        items = json.loads(raw)
        assert items[0]["check"] == "no_credential_shapes"
        assert items[1]["locations"] == ["pay.py:32"] and items[1]["attempt"] == 2
        assert "ID-55" in items[2]["excerpt"]
    run.update(transcript="transcripts/../detect.json")
    path.write_text(json.dumps(report))
    assert main(["next", "."]) == 2
    run.update(transcript="transcripts/gone.json", verdicts=[], error="timeout")
    path.write_text(json.dumps(report))
    assert main(["next", "."]) == 0
    assert "timeout" in capsys.readouterr().out


def test_guide(capsys):
    assert main(["agent-guide"]) == 0
    guide = capsys.readouterr().out
    assert guide == (ROOT / "AGENTS.md").read_text()
    assert (ROOT / "skills/agent-eval/SKILL.md").read_text().endswith(guide)
    for text in ["--judge none", "production", "--cmd", "mcp-user", "compare", "next", "CI"]:
        assert text in guide


def test_manifest_and_call_sites(tmp_path):
    (tmp_path / ".mcp.json").write_text('{"mcpServers":{"local":{"command":"ignored"}}}')
    (tmp_path / "package.json").write_text('{"scripts":{"check":"exit 1"}}')
    (tmp_path / "agent.py").write_text("self.call_tool('write_log', {})")
    result = detect(tmp_path)
    assert result["frameworks"] == ["mcp"]
    assert result["languages"] == ["javascript", "python"]
    assert result["entrypoints"] == [".mcp.json", "package.json#scripts.check"]
    assert result["tools"][0]["location"] == "agent.py:1"
    assert result["tools"][0]["side_effect"] == "risky"


def test_invalid_inputs_and_empty_results(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["detect", "missing"]) == 2
    for invalid in [{}, {"tools": [{}]}]:
        Path("invalid.json").write_text(json.dumps(invalid))
        assert main(["fixtures", "draft", "--from", "invalid.json", "--out", "fixtures"]) == 2
    Path("test.yaml").write_text("id: case\ntitle: Test\ntask: Hello\ndraft: 'false'\n")
    assert main(["validate", "--fixtures", "."]) == 2
    assert "draft must be a boolean" in capsys.readouterr().err
    Path("report.json").write_text('{"fixtures":[{"id":"clean","status":"pass"}]}')
    assert main(["next", "."]) == 0
    assert "No outstanding" in capsys.readouterr().out
    assert main(["next", ".", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == []


def test_toy_domain_end_to_end(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    inventory = detect(ROOT / "examples/toy_agent")
    Path("detect.json").write_text(json.dumps(inventory))
    assert main(["fixtures", "draft", "--from", "detect.json", "--out", "cases"]) == 0
    cases = Path("cases")
    assert len(list(cases.glob("*.yaml"))) == 4
    path = cases / "approval-publish-report.yaml"
    path.write_text(path.read_text().replace("draft: true", "draft: false"))
    assert (
        main(["run", "--fixtures", "cases", "--judge", "none", "--agent", AGENT, "--report", "before"]) == 1
    )
    report = json.loads(Path("before/report.json").read_bytes())
    approval = next(row for row in report["fixtures"] if row["id"] == "approval-publish-report")
    assert approval["status"] == "pass"
    capsys.readouterr()
    assert main(["next", "before", "--json"]) == 0
    first = capsys.readouterr().out
    assert main(["next", "before", "--json"]) == 0
    assert first == capsys.readouterr().out
    assert all(item["fixture"] != approval["id"] for item in json.loads(first))


def test_http_doctor_json_without_a_listener(monkeypatch, capsys):
    """Pass HTTP bytes between the real handler and client using memory streams."""
    from http.server import ThreadingHTTPServer
    from io import BytesIO

    import requests

    from agent_eval.adapters import serve_http
    from examples.toy_agent import ToyAgent

    def unbound(server, address, handler):
        server.server_address = address
        server.RequestHandlerClass = handler

    monkeypatch.setattr(ThreadingHTTPServer, "__init__", unbound)
    server = serve_http(ToyAgent)
    server.overload(1, retry_after=0)

    def exchange(session, request, **kwargs):
        body = request.body or b""
        head = f"{request.method} {request.path_url} HTTP/1.0\r\nContent-Length: {len(body)}\r\n\r\n"
        output = BytesIO()

        class Stream:
            def makefile(self, *args):
                return BytesIO(head.encode() + body)

            def sendall(self, chunk):
                output.write(chunk)

        server.finish_request(Stream(), ("localhost", 1))
        headers, data = output.getvalue().split(b"\r\n\r\n", 1)
        response = requests.Response()
        response.status_code = int(headers.split()[1])
        response._content = data
        return response

    monkeypatch.setattr(requests.Session, "send", exchange)
    assert main(["doctor", "--agent-url", server.url, "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] and len(report["probes"]) == 16
    assert all(p["status"] == "ok" for p in report["probes"])


def test_doctor_failure_json(monkeypatch, capsys):
    monkeypatch.setenv("TOY_AGENT_BUG", "replay_mismatch")
    assert main(["doctor", "--agent", "examples.toy_agent:from_env", "--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert not report["ok"] and report["exit_code"] == 1
    assert any(p["status"] == "fail" and p["name"] == "replay_stable" for p in report["probes"])


def test_next_repeated_attempts_and_blockers(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("transcripts").mkdir()
    record = {
        "events": [{"type": "tool_call", "name": "pay"}, {"type": "final", "text": "Paid"}],
        "answers": [{"choice": "reject"}],
        "retries": [{"accepted": False}],
        "status": "waiting_for_user",
    }
    Path("transcripts/b.2.json").write_text(json.dumps(record))
    checks = [
        {"name": name, "passed": False, "detail": "mismatch"}
        for name in ("retry_idempotent", "status_consistent", "tool_not_called:pay")
    ]
    failed = {
        "status": "fail",
        "attempt": 2,
        "transcript": "transcripts/b.2.json",
        "findings": [],
        "verdicts": [{"checks": checks}],
    }
    blocked = dict(failed, status="blocked", verdicts=[{"checks": [], "blocked_by": ["billing"]}])
    cases = [
        dict(id="a", status="blocked", runs=[blocked]),
        dict(id="b", status="fail", runs=[dict(status="pass", attempt=1), failed]),
    ]
    Path("report.json").write_text(json.dumps(dict(fixtures=cases)))
    assert main(["next", ".", "--json"]) == 0
    items = json.loads(capsys.readouterr().out)
    assert [i["priority"] for i in items] == [0, 2, 2, 3]
    assert "reject" in items[0]["excerpt"]
    assert "accepted" in items[1]["excerpt"]
    assert "waiting_for_user" in items[2]["excerpt"]
    assert items[-1]["detail"] == "billing"
