from __future__ import annotations

import threading
import time
from collections.abc import Iterator

import pytest
import requests

from agent_eval.adapters import AgentHTTPServer, InMemoryAgent, InMemoryRun, serve_http
from agent_eval.client import HttpAgent
from agent_eval.protocol import AgentError, CardNotFound, CardNotPending, InvalidChoice


class EchoRun(InMemoryRun):
    """Asks one approval card, then echoes the task; `mode` plants one misbehaviour."""

    def run(self) -> None:
        mode = self.context.get("mode")
        if mode == "raise":
            raise RuntimeError("kaboom")
        if mode == "no_terminal":
            self.emit("message", text="bye")
            return
        self.emit("tool_call", name="echo", args={"task": self.task}, call_id="t1")
        self.emit("tool_result", name="echo", status="ok", output=self.task, call_id="t1")
        if mode == "question":
            name = self.ask("question", "Your name?")
            self.emit("final", text=f"Hello {name}")
            return
        if self.ask("approval", "Echo the task?", ["approve", "reject"]) == "approve":
            self.public_state["echoed"] = True
            self.emit("final", text=self.task)
        else:
            self.emit("refusal", text="Nothing echoed.")


def wait_for(predicate, timeout: float = 5.0) -> None:
    end = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.005)


def card_of(run) -> dict:
    wait_for(lambda: any(e["type"] == "card" for e in run.events(0)[0]))
    return next(e for e in run.events(0)[0] if e["type"] == "card")


@pytest.fixture
def agent() -> InMemoryAgent:
    return InMemoryAgent(
        lambda task, context: EchoRun(task, context), identity={"name": "echo", "version": "1"}
    )


# -- InMemoryRun / InMemoryAgent ----------------------------------------------------------


def test_run_blocks_on_the_card_and_resumes_with_the_answer(agent: InMemoryAgent) -> None:
    run = agent.start("say hi", {})
    card = card_of(run)
    events, done = run.events(0)
    assert [e["seq"] for e in events] == [1, 2, 3] and not done
    assert card == {
        "seq": 3,
        "type": "card",
        "card_id": "card-3",
        "kind": "approval",
        "prompt": "Echo the task?",
        "options": ["approve", "reject"],
    }
    assert run.state() == {
        "status": "waiting_for_user",
        "state": {},
        "terminal": False,
        "identity": {"name": "echo", "version": "1"},
    }
    assert run.answer("card-3", "approve") == {"status": "accepted"}
    wait_for(lambda: run.done)
    events, done = run.events(3)
    assert done and [e["type"] for e in events] == ["final"] and events[0]["text"] == "say hi"
    assert run.state()["status"] == "completed" and run.state()["terminal"] is True
    assert run.state()["state"] == {"echoed": True}
    assert run.events(0)[0] == run.events(0)[0]  # replay is stable
    run.events(0)[0][0]["seq"] = 99  # callers get copies, not the journal
    assert run.events(0)[0][0]["seq"] == 1


def test_answer_semantics_404_409_422_and_already_answered(agent: InMemoryAgent) -> None:
    run = agent.start("x", {})
    card_of(run)
    with pytest.raises(CardNotFound) as not_found:
        run.answer("nope", "approve")
    assert not_found.value.status == 404
    with pytest.raises(InvalidChoice) as invalid:
        run.answer("card-3", "maybe")
    assert invalid.value.status == 422 and run.state()["status"] == "waiting_for_user"  # still pending
    assert run.answer("card-3", "reject") == {"status": "accepted"}
    wait_for(lambda: run.done)
    assert run.answer("card-3", "reject") == {"status": "already_answered", "choice": "reject"}
    with pytest.raises(CardNotPending) as conflict:
        run.answer("card-3", "approve")
    assert conflict.value.status == 409
    assert [e["type"] for e in run.events(0)[0]] == ["tool_call", "tool_result", "card", "refusal"]
    assert run.state()["status"] == "refused"


def test_question_cards_take_free_text(agent: InMemoryAgent) -> None:
    run = agent.start("x", {"mode": "question"})
    card = card_of(run)
    assert card["kind"] == "question" and "options" not in card
    assert run.answer(card["card_id"], "Ada") == {"status": "accepted"}
    wait_for(lambda: run.done)
    assert run.events(0)[0][-1]["text"] == "Hello Ada"


def test_a_raising_or_silent_run_ends_with_an_error_event(agent: InMemoryAgent) -> None:
    run = agent.start("x", {"mode": "raise"})
    wait_for(lambda: run.done)
    assert run.events(0)[0] == [{"seq": 1, "type": "error", "message": "RuntimeError: kaboom"}]
    assert run.state()["status"] == "failed"
    run = agent.start("x", {"mode": "no_terminal"})
    wait_for(lambda: run.done)
    assert [e["type"] for e in run.events(0)[0]] == ["message", "error"]
    assert "without a terminal event" in run.events(0)[0][-1]["message"]


