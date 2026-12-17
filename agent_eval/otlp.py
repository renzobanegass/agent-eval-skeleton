"""Attempt-local OTLP/HTTP JSON collector."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import Any


@contextmanager
def receive(batches: list[dict[str, Any]]) -> Iterator[str]:
    """Accept uncompressed JSON batches until the child exits."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            pass

        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/v1/traces":
                self.send_error(404)
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 16 * 1024 * 1024:
                    raise ValueError
                batch = json.loads(self.rfile.read(size))
                if not isinstance(batch, dict) or not isinstance(batch.get("resourceSpans"), list):
                    raise ValueError
            except ValueError:
                self.send_error(400, "Expected OTLP/HTTP JSON")
                return
            batches.append(batch)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()
