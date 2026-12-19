"""Forward structured CLI evidence to the attempt-local trace collector."""

import json
import os
import re
import secrets
import subprocess
import time
import urllib.request
from typing import Any

from agent_eval.usage import normalize


def attr(key: str, value: object) -> dict[str, object]:
    """Encode a tool attribute as an OTLP string."""
    if not isinstance(value, str):
        value = json.dumps(value)
    return {"key": key, "value": {"stringValue": value}}


def usage_span(raw: dict[str, Any], trace_id: str, *, total: bool = False) -> dict[str, Any]:
    """Use typed OTLP counters and mark authoritative whole-session totals."""
    now = str(time.time_ns())
    attrs: list[dict[str, Any]] = [attr("gen_ai.operation.name", "chat")]
    if total:
        attrs.append(attr("agent_eval.usage.total", "true"))
    for key, value in normalize(raw).items():
        if key == "model":
            attrs.append(attr("gen_ai.response.model", value))
        elif key != "cost_source":
            encoded = {"doubleValue": value} if key == "cost_usd" else {"intValue": str(value)}
            attrs.append({"key": "gen_ai.usage." + key, "value": encoded})
    return dict(
        traceId=trace_id,
        spanId=secrets.token_hex(8),
        name="chat",
        kind=1,
        startTimeUnixNano=now,
        endTimeUnixNano=now,
        attributes=attrs,
    )


def cli_version(executable: str) -> str | None:
    """`x.y.z` from `<executable> --version`, or None when the CLI cannot say."""
    try:
        out = subprocess.run([executable, "--version"], capture_output=True, text=True, timeout=20).stdout
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    match = re.search(r"\d+\.\d+\.\d+\S*", out)
    return match.group(0) if match else None


def export(
    service: str, spans: list[dict[str, Any]], *, name: str | None = None, version: str | None = None
) -> None:
    """Post spans only when the harness supplied a collector, naming the agent for the report header."""
    endpoint = os.environ.get("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")
    if endpoint and spans:
        resource = [attr("service.name", service)]
        resource += [
            attr(key, value)
            for key, value in (("agent_eval.agent.name", name), ("agent_eval.agent.version", version))
            if value
        ]
        body = {
            "resourceSpans": [
                {
                    "resource": {"attributes": resource},
                    "scopeSpans": [{"scope": {"name": service + "-jsonl-adapter"}, "spans": spans}],
                }
            ]
        }
        request = urllib.request.Request(
            endpoint, json.dumps(body).encode(), {"Content-Type": "application/json"}
        )
        urllib.request.urlopen(request, timeout=10).read()
