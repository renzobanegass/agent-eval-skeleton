"""Run `codex exec --json` and report its items to the harness as GenAI spans.

Codex's own traces describe its internals, not tool calls with arguments, so this
adapter maps the public JSONL event stream instead: command_execution -> shell,
file_change -> apply_patch, mcp_tool_call -> the MCP tool name. The last agent
message goes to stdout as the final answer.
"""

import json
import secrets
import subprocess
import sys
import time
from collections.abc import Iterable
from typing import Any

from agent_eval.coding_agents.telemetry import attr, cli_version, export, usage_span


def translate(lines: Iterable[str]) -> tuple[list[dict[str, Any]], str]:
    """Collect completed tool spans and the last reply from Codex JSONL."""
    trace_id = secrets.token_hex(16)
    started: dict[str | None, int] = {}
    spans: list[dict[str, Any]] = []
    final = ""
    model = None
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") in ("thread.started", "turn.started", "turn.completed"):
            model = event.get("model", model)
        if event.get("type") == "turn.completed" and isinstance(raw := event.get("usage"), dict):
            spans.append(
                usage_span(
                    {
                        **raw,
                        "model": raw.get("model", model),
                        "reasoning_tokens": raw.get("reasoning_output_tokens", raw.get("reasoning_tokens")),
                    },
                    trace_id,
                )
            )
        if not isinstance(event.get("item"), dict):
            continue
        item = event["item"]
        now = time.time_ns()
        if event.get("type") == "item.started":
            started[item.get("id")] = now
        if event.get("type") != "item.completed":
            continue
        kind = item.get("type")
        if kind == "agent_message":
            final = item.get("text", "")
            continue
        if kind == "mcp_tool_call":
            name, args, result = item.get("tool", ""), item.get("arguments"), item.get("result")
        elif kind == "command_execution":
            name, args, result = "shell", {"command": item.get("command")}, item.get("aggregated_output")
        elif kind == "file_change":
            name, args, result = "apply_patch", {"changes": item.get("changes")}, item.get("status")
        else:
            continue
        attrs = [
            attr("gen_ai.operation.name", "execute_tool"),
            attr("gen_ai.tool.name", name),
            attr("gen_ai.tool.call.id", item.get("id", "")),
            attr("gen_ai.tool.call.arguments", args if args is not None else {}),
        ]
        if result is not None:
            attrs.append(attr("gen_ai.tool.call.result", result))
        spans.append(
            {
                "traceId": trace_id,
                "spanId": secrets.token_hex(8),
                "name": f"execute_tool {name}",
                "kind": 1,
                "startTimeUnixNano": str(started.get(item.get("id"), now)),
                "endTimeUnixNano": str(now),
                "attributes": attrs,
            }
        )
    return spans, final


def main(argv: list[str]) -> int:
    """Forward spans to the harness and preserve the CLI exit status."""
    with subprocess.Popen(
        ["codex", "exec", "--json", *argv], stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True
    ) as proc:
        assert proc.stdout is not None
        spans, final = translate(proc.stdout)
        code = proc.wait()
    export("codex", spans, name="Codex CLI", version=cli_version("codex"))
    print(final)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
