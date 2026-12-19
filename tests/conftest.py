from __future__ import annotations

import os
import threading
from collections.abc import Iterator

import pytest

# CrewAI decides at import time whether to phone home and whether to open its first-run
# "view your traces?" prompt; `examples/crewai_agent/__init__.py` sets the same switches, but
# `pytest.importorskip("crewai")` in a test module imports CrewAI before that package does.
for _name, _value in (
    ("CREWAI_DISABLE_TELEMETRY", "true"),
    ("CREWAI_TRACING_ENABLED", "false"),
    ("CREWAI_TESTING", "true"),
):
    os.environ.setdefault(_name, _value)

from examples.toy_agent.server import make_server  # noqa: E402


@pytest.fixture
def toy_agent() -> Iterator[object]:
    """Start a toy agent on a free port in a thread; yields a factory keyed by bug / missing capability."""
    servers = []

    def start(bug: str | None = None, missing_capability: str | None = None) -> str:
        server = make_server(port=0, bug=bug, missing_capability=missing_capability)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return server.url

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


@pytest.fixture
def fixed_measurement_clock(monkeypatch):
    """Keep byte equality assertions meaningful without changing deadlines or polling."""
    monkeypatch.setattr("agent_eval.runner.perf_counter", lambda: 1.0)
