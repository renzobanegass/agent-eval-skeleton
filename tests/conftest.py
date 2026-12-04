from __future__ import annotations

import threading
from collections.abc import Iterator

import pytest

from examples.toy_agent.server import make_server


@pytest.fixture
def toy_agent() -> Iterator[object]:
    """Start a toy agent on a free port in a thread; yields a factory keyed by bug."""
    servers = []

    def start(bug: str | None = None) -> str:
        server = make_server(port=0, bug=bug)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return f"http://127.0.0.1:{server.server_address[1]}"

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()
