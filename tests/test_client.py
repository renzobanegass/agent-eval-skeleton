from __future__ import annotations

import json
from dataclasses import dataclass, field

import pytest
import requests

from agent_eval.client import MAX_RETRY_SECONDS, AgentClientError, HttpAgent, HttpRun
from agent_eval.protocol import CardNotFound, CardNotPending, ContractViolation, InvalidChoice


@dataclass
class FakeResponse:
    status_code: int
    body: object = None
    text_override: str | None = None
    headers: dict[str, str] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return self.text_override if self.text_override is not None else json.dumps(self.body)

    def json(self) -> object:
        if self.text_override is not None:
            return json.loads(self.text_override)
        return self.body


class FakeSession:
    """Replays a scripted list of responses (or exceptions) and records the requests."""

    def __init__(self, *replies: object) -> None:
        self.replies = list(replies)
        self.calls: list[dict] = []
        self.headers: dict[str, str] = {}

    def request(self, method: str, url: str, **kwargs: object) -> FakeResponse:
        self.calls.append({"method": method, "url": url, **kwargs})
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        assert isinstance(reply, FakeResponse)
        return reply


def agent(*replies: object, **kwargs: object) -> tuple[HttpAgent, FakeSession, list[float]]:
    session = FakeSession(*replies)
    slept: list[float] = []
    return HttpAgent("http://agent/", session=session, sleep=slept.append, **kwargs), session, slept  # type: ignore[arg-type]


def test_headers_are_sent_on_every_request() -> None:
    client, session, _ = agent(FakeResponse(201, {"run_id": "r1"}), headers={"Authorization": "Bearer t"})
    run = client.start("task", {"k": 1}, client_request_id="req-9")
    assert run.run_id == "r1" and session.headers == {"Authorization": "Bearer t"}
    assert session.calls[0]["url"] == "http://agent/runs"
    assert session.calls[0]["json"] == {"task": "task", "context": {"k": 1}, "client_request_id": "req-9"}


def test_card_errors_map_to_typed_exceptions_with_the_envelope_message() -> None:
    envelope = lambda code, msg: {"error": {"code": code, "message": msg, "retryable": False}}  # noqa: E731
    client, _, _ = agent(
        FakeResponse(404, envelope("unknown_card", "never emitted")),
        FakeResponse(409, envelope("card_not_pending", "already answered")),
        FakeResponse(422, envelope("invalid_choice", "not an option")),
        FakeResponse(500, text_override="<html>oops</html>"),
    )
    run = HttpRun(client, "r1")
    with pytest.raises(CardNotFound, match="HTTP 404: unknown_card: never emitted") as e404:
        run.answer("c", "x")
    assert e404.value.status == 404
    with pytest.raises(CardNotPending, match="card_not_pending: already answered"):
        run.answer("c", "x")
    with pytest.raises(InvalidChoice, match="invalid_choice: not an option"):
        run.answer("c", "x")
    with pytest.raises(AgentClientError, match="HTTP 500: <html>oops</html>") as e500:
        run.answer("c", "x")
    assert e500.value.status == 500


def test_404_outside_the_cards_endpoint_is_a_plain_client_error() -> None:
    client, _, _ = agent(
        FakeResponse(404, {"error": {"code": "unknown_run", "message": "gone", "retryable": False}})
    )
    with pytest.raises(AgentClientError, match="unknown_run: gone") as exc:
        HttpRun(client, "r1").state()
    assert exc.value.status == 404 and not isinstance(exc.value, CardNotFound)


def test_retry_after_on_503_and_429_is_honoured_within_the_budget() -> None:
    client, session, slept = agent(
        FakeResponse(
            503,
            {"error": {"code": "overloaded", "message": "busy", "retryable": True}},
            headers={"Retry-After": "0.5"},
        ),
        FakeResponse(429, {}, headers={"Retry-After": "not-a-number"}),
        FakeResponse(200, {"ok": True, "protocol": "agent-eval/1"}),
    )
    assert client.health() == {"ok": True, "protocol": "agent-eval/1"}
    assert slept == [0.5, 0.5] and len(session.calls) == 3  # header, then the default backoff for attempt 2


def test_gives_up_after_retries_with_a_clear_message() -> None:
    busy = FakeResponse(
        503,
        {"error": {"code": "overloaded", "message": "busy", "retryable": True}},
        headers={"Retry-After": "0.1"},
    )
    client, session, slept = agent(busy, busy, busy)
    with pytest.raises(
        AgentClientError, match=r"HTTP 503: overloaded: busy \(retryable\) \(gave up after 3 attempt"
    ) as exc:
        client.health()
    assert exc.value.status == 503 and slept == [0.1, 0.1] and len(session.calls) == 3


def test_a_retry_after_beyond_the_budget_is_not_waited_for() -> None:
    client, session, slept = agent(
        FakeResponse(503, {}, headers={"Retry-After": str(MAX_RETRY_SECONDS + 1)}), FakeResponse(200, {})
    )
    with pytest.raises(AgentClientError, match="gave up after 1 attempt"):
        client.health()
    assert slept == [] and len(session.calls) == 1


def test_connection_errors_retry_but_read_timeouts_do_not() -> None:
    client, session, slept = agent(
        requests.ConnectionError("refused"),
        requests.ConnectionError("refused"),
        FakeResponse(201, {"run_id": "r1"}),
    )
    assert client.start("t", {}).run_id == "r1"
    assert slept == [0.25, 0.5] and len(session.calls) == 3
    client, session, slept = agent(requests.ReadTimeout("slow"))
    with pytest.raises(AgentClientError, match="slow"):
        client.start("t", {})
    assert slept == [] and len(session.calls) == 1


def test_health_returns_empty_when_the_endpoint_is_missing() -> None:
    client, _, _ = agent(FakeResponse(404, text_override="not found"))
    assert client.health() == {}


def test_shape_problems_are_contract_violations() -> None:
    client, _, _ = agent(FakeResponse(201, {"id": "r1"}))
    with pytest.raises(ContractViolation, match="no string run_id"):
        client.start("t", {})
    client, _, _ = agent(FakeResponse(200, {"events": {"seq": 1}, "done": True}))
    with pytest.raises(ContractViolation, match="returned dict for 'events' instead of a list"):
        HttpRun(client, "r1").events(0)
    client, _, _ = agent(FakeResponse(200, text_override="<html>"))
    with pytest.raises(AgentClientError, match="response is not JSON"):
        HttpRun(client, "r1").events(0)
    client, _, _ = agent(FakeResponse(200, [1, 2]))
    with pytest.raises(AgentClientError, match="not a JSON object"):
        HttpRun(client, "r1").state()


def test_retries_must_be_positive_and_the_old_alias_is_gone() -> None:
    with pytest.raises(ValueError):
        HttpAgent("http://x", retries=0)
    import agent_eval.client as client_module

    assert not hasattr(client_module, "AgentClient")
