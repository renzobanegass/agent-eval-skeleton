"""A stand-in for `codex exec --json`.

Reads the prompt from stdin (the example passes `-`), finds the bridge URL in the
`-c mcp_servers.report.args=[...]` override, calls the MCP tools through the
bridge and prints `thread.started`, `turn.started`, `item.*` and `turn.completed`
JSONL events in the shape Codex 0.167 prints (`agent_message`, `mcp_tool_call`,
and one `command_execution` when FAKE_CODEX_SHELL is set). The "model" is
`script.run_script`. FAKE_CODEX_MODE=fail ends the turn with `turn.failed`.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from script import run_script  # noqa: E402


def _emit(obj: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def main(argv: list[str]) -> int:
    if "--version" in argv:
        print("fake-codex 0.0 (test double)")
        return 0
    bridge = None
    for arg in argv:
        if arg.startswith("mcp_servers.report.args="):
            bridge = json.loads(arg.partition("=")[2])[1]
    assert bridge, "no bridge url in the mcp_servers override"
    prompt = sys.stdin.read()
    _, _, body = prompt.partition("# Task\n\n")
    task, _, context_json = body.partition("\n\nContext (JSON): ")
    context = json.loads(context_json or "{}")
    counter = [0]
    _emit({"type": "thread.started", "thread_id": "fake-thread"})
    _emit({"type": "turn.started"})
    _emit(
        {
            "type": "item.completed",
            "item": {"id": "item_0", "type": "agent_message", "text": "Working on it."},
        }
    )
    if os.environ.get("FAKE_CODEX_SHELL"):
        item = {
            "id": "item_sh",
            "type": "command_execution",
            "command": "/bin/zsh -lc ls",
            "status": "in_progress",
        }
        _emit({"type": "item.started", "item": {**item, "aggregated_output": "", "exit_code": None}})
        _emit(
            {
                "type": "item.completed",
                "item": {**item, "status": "completed", "aggregated_output": "report.md\n", "exit_code": 0},
            }
        )

    def call_tool(name: str, args: dict[str, Any]) -> str:
        counter[0] += 1
        item_id = f"item_{counter[0]}"
        base = {"id": item_id, "type": "mcp_tool_call", "server": "report", "tool": name, "arguments": args}
        _emit(
            {"type": "item.started", "item": {**base, "result": None, "error": None, "status": "in_progress"}}
        )
        request = urllib.request.Request(
            f"{bridge}/tool",
            data=json.dumps({"name": name, "arguments": args}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request) as response:
            reply = json.loads(response.read())
        text = str(reply.get("content", ""))
        _emit(
            {
                "type": "item.completed",
                "item": {
                    **base,
                    "result": {"content": [{"type": "text", "text": text}], "structured_content": None},
                    "error": None,
                    "status": "completed",
                },
            }
        )
        return text

    final = run_script(task, context, call_tool)
    if os.environ.get("FAKE_CODEX_MODE") == "fail":
        _emit({"type": "turn.failed", "error": {"message": "fake failure"}})
        return 0
    _emit({"type": "item.completed", "item": {"id": "item_final", "type": "agent_message", "text": final}})
    _emit({"type": "turn.completed", "usage": {"input_tokens": 1, "output_tokens": 1}})
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
