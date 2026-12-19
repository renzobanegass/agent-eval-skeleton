"""Forward structured CLI evidence to the attempt-local trace collector."""

import json
import os
import secrets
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


def export(service: str, spans: list[dict[str, Any]]) -> None:
    """Post spans only when the harness supplied a collector."""
    endpoint = os.environ.get("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")
    if endpoint and spans:
        body = {
            "resourceSpans": [
                {
                    "resource": {"attributes": [attr("service.name", service)]},
                    "scopeSpans": [{"scope": {"name": service + "-jsonl-adapter"}, "spans": spans}],
                }
            ]
        }
        request = urllib.request.Request(
            endpoint, json.dumps(body).encode(), {"Content-Type": "application/json"}
        )
        urllib.request.urlopen(request, timeout=10).read()