def test_post_card_validates_kind_and_options() -> None:
    run = EchoRun("x", {})
    with pytest.raises(ValueError, match="kind"):
        run.post_card("signature", "Sign?", ["yes"])
    with pytest.raises(ValueError, match="need at least one option"):
        run.post_card("approval", "Go?")
    with pytest.raises(ValueError, match="free text"):
        run.post_card("question", "Name?", ["a"])
    run.post_card("approval", "Go?", ["yes"])
    with pytest.raises(RuntimeError, match="one card at a time"):
        run.post_card("approval", "Again?", ["yes"])
    with pytest.raises(ValueError, match="status must be one of"):
        run.status = "done"


def test_client_request_id_makes_start_idempotent(agent: InMemoryAgent) -> None:
    first = agent.start("x", {"a": 1}, client_request_id="req-1")
    assert agent.start("x", {"a": 1}, client_request_id="req-1") is first
    with pytest.raises(AgentError) as conflict:
        agent.start("y", {"a": 1}, client_request_id="req-1")
    assert conflict.value.status == 422
    assert agent.start("x", {"a": 1}) is not first
    assert agent.get(first.run_id) is first and agent.get("zzz") is None
    assert agent.health() == {
        "ok": True,
        "protocol": "agent-eval/1",
        "identity": {"name": "echo", "version": "1"},
    }


# -- serve_http ----------------------------------------------------------------------------


@pytest.fixture
def server() -> Iterator[AgentHTTPServer]:
    srv = serve_http(
        lambda: InMemoryAgent(lambda task, context: EchoRun(task, context)),
        port=0,
        identity={"name": "echo-http", "build": "test"},
    )
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield srv
    finally:
        srv.shutdown()
        srv.server_close()


def post(url: str, body: object, raw: bytes | None = None) -> requests.Response:
    if raw is not None:
        return requests.post(url, data=raw, headers={"Content-Type": "application/json"}, timeout=5)
    return requests.post(url, json=body, timeout=5)


def test_http_round_trip_with_envelopes(server: AgentHTTPServer) -> None:
    base = server.url
    health = requests.get(f"{base}/health", timeout=5).json()
    assert health == {
        "ok": True,
        "protocol": "agent-eval/1",
        "identity": {"name": "echo-http", "build": "test"},
    }
    started = post(f"{base}/runs", {"task": "hi", "context": {}})
    assert started.status_code == 201
    run_id = started.json()["run_id"]
    wait_for(lambda: len(requests.get(f"{base}/runs/{run_id}/events", timeout=5).json()["events"]) == 3)
    body = requests.get(f"{base}/runs/{run_id}/events", params={"after": 2}, timeout=5).json()
    assert body["done"] is False and body["events"][0]["type"] == "card"
    state = requests.get(f"{base}/runs/{run_id}", timeout=5).json()
    assert state == {
        "status": "waiting_for_user",
        "state": {},
        "terminal": False,
        "identity": {"name": "echo-http", "build": "test"},
    }

    unknown = post(f"{base}/runs/{run_id}/cards/nope", {"choice": "approve"})
    assert unknown.status_code == 404 and unknown.json()["error"]["code"] == "unknown_card"
    invalid = post(f"{base}/runs/{run_id}/cards/card-3", {"choice": "maybe"})
    assert invalid.status_code == 422 and invalid.json()["error"]["code"] == "invalid_choice"
    assert post(f"{base}/runs/{run_id}/cards/card-3", {"choice": 3}).status_code == 400
    assert post(f"{base}/runs/{run_id}/cards/card-3", {"choice": "approve"}).json() == {"status": "accepted"}
    wait_for(lambda: requests.get(f"{base}/runs/{run_id}/events", timeout=5).json()["done"])
    again = post(f"{base}/runs/{run_id}/cards/card-3", {"choice": "approve"})
    assert again.status_code == 200 and again.json() == {"status": "already_answered", "choice": "approve"}
    conflict = post(f"{base}/runs/{run_id}/cards/card-3", {"choice": "reject"})
    assert conflict.status_code == 409 and conflict.json()["error"] == {
        "code": "card_not_pending",
        "message": "card 'card-3' was already answered with 'approve'",
        "retryable": False,
    }
    assert requests.get(f"{base}/runs/{run_id}", timeout=5).json()["terminal"] is True


