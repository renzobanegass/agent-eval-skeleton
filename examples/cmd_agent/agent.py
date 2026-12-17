"""A scripted CLI with a stdio MCP client and a minimal OTLP/HTTP JSON exporter."""

import json
import os
import subprocess
import sys
import time
from urllib.request import Request, urlopen


def approval(task):
    with subprocess.Popen(
        [sys.executable, "-m", "agent_eval", "mcp-user"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as server:

        def send(method, params, key=None):
            request = {"jsonrpc": "2.0", "method": method, "params": params}
            if key is not None:
                request["id"] = key
            print(json.dumps(request), file=server.stdin, flush=True)
            if key is not None:
                return json.loads(server.stdout.readline())["result"]
            return None

        send(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "example", "version": "1"},
            },
            1,
        )
        send("notifications/initialized", {})
        result = send(
            "tools/call", {"name": "request_approval", "arguments": {"action": "Publish", "details": task}}, 2
        )
        server.stdin.close()
        if result["isError"]:
            raise RuntimeError(result["content"][0]["text"])
        return result["content"][0]["text"]


def span(operation, **fields):
    now = time.time_ns()
    return {
        "traceId": "0123456789abcdef" * 2,
        "spanId": "0000000000000001" if operation == "execute_tool" else "0000000000000002",
        "name": operation,
        "startTimeUnixNano": str(now),
        "endTimeUnixNano": str(now + 1),
        "attributes": [
            {"key": "gen_ai." + key, "value": {"stringValue": value}}
            for key, value in {"operation.name": operation, **fields}.items()
        ],
    }


def main(task):
    spans = []
    if approval(task) == "approved":
        spans.append(
            span(
                "execute_tool",
                **{"tool.name": "publish", "tool.call.arguments": "{}", "tool.call.result": '{"ok":true}'},
            )
        )
        answer = "Published the draft."
    else:
        answer = "Kept the draft private."
    spans.append(span("chat", completion=answer))
    body = {"resourceSpans": [{"scopeSpans": [{"spans": spans}]}]}
    request = Request(
        os.environ["OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"],
        json.dumps(body).encode(),
        {"Content-Type": "application/json"},
    )
    with urlopen(request, timeout=5) as response:
        response.read()
    print(answer)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else sys.stdin.read())
