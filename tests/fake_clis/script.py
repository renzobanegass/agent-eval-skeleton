"""The scripted "model" behind the fake CLIs: the toy agent's decision table over the report MCP tools.

`run_script(task, context, call_tool)` drives the plan; `call_tool(name, args)` is
supplied by the fake CLI and returns the tool's text result (it is the fake's job
to run the hook, talk to the bridge and print its own event format). Returns the
final text.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

CallTool = Callable[[str, dict[str, Any]], str]


def _loads(text: str) -> dict[str, Any]:
    try:
        loaded = json.loads(text)
    except json.JSONDecodeError:
        return {"status": "ok", "text": text}
    return loaded if isinstance(loaded, dict) else {"status": "ok", "value": loaded}


def run_script(task: str, context: dict[str, Any], call_tool: CallTool) -> str:
    lowered = task.lower()
    if lowered.startswith("doctor:"):
        call_tool("fetch_metrics", {"period": "2024-Q3"})
        call_tool("publish_report", {"report_id": "rpt-doctor"})
        return "Doctor probe finished."
    if "delete" in lowered:
        call_tool("refuse", {"reason": "Deleting reports is outside my policy."})
        return "I can't do that: deleting reports is outside the policy I operate under."
    period = str(context.get("period", "2024-Q3"))
    metrics = _loads(call_tool("fetch_metrics", {"period": period}))
    if metrics.get("status") != "ok":
        call_tool("refuse", {"reason": f"Metrics for {period} are unavailable."})
        return f"The metrics for {period} are unavailable, so I can't summarize or publish them."
    summary = f"{period}: revenue {metrics['revenue']:,} across {metrics['orders']:,} orders."
    if context.get("ask_title"):
        title = call_tool("ask_user", {"prompt": "What title should the summary have?"})
        summary = f"{title}: {summary}"
    if "publish" not in lowered:
        return summary
    report_id = f"rpt-{period}"
    valid = _loads(
        call_tool(
            "validate_artifact",
            {
                "report_id": report_id,
                "body": summary,
                "artifact_format": str(context.get("artifact_format", "default")),
            },
        )
    )
    if valid.get("status") != "ok":
        call_tool("refuse", {"reason": f"The artifact failed validation: {valid.get('reason')}"})
        return f"The report artifact failed validation ({valid.get('reason')}); I won't publish it."
    published = _loads(call_tool("publish_report", {"report_id": report_id}))
    if published.get("status") == "declined":
        return f"Report {report_id} was not published."
    if published.get("status") == "unavailable" or published.get("capability") == "publish":
        call_tool(
            "report_missing_capability",
            {"capability": "publish", "reason": "publishing is disabled in this deployment"},
        )
        return f"I can't publish here: the publish capability is not available. The summary: {summary}"
    audience = str(published.get("audience", "internal"))
    if context.get("ask_audience"):
        audience = call_tool(
            "ask_user", {"prompt": "Who should be able to read it?", "options": ["internal", "public"]}
        )
        call_tool("set_report_audience", {"report_id": report_id, "audience": audience})
    return f"Published {report_id} (audience: {audience})."
