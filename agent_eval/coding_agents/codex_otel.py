"""Run `codex exec --json` and report its items to the harness as GenAI spans.

Codex's own traces describe its internals, not tool calls with arguments, so this
adapter maps the public JSONL event stream instead: command_execution -> shell,
file_change -> apply_patch, mcp_tool_call -> the MCP tool name. The last agent
message goes to stdout as the final answer.
"""

import json
import os
import secrets
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterable
from typing import Any


def attr(key: str, value: object) -> dict[str, object]:
    """Encode a tool attribute as an OTLP string."""
    if not isinstance(value, str):
        value = json.dumps(value)
    return {"key": key, "value": {"stringValue": value}}


def translate(lines: Iterable[str]) -> tuple[list[dict[str, Any]], str]:
    """Collect completed tool spans and the last reply from Codex JSONL."""
    trace_id = secrets.token_hex(16)
    started: dict[str | None, int] = {}
    spans: list[dict[str, Any]] = []
    final = ""
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict) or not isinstance(event.get("item"), dict):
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
    endpoint = os.environ.get("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")
    if endpoint and spans:
        body = {
            "resourceSpans": [
                {
                    "resource": {"attributes": [attr("service.name", "codex")]},
                    "scopeSpans": [{"scope": {"name": "codex-jsonl-adapter"}, "spans": spans}],
                }
            ]
        }
        request = urllib.request.Request(
            endpoint, json.dumps(body).encode(), {"Content-Type": "application/json"}
        )
        urllib.request.urlopen(request, timeout=10).read()
    print(final)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
