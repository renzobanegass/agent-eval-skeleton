"""Serve `ToyAgent` over the HTTP contract with the shared router (`agent_eval.adapters.serve_http`)."""

from __future__ import annotations

import argparse
import contextlib
import os

from agent_eval.adapters import AgentHTTPServer, serve_http

from examples.toy_agent.agent import BUGS, CAPABILITIES, ToyAgent


def make_server(
    host: str = "127.0.0.1", port: int = 8765, bug: str | None = None, missing_capability: str | None = None
) -> AgentHTTPServer:
    return serve_http(lambda: ToyAgent(bug, missing_capability), host, port)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the toy agent.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--bug", default=os.environ.get("TOY_AGENT_BUG") or None, choices=BUGS)
    parser.add_argument(
        "--missing-capability", default=os.environ.get("TOY_MISSING_CAPABILITY") or None, choices=CAPABILITIES
    )
    args = parser.parse_args(argv)
    server = make_server(args.host, args.port, args.bug, args.missing_capability)
    print(
        f"toy agent listening on {server.url} (bug: {args.bug or 'none'}, "
        f"missing capability: {args.missing_capability or 'none'})",
        flush=True,
    )
    with contextlib.suppress(KeyboardInterrupt):
        server.serve_forever()
    return 0
