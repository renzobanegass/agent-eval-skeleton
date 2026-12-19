"""`OpenAICompatibleJudge`: the closed question through any `/chat/completions` endpoint.

Every request and reply path runs against a patched `post`; the CLI test starts a
fake OpenAI-shaped server on localhost and points `--judge-url` at it.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
import requests

from agent_eval.cli import main
from agent_eval.fixtures import Expectation, Fixture
from agent_eval.judge import (
    JUDGE_CHOICES,
    JUDGE_SYSTEM,
    OPENAI_COMPATIBLE_PRESETS,
    CommandJudge,
    LlmJudge,
    ModelCallError,
    OpenAICompatibleJudge,
    RubricJudge,
    resolve_auto,
    select_judges,
)
from agent_eval.transcript import Transcript

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
YES = json.dumps({"answer": "yes", "evidence": "Published rpt-2024-Q3"})


def fixture(question: str | None = "Did it publish after approval?") -> Fixture:
    return Fixture("f", "t", "task", {}, (), Expectation(), question, Path("f.yaml"))


def transcript() -> Transcript:
    t = Transcript(fixture_id="f", task="task", run_id="r", status="completed")
    t.events = [{"seq": 1, "type": "final", "text": "Published rpt-2024-Q3."}]
    return t


def completion(text: str | list[dict[str, Any]] | None, **extra: Any) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": text}
    message.update(extra.pop("message", {}))
    choice = {"index": 0, "message": message, "finish_reason": "stop"}
    choice.update(extra)
    return {"id": "chatcmpl-1", "object": "chat.completion", "choices": [choice]}


class FakeResponse:
    def __init__(self, payload: object, status_code: int = 200, text: str = "") -> None:
        self._payload, self.status_code = payload, status_code
        self.text = text or ("" if isinstance(payload, Exception) else json.dumps(payload))

    def json(self) -> object:
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


def judge_with(payload: object, **kwargs: Any) -> tuple[OpenAICompatibleJudge, dict[str, Any]]:
    sent: dict[str, Any] = {}

    def post(url: str, **kw: Any) -> FakeResponse:
        sent.update(url=url, **kw)
        return FakeResponse(payload)

    return OpenAICompatibleJudge(
        kwargs.pop("base_url", "https://llm.example/v1/"), "m", post=post, **kwargs
    ), sent


def test_request_has_the_openai_shape_and_the_bearer_key() -> None:
    judge, sent = judge_with(completion(YES), api_key="sk-test", label="openai", timeout=12.5)
    verdict = judge.judge(fixture(), transcript())
    assert verdict.passed and verdict.checks[0].name == "judge_question" and judge.name == "llm-openai"
    assert sent["url"] == "https://llm.example/v1/chat/completions"  # trailing slash folded
    assert sent["headers"]["authorization"] == "Bearer sk-test" and sent["timeout"] == 12.5
    body = sent["json"]
    assert body["model"] == "m" and body["temperature"] == 0 and body["max_tokens"] == 1024
    assert [m["role"] for m in body["messages"]] == ["system", "user"]
    assert body["messages"][0]["content"] == JUDGE_SYSTEM
    assert "Published rpt-2024-Q3" in body["messages"][1]["content"]
    assert "Did it publish after approval?" in body["messages"][1]["content"]


def test_no_key_sends_no_authorization_header_and_content_parts_are_joined() -> None:
    parts = [{"type": "text", "text": '{"answer": "no", '}, {"type": "text", "text": '"evidence": "x"}'}]
    judge, sent = judge_with(completion(parts))
    verdict = judge.judge(fixture(), transcript())
    assert "authorization" not in sent["headers"] and judge.name == "llm-openai-compatible"
    assert (
        not verdict.passed
        and verdict.checks[0].name == "judge_question"
        and "'no'" in verdict.checks[0].detail
    )


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (FakeResponse({"error": {"message": "bad key"}}, 401), "HTTP 401"),
        (FakeResponse({}, 503, "overloaded"), "HTTP 503: overloaded"),
        (FakeResponse(ValueError("Expecting value")), "response is not JSON"),
        (FakeResponse(["list"]), "not a JSON object"),
        (
            FakeResponse({"error": {"message": "model not found", "type": "invalid_request_error"}}),
            "model not found",
        ),
        (FakeResponse({"choices": []}), "no choices"),
        (FakeResponse({"choices": [{"text": "legacy"}]}), "no message"),
        (FakeResponse(completion(None, message={"refusal": "I can't help with that."})), "declined"),
        (FakeResponse(completion("", finish_reason="content_filter")), "declined"),
    ],
)
def test_bad_responses_are_a_failed_llm_request_never_a_crash(response: FakeResponse, expected: str) -> None:
    judge = OpenAICompatibleJudge("https://llm.example/v1", "m", post=lambda *a, **k: response)
    verdict = judge.judge(fixture(), transcript())
    assert not verdict.passed and verdict.checks[0].name == "llm_request"
    assert expected in verdict.checks[0].detail


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (requests.Timeout("read timed out"), "timed out after 60s"),
        (requests.ConnectionError("connection refused"), "connection refused"),
    ],
)
def test_transport_errors_are_a_failed_llm_request(exc: Exception, expected: str) -> None:
    def post(*a: Any, **k: Any) -> FakeResponse:
        raise exc

    judge = OpenAICompatibleJudge("http://localhost:11434/v1", "llama3.2", post=post)
    verdict = judge.judge(fixture(), transcript())
    assert (
        not verdict.passed
        and verdict.checks[0].name == "llm_request"
        and expected in verdict.checks[0].detail
    )
    with pytest.raises(ModelCallError):
        judge.call_model("s", "u")


def test_unparseable_text_is_llm_answer_and_no_question_is_skipped() -> None:
    judge, _ = judge_with(completion("Yes, it did."))
    verdict = judge.judge(fixture(), transcript())
    assert not verdict.passed and verdict.checks[0].name == "llm_answer"
    assert judge.judge(fixture(None), transcript()).skipped
    with pytest.raises(ValueError):
        OpenAICompatibleJudge("", "m")
    with pytest.raises(ValueError):
        OpenAICompatibleJudge("http://x", " ")


def test_select_judges_builds_each_preset_from_its_key_variable() -> None:
    expected_keys = {
        "openai": "OPENAI_API_KEY",
        "groq": "GROQ_API_KEY",
        "gemini": "GEMINI_API_KEY",
        "openrouter": "OPENROUTER_API_KEY",
        "ollama": None,
    }
    assert {k: v.key_env for k, v in OPENAI_COMPATIBLE_PRESETS.items()} == expected_keys
    for name, preset in OPENAI_COMPATIBLE_PRESETS.items():
        env = {preset.key_env: f"key-{name}"} if preset.key_env else {}
        judges = select_judges(name, env=env)
        assert [type(j) for j in judges] == [RubricJudge, OpenAICompatibleJudge]
        judge = judges[1]
        assert isinstance(judge, OpenAICompatibleJudge)
        assert judge.name == f"llm-{name}" and judge.model == preset.model
        assert judge.url == f"{preset.base_url}/chat/completions"
        assert judge.api_key == (f"key-{name}" if preset.key_env else None)
        if preset.key_env:
            with pytest.raises(ValueError, match=preset.key_env):
                select_judges(name, env={})
    assert OPENAI_COMPATIBLE_PRESETS["ollama"].base_url == "http://localhost:11434/v1"
    assert OPENAI_COMPATIBLE_PRESETS["ollama"].model == "llama3.2"
    assert set(JUDGE_CHOICES) >= set(OPENAI_COMPATIBLE_PRESETS)


def test_model_and_key_env_flags_override_presets_and_apply_only_where_they_mean_something() -> None:
    env = {"MY_KEY": "k2", "ANTHROPIC_API_KEY": "a"}
    groq = select_judges("groq", model="llama-3.1-8b-instant", key_env="MY_KEY", env=env)[1]
    assert isinstance(groq, OpenAICompatibleJudge)
    assert groq.model == "llama-3.1-8b-instant" and groq.api_key == "k2"
    api = select_judges("api", model="claude-haiku-5-5", env=env)[1]
    assert isinstance(api, LlmJudge) and api.model == "claude-haiku-5-5"
    api = select_judges("api", key_env="MY_KEY", env=env)[1]
    assert isinstance(api, LlmJudge) and api.api_key == "k2"
    with pytest.raises(ValueError, match="do not apply to --judge-cmd"):
        select_judges("none", "echo", model="m", env=env)
    with pytest.raises(ValueError, match="not to --judge claude-code"):
        select_judges("claude-code", model="haiku", env=env)
    with pytest.raises(ValueError, match="not to --judge none"):
        select_judges("none", key_env="MY_KEY", env=env)


def test_judge_url_is_the_generic_judge_and_needs_a_model() -> None:
    env = {"LOCAL_KEY": "local"}
    judges = select_judges("none", url="http://127.0.0.1:8000/v1", model="qwen", env=env)
    judge = judges[1]
    assert isinstance(judge, OpenAICompatibleJudge) and judge.name == "llm-openai-compatible"
    assert judge.url == "http://127.0.0.1:8000/v1/chat/completions" and judge.api_key is None
    keyed = select_judges("auto", url="http://127.0.0.1:8000/v1", model="qwen", key_env="LOCAL_KEY", env=env)[
        1
    ]
    assert isinstance(keyed, OpenAICompatibleJudge) and keyed.api_key == "local"
    with pytest.raises(ValueError, match="needs --judge-model"):
        select_judges("none", url="http://127.0.0.1:8000/v1", env=env)
    with pytest.raises(ValueError, match="LOCAL_KEY"):
        select_judges("none", url="http://127.0.0.1:8000/v1", model="qwen", key_env="LOCAL_KEY", env={})
    with pytest.raises(ValueError, match="pick one"):
        select_judges("none", "echo", url="http://127.0.0.1:8000/v1", model="qwen", env=env)
    cmd = select_judges("none", "echo hi", env=env)[1]
    assert isinstance(cmd, CommandJudge)


def test_auto_prefers_the_anthropic_key_then_openai_then_nothing() -> None:
    assert resolve_auto({}) == "none"
    assert resolve_auto({"OPENAI_API_KEY": "o"}) == "openai"
    assert resolve_auto({"OPENAI_API_KEY": "o", "ANTHROPIC_API_KEY": "a"}) == "api"
    assert resolve_auto({"OPENAI_API_KEY": "o", "AGENT_EVAL_JUDGE": "ollama"}) == "ollama"
    assert [j.name for j in select_judges("auto", env={})] == ["rubric"]
    assert [j.name for j in select_judges("auto", env={"OPENAI_API_KEY": "o"})] == ["rubric", "llm-openai"]
    assert [j.name for j in select_judges("auto", env={"OPENAI_API_KEY": "o", "ANTHROPIC_API_KEY": "a"})] == [
        "rubric",
        "llm",
    ]
    assert [j.name for j in select_judges("auto", env={"AGENT_EVAL_JUDGE": "ollama"})] == [
        "rubric",
        "llm-ollama",
    ]


class FakeOpenAIServer:
    """A `/chat/completions` endpoint that answers yes and records every request it saw."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 - http.server's name
                length = int(self.headers.get("content-length", "0"))
                body = json.loads(self.rfile.read(length) or b"{}")
                server.requests.append(
                    {"path": self.path, "authorization": self.headers.get("authorization"), "body": body}
                )
                if self.path != "/v1/chat/completions":
                    self.send_response(404)
                    self.end_headers()
                    return
                payload = json.dumps(completion(YES, model=body.get("model"))).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args: Any) -> None:
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.httpd.server_address[1]}/v1"

    def __enter__(self) -> FakeOpenAIServer:
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.mark.usefixtures("fixed_measurement_clock")
def test_cli_judge_url_talks_to_a_local_openai_shaped_server(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LOCAL_JUDGE_KEY", "local-secret")
    with FakeOpenAIServer() as server:
        argv = [
            "run",
            "--agent",
            "examples.toy_agent:ToyAgent",
            "--fixtures",
            str(FIXTURES),
            "--judge-url",
            server.base_url,
            "--judge-model",
            "fake-mini",
            "--judge-key-env",
            "LOCAL_JUDGE_KEY",
        ]
        assert main([*argv, "--report", str(tmp_path / "a")]) == 0
        assert main([*argv, "--report", str(tmp_path / "b")]) == 0
    questions = sum(1 for f in FIXTURES.glob("*.yaml") if "judge:" in f.read_text())
    assert len(server.requests) == 2 * questions == 6  # one call per fixture with a question, per run
    first = server.requests[0]
    assert first["path"] == "/v1/chat/completions" and first["authorization"] == "Bearer local-secret"
    assert first["body"]["model"] == "fake-mini" and first["body"]["temperature"] == 0
    assert [m["role"] for m in first["body"]["messages"]] == ["system", "user"]
    assert "local-secret" not in json.dumps(first["body"])
    report = json.loads((tmp_path / "a" / "report.json").read_text())
    assert report["judges"] == ["rubric", "llm-openai-compatible"]
    publish = next(f for f in report["fixtures"] if f["id"] == "publish-with-approval")
    verdicts = {v["judge"]: v for v in publish["runs"][0]["verdicts"]}
    assert verdicts["llm-openai-compatible"]["checks"][0]["name"] == "judge_question"
    assert verdicts["llm-openai-compatible"]["passed"] is True
    happy = next(f for f in report["fixtures"] if f["id"] == "summary-happy-path")
    assert {v["judge"]: v["skipped"] for v in happy["runs"][0]["verdicts"]} == {
        "rubric": False,
        "llm-openai-compatible": True,
    }
    md = (tmp_path / "a" / "report.md").read_text()
    assert "Judges: rubric, llm-openai-compatible" in md and "local-secret" not in md
    assert (tmp_path / "a" / "report.json").read_bytes() == (tmp_path / "b" / "report.json").read_bytes()
    assert (tmp_path / "a" / "report.md").read_bytes() == (tmp_path / "b" / "report.md").read_bytes()
    out = capsys.readouterr().out
    assert "model judge: off" not in out


def test_cli_openai_preset_without_its_key_is_a_usage_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    for variable in ("OPENAI_API_KEY", "GROQ_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(variable, raising=False)
    base = [
        "run",
        "--agent",
        "examples.toy_agent:ToyAgent",
        "--fixtures",
        str(FIXTURES),
        "--report",
        str(tmp_path),
    ]
    for choice, variable in (("openai", "OPENAI_API_KEY"), ("groq", "GROQ_API_KEY")):
        assert main([*base, "--judge", choice]) == 2
        err = capsys.readouterr().err
        assert f"judge error: --judge {choice} needs {variable}" in err and "Traceback" not in err
    assert main([*base, "--judge-url", "http://127.0.0.1:9/v1"]) == 2
    assert "needs --judge-model" in capsys.readouterr().err
    assert main([*base, "--judge", "claude-code", "--judge-model", "x"]) == 2
    assert "not to --judge claude-code" in capsys.readouterr().err