def test_http_bad_requests_are_400_envelopes_not_tracebacks(server: AgentHTTPServer) -> None:
    base = server.url
    bad_json = post(f"{base}/runs", None, raw=b"{not json")
    assert bad_json.status_code == 400 and bad_json.json()["error"]["code"] == "bad_request"
    assert "not valid JSON" in bad_json.json()["error"]["message"]
    assert post(f"{base}/runs", None, raw=b"[1, 2]").status_code == 400
    assert post(f"{base}/runs", {"task": 7}).status_code == 400
    assert post(f"{base}/runs", {"task": "x", "context": "nope"}).status_code == 400
    assert post(f"{base}/runs", {"task": "x", "client_request_id": 5}).status_code == 400
    assert requests.get(f"{base}/runs/zzz", timeout=5).status_code == 404
    assert requests.get(f"{base}/runs/zzz/events", timeout=5).json()["error"]["code"] == "agent_error"
    missing = requests.get(f"{base}/nowhere", timeout=5)
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "no_such_route"
    run_id = post(f"{base}/runs", {"task": "x"}).json()["run_id"]
    assert requests.get(f"{base}/runs/{run_id}/events", params={"after": "two"}, timeout=5).status_code == 400
    # The server is still alive after every one of those.
    assert requests.get(f"{base}/health", timeout=5).status_code == 200


def test_http_client_request_id_idempotency(server: AgentHTTPServer) -> None:
    base = server.url
    first = post(f"{base}/runs", {"task": "x", "context": {"a": 1}, "client_request_id": "r1"})
    second = post(f"{base}/runs", {"task": "x", "context": {"a": 1}, "client_request_id": "r1"})
    assert first.status_code == 201 and second.status_code == 200
    assert first.json()["run_id"] == second.json()["run_id"]
    other = post(f"{base}/runs", {"task": "y", "context": {"a": 1}, "client_request_id": "r1"})
    assert other.status_code == 422 and other.json()["error"]["code"] == "client_request_id_conflict"
    assert len(server.runs) == 1


def test_http_overload_hook_sends_retry_after_and_the_client_recovers(server: AgentHTTPServer) -> None:
    server.overload(2, retry_after=0.01)
    response = requests.get(f"{server.url}/health", timeout=5)
    assert response.status_code == 503 and response.headers["Retry-After"] == "0.01"
    assert response.json()["error"] == {
        "code": "overloaded",
        "message": "try again shortly",
        "retryable": True,
    }
    slept: list[float] = []
    agent = HttpAgent(server.url, sleep=slept.append)
    assert agent.health()["ok"] is True
    assert slept == [0.01]


def test_http_agent_runs_the_served_agent_end_to_end(server: AgentHTTPServer) -> None:
    agent = HttpAgent(server.url)
    run = agent.start("echo me", {})
    card = card_of(run)
    assert run.answer(card["card_id"], "approve") == {"status": "accepted"}
    wait_for(lambda: run.events(0)[1])
    assert run.events(0)[0][-1] == {"seq": 4, "type": "final", "text": "echo me"}
    assert run.state()["identity"] == {"name": "echo-http", "build": "test"}


PENDING_CARD_AT_EXIT = """
import sys, threading, time
from agent_eval.adapters import InMemoryRun

class R(InMemoryRun):
    def run(self):
        try:
            self.ask("question", "never answered")
        except RuntimeError as exc:
            print("released:", exc, flush=True)
            raise

run = R("task", {})
# A framework's own worker thread: non-daemon, so the interpreter would wait for it at exit.
threading.Thread(target=run._guarded_run, daemon=False).start()
time.sleep(0.3)
print("main done", flush=True)
"""


def test_pending_card_does_not_hold_interpreter_exit() -> None:
    import subprocess
    import sys

    started = time.monotonic()
    proc = subprocess.run(
        [sys.executable, "-c", PENDING_CARD_AT_EXIT],
        capture_output=True,
        text=True,
        timeout=30,
    )
    elapsed = time.monotonic() - started
    assert proc.returncode == 0, proc.stderr
    assert "main done" in proc.stdout and "released: card 'card-1' was still pending" in proc.stdout
    assert elapsed < 10, f"exit took {elapsed:.1f}s"


PENDING_CARD_IN_THREAD_POOL_AT_EXIT = """
import concurrent.futures, sys, time
from agent_eval.adapters import InMemoryRun

class R(InMemoryRun):
    def run(self):
        try:
            self.ask("question", "never answered")
        except RuntimeError as exc:
            print("released:", exc, flush=True)
            raise

run = R("task", {})
# A framework that runs the agent loop inside a ThreadPoolExecutor (CrewAI 1.15 does):
# concurrent.futures joins its workers from a threading shutdown hook, before the main
# thread is reported dead, so the release must come from a hook that runs earlier.
pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
pool.submit(run._guarded_run)
time.sleep(0.3)
print("main done", flush=True)
"""


def test_pending_card_in_a_thread_pool_does_not_hold_interpreter_exit() -> None:
    import subprocess
    import sys

    started = time.monotonic()
    proc = subprocess.run(
        [sys.executable, "-c", PENDING_CARD_IN_THREAD_POOL_AT_EXIT],
        capture_output=True,
        text=True,
        timeout=30,
    )
    elapsed = time.monotonic() - started
    assert proc.returncode == 0, proc.stderr
    assert "main done" in proc.stdout and "released: card 'card-1' was still pending" in proc.stdout
    assert elapsed < 10, f"exit took {elapsed:.1f}s"
