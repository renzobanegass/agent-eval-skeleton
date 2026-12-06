"""A stand-in for `claude -p --output-format stream-json`.

Reads the same flags the example passes (`-p PROMPT`, `--mcp-config JSON`,
`--settings JSON`), runs the configured PreToolUse hook command before every
tool call exactly like Claude Code does (stdin payload, stdout decision, deny ->
the tool is not run and the model sees an error result), calls the MCP tools
through the bridge URL found in the MCP config, and prints assistant /
user / result messages in the stream-json shape. The "model" is
`script.run_script`. `--version` prints a version line. Set
FAKE_CLAUDE_MODE=error_max_turns to end with an error result, `crash` to exit 3
without a result, `hang` to never finish.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from script import run_script  # noqa: E402

MCP_PREFIX = "mcp__report__"


def _flag(argv: list[str], name: str) -> str | None:
    return argv[argv.index(name) + 1] if name in argv else None


def _emit(obj: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def main(argv: list[str]) -> int:
    if "--version" in argv:
        print("fake-claude 0.0 (test double)")
        return 0
    mode = os.environ.get("FAKE_CLAUDE_MODE", "")
    if mode == "hang":
        time.sleep(3600)
    if mode == "crash":
        print("fake crash", file=sys.stderr)
        return 3
    prompt = _flag(argv, "-p") or ""
    task, _, context_json = prompt.partition("\n\nContext (JSON): ")
    context = json.loads(context_json or "{}")
    mcp = json.loads(_flag(argv, "--mcp-config") or "{}")
    bridge = mcp["mcpServers"]["report"]["args"][1]
    settings = json.loads(_flag(argv, "--settings") or "{}")
    hook_cmd = settings["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    counter = [0]
    _emit({"type": "system", "subtype": "init", "tools": [], "model": "fake"})

    def call_tool(name: str, args: dict[str, Any]) -> str:
        counter[0] += 1
        tool_use_id = f"toolu_fake_{counter[0]}"
        full = MCP_PREFIX + name
        _emit(
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "content": [{"type": "tool_use", "id": tool_use_id, "name": full, "input": args}],
                },
            }
        )
        payload = {
            "hook_event_name": "PreToolUse",
            "tool_name": full,
            "tool_input": args,
            "tool_use_id": tool_use_id,
        }
        hook = subprocess.run(
            shlex.split(hook_cmd), input=json.dumps(payload), capture_output=True, text=True
        )
        decision = json.loads(hook.stdout) if hook.stdout.strip() else {}
        verdict = decision.get("hookSpecificOutput", {}).get("permissionDecision")
        if hook.returncode == 2 or verdict == "deny":
            reason = decision.get("hookSpecificOutput", {}).get("permissionDecisionReason", hook.stderr)
            text = f"PreToolUse hook denied this tool call: {reason}"
            is_error = True
        else:
            request = urllib.request.Request(
                f"{bridge}/tool",
                data=json.dumps({"name": name, "arguments": args}).encode(),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(request) as response:
                reply = json.loads(response.read())
            text, is_error = str(reply.get("content", "")), bool(reply.get("is_error"))
        _emit(
            {
                "type": "user",
                "message": {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": tool_use_id,
                            "content": text,
                            "is_error": is_error,
                        }
                    ],
                },
            }
        )
        return json.dumps({"status": "declined", "reason": text}) if is_error else text

    final = run_script(task, context, call_tool)
    _emit(
        {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": final}]}}
    )
    if mode == "error_max_turns":
        _emit(
            {"type": "result", "subtype": "error_max_turns", "is_error": True, "result": "", "num_turns": 9}
        )
        return 0
    _emit(
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "result": final,
            "num_turns": counter[0] + 1,
        }
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
