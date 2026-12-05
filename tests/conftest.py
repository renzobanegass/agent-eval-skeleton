from __future__ import annotations

import threading
from collections.abc import Iterator

import pytest

from examples.toy_agent.server import make_server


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
