"""HTTP adapter for the agent under test.

`HttpAgent` is the black-box path: nothing here imports the agent's code, and
everything the harness learns comes from the four endpoints documented in the
README. It implements the `Agent` protocol in agent_eval/protocol.py.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import requests

from agent_eval.protocol import AgentError, CardNotPending


class AgentClientError(AgentError):
    """The HTTP agent could not be reached or answered outside the contract."""


@dataclass
class HttpAgent:
    base_url: str
    timeout: float = 10.0
    session: requests.Session = field(default_factory=requests.Session)

    def start(self, task: str, context: dict[str, Any]) -> HttpRun:
        """POST /runs -> run."""
        body = self._request("POST", "/runs", json={"task": task, "context": context})
        run_id = body.get("run_id")
        if not isinstance(run_id, str) or not run_id:
            raise AgentClientError("POST /runs returned no run_id")
        return HttpRun(self, run_id)

    def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        url = self.base_url.rstrip("/") + path
        try:
            response = self.session.request(method, url, timeout=self.timeout, **kwargs)
        except requests.RequestException as exc:
            raise AgentClientError(f"{method} {path}: {exc}") from exc
        if response.status_code == 409:
            raise CardNotPending(f"{method} {path} -> HTTP 409: {response.text[:200]}")
        if response.status_code >= 400:
            raise AgentClientError(
                f"{method} {path} -> HTTP {response.status_code}: {response.text[:200]}"
            )
        try:
            body = response.json()
        except ValueError as exc:
            raise AgentClientError(f"{method} {path}: response is not JSON") from exc
        if not isinstance(body, dict):
            raise AgentClientError(f"{method} {path}: response is not a JSON object")
        return body


@dataclass
class HttpRun:
    agent: HttpAgent
    run_id: str

    def events(self, after: int) -> tuple[list[dict[str, Any]], bool]:
        """GET /runs/{id}/events?after=N -> (new events, done)."""
        body = self.agent._request("GET", f"/runs/{self.run_id}/events", params={"after": after})
        events = body.get("events", [])
        if not isinstance(events, list):
            raise AgentClientError("events endpoint returned a non-list 'events'")
        return events, bool(body.get("done", False))

    def answer(self, card_id: str, choice: str) -> dict[str, Any]:
        """POST /runs/{id}/cards/{card_id} with the simulated user's choice."""
        return self.agent._request("POST", f"/runs/{self.run_id}/cards/{card_id}", json={"choice": choice})

    def state(self) -> dict[str, Any]:
        """GET /runs/{id} -> {"status": ..., "state": {...}}."""
        return self.agent._request("GET", f"/runs/{self.run_id}")


AgentClient = HttpAgent  # name used by 0.1.x
