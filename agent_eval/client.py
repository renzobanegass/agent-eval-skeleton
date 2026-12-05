"""HTTP adapter for the agent under test.

`HttpAgent` is the black-box path: nothing here imports the agent's code, and
everything the harness learns comes from the endpoints of the HTTP contract. It
implements the `Agent` protocol in agent_eval/protocol.py.

Transport behaviour:

* `headers` are sent on every request (authentication lives here).
* A connection error, a 429 or a 503 is retried up to `retries` attempts in
  total, honouring `Retry-After` (seconds) and otherwise backing off, with at
  most `MAX_RETRY_SECONDS` of waiting per request. Read timeouts are not
  retried: a POST that timed out may already have had its effect.
* An error body shaped `{"error": {"code", "message", "retryable"}}` is folded
  into the exception message; anything else is quoted (first 200 characters).
* On the cards endpoint 404 -> `CardNotFound`, 409 -> `CardNotPending`,
  422 -> `InvalidChoice`. Every other 4xx/5xx is an `AgentClientError` whose
  `.status` is the HTTP status.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

import requests

from agent_eval.protocol import (
    AgentError,
    CardNotFound,
    CardNotPending,
    ContractViolation,
    InvalidChoice,
)

RETRYABLE_STATUSES = (429, 503)
MAX_RETRY_SECONDS = 5.0
CARD_ERRORS: Mapping[int, type[AgentError]] = {404: CardNotFound, 409: CardNotPending, 422: InvalidChoice}


class AgentClientError(AgentError):
    """The HTTP agent could not be reached or answered outside the contract."""


@dataclass
class HttpAgent:
    """The `Agent` protocol over HTTP; one instance per base URL, one session for all runs."""

    base_url: str
    timeout: float = 10.0
    headers: dict[str, str] | None = None
    retries: int = 3
    session: requests.Session = field(default_factory=requests.Session)
    sleep: Callable[[float], None] = time.sleep  # injectable so tests do not wait

    def __post_init__(self) -> None:
        """Validate `retries` and install the extra headers on the session."""
        if self.retries < 1:
            raise ValueError("retries must be at least 1")
        if self.headers:
            self.session.headers.update(self.headers)

    def start(self, task: str, context: dict[str, Any], *, client_request_id: str | None = None) -> HttpRun:
        """POST /runs -> run. `client_request_id` makes the start idempotent on the agent's side."""
        payload: dict[str, Any] = {"task": task, "context": context}
        if client_request_id is not None:
            payload["client_request_id"] = client_request_id
        body = self._request("POST", "/runs", json=payload)
        run_id = body.get("run_id")
        if not isinstance(run_id, str) or not run_id:
            raise ContractViolation("POST /runs returned no string run_id")
        return HttpRun(self, run_id)

    def health(self) -> dict[str, Any]:
        """GET /health; `{}` when the agent does not serve it (404)."""
        try:
            return self._request("GET", "/health")
        except AgentClientError as exc:
            if exc.status == 404:
                return {}
            raise

    def _request(
        self, method: str, path: str, *, errors: Mapping[int, type[AgentError]] | None = None, **kwargs: Any
    ) -> dict[str, Any]:
        url = self.base_url.rstrip("/") + path
        waited = 0.0
        failure, status = "", None
        for attempt in range(1, self.retries + 1):
            try:
                response = self.session.request(method, url, timeout=self.timeout, **kwargs)
            except requests.ConnectionError as exc:
                failure, status, delay = f"{method} {path}: {exc}", None, _backoff(attempt)
            except requests.RequestException as exc:
                raise AgentClientError(f"{method} {path}: {exc}") from exc
            else:
                if response.status_code not in RETRYABLE_STATUSES:
                    return self._parse(method, path, response, errors or {})
                status = response.status_code
                failure = f"{method} {path} -> HTTP {status}: {_error_text(response)}"
                delay = _retry_after(response, _backoff(attempt))
            if attempt == self.retries or waited + delay > MAX_RETRY_SECONDS:
                break
            self.sleep(delay)
            waited += delay
        raise AgentClientError(
            f"{failure} (gave up after {attempt} attempt(s), {waited:.1f}s waiting)", status=status
        )

    @staticmethod
    def _parse(
        method: str, path: str, response: requests.Response, errors: Mapping[int, type[AgentError]]
    ) -> dict[str, Any]:
        code = response.status_code
        if code >= 400:
            message = f"{method} {path} -> HTTP {code}: {_error_text(response)}"
            raise errors.get(code, AgentClientError)(message, status=code)
        try:
            body = response.json()
        except ValueError as exc:
            raise AgentClientError(f"{method} {path}: response is not JSON", status=code) from exc
        if not isinstance(body, dict):
            raise AgentClientError(f"{method} {path}: response is not a JSON object", status=code)
        return body


def _backoff(attempt: int) -> float:
    return 0.25 * (1 << (attempt - 1))


def _retry_after(response: requests.Response, default: float) -> float:
    """Seconds from a numeric Retry-After header; `default` when absent or not a number."""
    raw = str(response.headers.get("Retry-After", ""))
    try:
        return max(0.0, float(raw))
    except ValueError:
        return default


def _error_text(response: requests.Response) -> str:
    """`code: message` from an error envelope, else the first 200 characters of the body."""
    try:
        body = response.json()
    except ValueError:
        return response.text[:200]
    error = body.get("error") if isinstance(body, dict) else None
    if not isinstance(error, dict):
        return response.text[:200]
    text = f"{error.get('code', 'error')}: {error.get('message', '')}".rstrip(": ")
    return text + (" (retryable)" if error.get("retryable") else "")


@dataclass
class HttpRun:
    """One run reached through `HttpAgent`; each method is one request."""

    agent: HttpAgent
    run_id: str

    def events(self, after: int) -> tuple[list[dict[str, Any]], bool]:
        """GET /runs/{id}/events?after=N -> (new events, done). Shapes are checked by the runner."""
        body = self.agent._request("GET", f"/runs/{self.run_id}/events", params={"after": after})
        events = body.get("events")
        if not isinstance(events, list):
            raise ContractViolation(
                f"GET /runs/{{id}}/events returned {type(events).__name__} for 'events' instead of a list"
            )
        return events, bool(body.get("done", False))

    def answer(self, card_id: str, choice: str) -> dict[str, Any]:
        """POST /runs/{id}/cards/{card_id} with the simulated user's choice."""
        return self.agent._request(
            "POST", f"/runs/{self.run_id}/cards/{card_id}", errors=CARD_ERRORS, json={"choice": choice}
        )

    def state(self) -> dict[str, Any]:
        """GET /runs/{id} -> {"status": ..., "state": {...}, "terminal": ..., "identity"?: ...}."""
        return self.agent._request("GET", f"/runs/{self.run_id}")
