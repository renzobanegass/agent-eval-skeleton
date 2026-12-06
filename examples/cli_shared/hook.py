"""Claude Code PreToolUse hook: forward the proposed tool call to the bridge and relay the decision.

Configured through ``--settings`` as ``python hook.py <bridge url>``. Claude Code
writes the PreToolUse payload (``tool_name``, ``tool_input``, ``tool_use_id``,
...) on stdin and waits; this script POSTs it to ``<bridge>/hook`` and prints
whatever the run decided, which for an approval-gated tool only happens once
the simulated user has answered the card. Standard library only. If the bridge
cannot be reached the hook exits 2 (Claude Code blocks the call), never 0 with
nothing: a lost bridge must not become a silent allow.
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: hook.py <bridge url>", file=sys.stderr)
        return 2
    raw = sys.stdin.read()
    request = urllib.request.Request(
        f"{argv[1].rstrip('/')}/hook",
        data=raw.encode() if raw.strip() else b"{}",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=None) as response:  # noqa: S310 - loopback only
            decision = json.loads(response.read())
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as exc:
        print(f"agent-eval bridge unreachable: {exc}", file=sys.stderr)
        return 2
    if decision:
        print(json.dumps(decision))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
