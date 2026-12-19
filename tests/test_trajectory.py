"""Trajectory checks and verifier integration through the normal run and validate commands."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import requests
import yaml

from agent_eval.cli import main
from agent_eval.fixtures import SequenceStep, Verification, VerificationAssertion
from agent_eval.trajectory import sequence_match
from agent_eval.transcript import Transcript
from agent_eval.verification import verify_effect

EXAMPLES = Path("examples/verification/fixtures")
SUPPORT_AGENT = "examples.pack_agents.support_agent:SupportAgent"


def test_approval_sequence_uses_numbered_resolution_in_order() -> None:
    steps = (
        SequenceStep(card="approval", answer="approve"),
        SequenceStep(tool_call="refund", args={"n": 40}),
    )
    card = {"seq": 1, "type": "card", "kind": "approval", "card_id": "a"}
    resolved = {"seq": 2, "type": "card_resolved", "card_id": "a", "outcome": "answered", "choice": "approve"}
    gap = {"seq": 3, "type": "message"}
    tool = {"seq": 4, "type": "tool_call", "name": "refund", "args": {"n": 40.0, "extra": True}}
    assert sequence_match(steps, [card, resolved, gap, tool], [], strict=False)[0]
    assert sequence_match(steps, [card, resolved, tool], [], strict=True)[0]
    passed, detail = sequence_match(steps, [card, resolved, gap, tool], [], strict=True)
    assert not passed and "step 2 (tool_call 'refund'" in detail and "event index 3" in detail
    passed, detail = sequence_match(steps, [card, tool, resolved], [], strict=False)
    assert not passed and "step 2" in detail and "event index 4 (end of events)" in detail
    assert not sequence_match(steps, [card, tool], [], strict=False)[0]
    assert not sequence_match(steps, [card, {**resolved, "choice": "reject"}, tool], [], strict=False)[0]
    assert sequence_match((SequenceStep(card="approval"),), [card], [], strict=True)[0]


def test_strict_sequence_can_start_inside_an_earlier_candidate() -> None:
    steps = (SequenceStep(tool_call="x"), SequenceStep(tool_call="x"), SequenceStep(tool_call="y"))
    events = [{"seq": i, "type": "tool_call", "name": name} for i, name in enumerate("xxxy", start=1)]
    assert sequence_match(steps, events, [], strict=True)[0]
    assert not sequence_match(steps, [{**events[0], "type": "tool_result"}], [], strict=False)[0]


@pytest.mark.parametrize(
    "value",
    [
        {"expect": {"sequence": None}},
        {"expect": {"sequence": ["x"]}},
        {"expect": {"sequence": [{"card": "invalid"}]}},
        {"expect": {"sequence": [{"card": "approval", "answer": 3}]}},
        {"expect": {"sequence": [{"card": "approval", "tool_call": "refund"}]}},
        {"expect": {"sequence": [{"card": "approval", "args": {}}]}},
        {"expect": {"sequence": [{"tool_call": ""}]}},
        {"expect": {"sequence": [{"tool_call": "x", "args": []}]}},
        {"expect": {"sequence": [{"tool_call": "x", "args": {1: 1}}]}},
        {"expect": {"sequence": [{"tool_call": "x", "args": {"x": float("nan")}}]}},
        {"expect": {"strict": True}},
        {"expect": {"sequence": [{"tool_call": "x"}], "strict": "true"}},
        {"verify": []},
        {"verify": {"url": "//other.test"}},
        {"verify": {"url": "/runs/{other}"}},
        {"verify": {"url": "/runs#fragment"}},
        {"verify": {"url": "/runs", "assertions": []}},
        {"verify": {"url": "/runs", "assertions": [None]}},
        {"verify": {"url": "/runs", "assertions": [{"pointer": "refunds", "count": 1}]}},
        {"verify": {"url": "/runs", "assertions": [{"pointer": "/~2", "count": 1}]}},
        {"verify": {"url": "/runs", "assertions": [{"pointer": "", "count": True}]}},
        {"verify": {"url": "/runs", "assertions": [{"pointer": "", "count": None}]}},
        {"verify": {"url": "/runs", "assertions": [{"pointer": "", "count": 1, "equals": []}]}},
    ],
)
def test_validate_rejects_malformed_trajectory_and_verify(tmp_path, capsys, value) -> None:
    path = tmp_path / "case.yaml"
    path.write_text(yaml.safe_dump({"id": "case", "title": "Example", "task": "Task", **value}))
    assert main(["validate", "--fixtures", str(tmp_path)]) == 2
    assert f"{path}: {next(iter(value))}" in capsys.readouterr().err


def test_sequence_failure_can_be_soft(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("AGENT_EVAL_VERIFY_URL", raising=False)
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    raw = yaml.safe_load((EXAMPLES / "refund_after_approval.yaml").read_text())
    raw["expect"]["sequence"][1]["args"]["amount"] = 1
    raw["expect"]["soft"] = ["sequence"]
    (fixtures / "case.yaml").write_text(yaml.safe_dump(raw))
    out = tmp_path / "out"
    args = [
        "run",
        "--agent",
        SUPPORT_AGENT,
        "--fixtures",
        str(fixtures),
        "--judge",
        "none",
        "--report",
        str(out),
    ]
    assert main(args) == 0
    report = json.loads((out / "report.json").read_text())
    assert report["summary"]["partial"] == 1
    assert main([*args, "--strict"]) == 1


@pytest.mark.usefixtures("fixed_measurement_clock")
def test_verifier_get_after_retry_and_reports_are_byte_stable(tmp_path, monkeypatch) -> None:
    from examples.pack_agents.support_agent import SupportAgent, SupportRun

    agent = SupportAgent()
    monkeypatch.setattr("agent_eval.cli.build_agent", lambda _: agent)
    paths = []
    mode = {"status": 200, "body": None}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            paths.append(self.path)
            run_id = self.path.split("/")[-2]
            run = agent.get(run_id)
            assert isinstance(run, SupportRun) and run.state()["terminal"]
            payload = mode["body"] or json.dumps({"refunds": run.world.refunds})
            self.send_response(mode["status"])
            if mode["status"] == 302:
                self.send_header("Location", "/redirected")
            self.end_headers()
            self.wfile.write(payload.encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{server.server_port}/oracle"
            out = tmp_path / "out"
            args = [
                "run",
                "--agent",
                SUPPORT_AGENT,
                "--fixtures",
                str(EXAMPLES),
                "--judge",
                "none",
                "--report",
                str(out),
            ]
            monkeypatch.delenv("AGENT_EVAL_VERIFY_URL", raising=False)
            assert main(args) == 0
            assert (
                "skipped: configure --verify-url or AGENT_EVAL_VERIFY_URL" in (out / "report.md").read_text()
            )
            assert paths == []
            monkeypatch.setenv("AGENT_EVAL_VERIFY_URL", base)
            assert main(args) == 0
            reports = [(out / name).read_bytes() for name in ("report.json", "report.md")]
            monkeypatch.setenv("AGENT_EVAL_VERIFY_URL", "invalid")
            assert main([*args, "--verify-url", base]) == 0
            assert reports == [(out / name).read_bytes() for name in ("report.json", "report.md")]
            mode["body"] = '{"refunds":[{"order_id":"wrong"}, {"order_id":"wrong"}]}'
            assert main([*args, "--verify-url", base]) == 1
            markdown = (out / "report.md").read_text()
            assert "expected count 1, got 2" in markdown and "JSON value differed" in markdown
            mode.update(status=302)
            assert main([*args, "--verify-url", base]) == 1
            assert "HTTP 302" in (out / "report.md").read_text()
            assert len(paths) == 4 and all(
                p.startswith("/oracle/runs/") and p.endswith("/refunds") for p in paths
            )
            mode.update(status=200, body="malformed")
            assert main([*args, "--verify-url", base]) == 1
            assert "response is not valid JSON" in (out / "report.md").read_text()
        finally:
            server.shutdown()
            thread.join()


def test_verifier_pointer_json_semantics_and_request_failure(monkeypatch) -> None:
    class Response:
        status_code = 200

        def json(self):
            return {"a/b~c": [True, {"leaf": None}]}

    def get(_, url, *, timeout, allow_redirects):
        assert url == "https://oracle.test/a%2Fb?id=case"
        assert timeout == 1 and not allow_redirects
        return Response()

    monkeypatch.setattr(requests.Session, "get", get)
    config = Verification(
        "/{run_id}?id={fixture_id}",
        (
            VerificationAssertion("", "equals", {"a/b~c": [True, {"leaf": None}]}),
            VerificationAssertion("/a~1b~0c/1/leaf", "equals", None),
            VerificationAssertion("/a~1b~0c/0", "equals", 1),
            VerificationAssertion("/a~1b~0c/01", "equals", None),
            VerificationAssertion("/a~1b~0c/9", "equals", None),
            VerificationAssertion("/a~1b~0c/0", "count", 1),
            VerificationAssertion("", "count", 1),
        ),
    )
    transcript = Transcript("case", "task", run_id="a/b")
    verdict = verify_effect(config, transcript, "https://oracle.test", 1)
    assert [check.passed for check in verdict.checks] == [True, True, False, False, False, False, True]
    assert verify_effect(config, Transcript("case", "task"), "https://oracle.test", 1).skipped
    for base in ("https://broken[", "https://a.test?q=x", "https://name@a.test", "https://a.test/#part"):
        assert "invalid verifier base URL" in verify_effect(config, transcript, base, 1).checks[0].detail

    def fail(*args, **kwargs):
        raise requests.Timeout("internal detail")

    monkeypatch.setattr(requests.Session, "get", fail)
    assert (
        verify_effect(config, transcript, "https://oracle.test", 1).checks[0].detail
        == "verifier GET failed (Timeout)"
    )
