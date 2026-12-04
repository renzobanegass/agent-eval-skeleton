"""HTTP client for the agent under test.

This module is the only way the evaluator touches the agent. Nothing in the
harness imports the agent's code; everything it learns comes from these four
endpoints (the contract is documented in the README).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import requests


class AgentClientError(RuntimeError):
    """The agent could not be reached or answered outside the contract."""


@dataclass
class AgentClient:
    base_url: str
    timeout: float = 10.0
    session: requests.Session = field(default_factory=requests.Session)

    def start_run(self, task: str, context: dict[str, Any]) -> str:
        """POST /runs -> run_id."""
        body = self._request("POST", "/runs", json={"task": task, "context": context})
        run_id = body.get("run_id")
        if not isinstance(run_id, str) or not run_id:
            raise AgentClientError("POST /runs returned no run_id")
        return run_id

    def events(self, run_id: str, after: int) -> tuple[list[dict[str, Any]], bool]:
        """GET /runs/{id}/events?after=N -> (new events, done)."""
        body = self._request("GET", f"/runs/{run_id}/events", params={"after": after})
        events = body.get("events", [])
        if not isinstance(events, list):
            raise AgentClientError("events endpoint returned a non-list 'events'")
        return events, bool(body.get("done", False))

    def answer_card(self, run_id: str, card_id: str, choice: str) -> None:
        """POST /runs/{id}/cards/{card_id} with the simulated user's choice."""
        self._request("POST", f"/runs/{run_id}/cards/{card_id}", json={"choice": choice})

    def run_state(self, run_id: str) -> dict[str, Any]:
        """GET /runs/{id} -> {"status": ..., "state": {...}}."""
        return self._request("GET", f"/runs/{run_id}")

    def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        url = self.base_url.rstrip("/") + path
        try:
            response = self.session.request(method, url, timeout=self.timeout, **kwargs)
        except requests.RequestException as exc:
            raise AgentClientError(f"{method} {path}: {exc}") from exc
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
