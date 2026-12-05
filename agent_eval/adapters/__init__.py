"""Adapter kit: the agent side of the contract, so wrapping your agent is a `run()` method.

* `InMemoryRun` / `InMemoryAgent` (agent_eval/adapters/memory.py): an in-memory
  journal with `emit`/`ask`, enforcing seq, one pending card, the answer
  semantics (accepted / already_answered / 409 / 422 / 404), the closed status
  enum, the terminal flag, identity and `client_request_id` idempotency.
* `serve_http` (agent_eval/adapters/http.py): the HTTP router over any `Agent`,
  with the error envelope, `/health` and a `Retry-After` overload hook.
"""

from agent_eval.adapters.http import AgentHTTPServer, serve_http
from agent_eval.adapters.memory import InMemoryAgent, InMemoryRun

__all__ = ["AgentHTTPServer", "InMemoryAgent", "InMemoryRun", "serve_http"]
