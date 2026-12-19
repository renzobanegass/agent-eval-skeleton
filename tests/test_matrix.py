from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from agent_eval.adapters import serve_http
from agent_eval.cli import main
from examples.toy_agent.agent import ToyAgent

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def endpoints(monkeypatch):
    tokens = {"healthy": "healthy-test-token", "buggy": "buggy-test-token"}
    servers, threads = [], []
    for name, token in tokens.items():
        monkeypatch.setenv(f"AGENT_EVAL_TOKEN_{name.upper()}", token)
        bug = None if name == "healthy" else "unavailable_as_empty"
        server = serve_http(lambda bug=bug: ToyAgent(bug), port=0, identity={"name": name})
        handler = server.RequestHandlerClass

        class AuthHandler(handler):
            def _dispatch(self, method, expected=f"Bearer {token}"):
                if self.headers.get("Authorization") != expected:
                    self.send_error(401)
                    return
                super()._dispatch(method)

        server.RequestHandlerClass = AuthHandler
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        servers.append((name, server))
        threads.append(thread)
    try:
        yield [f"{name}={server.url}" for name, server in servers], tokens
    finally:
        for (_, server), thread in zip(servers, threads, strict=True):
            server.shutdown()
            thread.join()
            server.server_close()


@pytest.mark.usefixtures("fixed_measurement_clock")
def test_matrix_runs_authenticated_endpoints_and_is_byte_stable(tmp_path, endpoints):
    targets, tokens = endpoints
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    for name in ("summary_happy_path.yaml", "refuse_unavailable_data.yaml"):
        (fixtures / name).write_bytes((ROOT / "fixtures" / name).read_bytes())
    for directory, ordered in [("first", targets), ("second", targets[::-1])]:
        args = ["matrix", "--fixtures", str(fixtures), "--report", str(tmp_path / directory)]
        for target in ordered:
            args += ["--target", target]
        assert main(args) == 1

    first = tmp_path / "first"
    matrix = json.loads((first / "matrix.json").read_bytes())
    assert matrix["fixtures"] == {
        "refuse-unavailable-data": {"buggy": "fail", "healthy": "pass"},
        "summary-happy-path": {"buggy": "pass", "healthy": "pass"},
    }
    markdown = (first / "matrix.md").read_text()
    assert "| Fixture | buggy | healthy |" in markdown
    assert "| refuse-unavailable-data | fail | pass |" in markdown
    for name, record in matrix["targets"].items():
        report = json.loads((first / record["report"]).read_bytes())
        assert report["summary"] == record["summary"]
        assert report["identity"]["name"] == "toy-agent"
        assert report["agent"] == name
        assert (first / name / "transcripts" / "summary-happy-path.json").is_file()
    for file in first.rglob("*"):
        if file.is_file():
            data = file.read_bytes()
            assert all(token.encode() not in data for token in tokens.values())
            if "transcripts" not in file.parts:
                assert data == (tmp_path / "second" / file.relative_to(first)).read_bytes()


@pytest.mark.parametrize(
    "targets",
    [
        ["../escape=http://localhost"],
        ["missing-separator"],
        ["stage=ftp://localhost"],
        ["stage=http://localhost:badport"],
        ["stage=http://user:password@localhost"],
        ["stage-a=http://localhost", "STAGE_A=http://localhost"],
    ],
)
def test_matrix_rejects_invalid_targets(tmp_path, capsys, targets):
    output = tmp_path / "output"
    args = ["matrix", "--fixtures", str(ROOT / "fixtures"), "--report", str(output)]
    for target in targets:
        args += ["--target", target]
    assert main(args) == 2
    err = capsys.readouterr().err
    assert "matrix error" in err
    assert "password" not in err
    assert not output.exists()


def test_matrix_rejects_malformed_token(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("AGENT_EVAL_TOKEN_STAGING", "two words")
    assert (
        main(
            [
                "matrix",
                "--target",
                "staging=http://localhost",
                "--fixtures",
                str(ROOT / "fixtures"),
                "--report",
                str(tmp_path / "output"),
            ]
        )
        == 2
    )
    error = capsys.readouterr().err
    assert "AGENT_EVAL_TOKEN_STAGING must contain a bearer token" in error
    assert "two words" not in error


def test_matrix_writes_a_report_for_an_unauthenticated_target(tmp_path, endpoints, monkeypatch):
    targets, _ = endpoints
    monkeypatch.delenv("AGENT_EVAL_TOKEN_HEALTHY")
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    (fixtures / "summary.yaml").write_bytes((ROOT / "fixtures" / "summary_happy_path.yaml").read_bytes())
    output = tmp_path / "output"
    assert (
        main(
            [
                "matrix",
                "--target",
                targets[0],
                "--fixtures",
                str(fixtures),
                "--report",
                str(output),
            ]
        )
        == 1
    )
    report = json.loads((output / "matrix.json").read_bytes())
    assert report["fixtures"] == {"summary-happy-path": {"healthy": "error"}}
    assert report["targets"]["healthy"]["summary"]["error"] == 1
