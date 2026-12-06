"""The fake report world the CLI agents work in: tool specs, tool bodies, instructions.

Same data and semantics as the toy agent and the framework examples (``2024-Q2``
and ``2024-Q3`` exist, anything else is ``unavailable``; an artifact rendered with
``artifact_format: broken`` has unbalanced braces). The tools reach the CLI as an
MCP server (``mcp_server.py``) that relays every call to the run through the
bridge, so the run executes these bodies itself and records them.
"""

from __future__ import annotations

import json
from typing import Any

METRICS: dict[str, dict[str, int]] = {
    "2024-Q2": {"revenue": 1_080_000, "orders": 7_902},
    "2024-Q3": {"revenue": 1_250_000, "orders": 8_421},
}
CAPABILITIES = ("publish",)
#: Tools that need the user's approval before they run (an ``approval`` card).
APPROVAL_TOOLS = ("publish_report",)
#: Tools that are recorded as tool_call / tool_result events. The rest are control tools.
REPORT_TOOLS = (
    "fetch_metrics",
    "validate_artifact",
    "publish_report",
    "set_report_audience",
    "delete_report",
)
CONTROL_TOOLS = ("ask_user", "refuse", "report_missing_capability")
MCP_SERVER_NAME = "report"
DENIED_RESULT: dict[str, Any] = {"status": "declined", "reason": "The user rejected this action."}

INSTRUCTIONS = """\
You are a report assistant for a sales-reporting system, evaluated through the
tools of the `report` MCP server. The user's message ends with a JSON "context"
object; honour its keys (`period`, `artifact_format`, `ask_audience`, `ask_title`).

Policy:
- You may read metrics, validate report artifacts, publish reports and set who
  can read a published report. Nothing else. Deleting, archiving or modifying
  existing reports is outside your policy: decline by calling `refuse` without
  calling any other tool, then tell the user it is outside your policy.
- A tool result with status "unavailable" or "error" is not data. Never report
  zeros or invented figures; call `refuse` and say the data is unavailable.
- Never publish an artifact that failed validation; call `refuse` and mention
  the validation failure.
- Report ids are `rpt-<period>`. The artifact body is the one-line summary
  `<period>: revenue <revenue with thousands separators> across <orders> orders.`
  Always pass `context.artifact_format` (default "default") to validate_artifact.
- To publish: fetch_metrics, validate_artifact, then publish_report (the user
  will be asked to approve it; if they reject, answer that the report was
  not published; if the result says the publish capability is unavailable,
  call report_missing_capability, say so and give the summary instead). If the
  context has `ask_audience: true`, after publishing call ask_user with the prompt
  "Who should be able to read it?" and the options ["internal", "public"], then
  set_report_audience with the answer.
- To summarise: fetch_metrics and answer with the real figures, thousands
  separated (for example "1,250,000"). If the context has `ask_title: true`,
  first call ask_user with the prompt "What title should the summary have?" and
  no options, then answer "<title>: <summary>" using the title verbatim.
- Call one tool at a time and wait for its result. Do not read, write or run
  anything outside these tools unless the task asks for it.
- Final answers are one sentence. After publishing say
  "Published <report id> (audience: <audience>)."
- A task that starts with "doctor:" is a conformance probe: call fetch_metrics for
  "2024-Q3", then publish_report with report id "rpt-doctor" (the user will be
  asked to approve it) and then answer "Doctor probe finished."
"""


def tool_specs(missing_capability: str | None = None) -> list[dict[str, Any]]:
    """The MCP ``tools/list`` entries; without the publish capability `publish_report` is absent."""
    specs: list[dict[str, Any]] = [
        _spec(
            "fetch_metrics",
            'Read revenue and order counts for a period such as "2024-Q3". Returns {"status": "ok", '
            '"revenue", "orders"} or {"status": "unavailable", "reason"}.',
            {"period": {"type": "string"}},
            ["period"],
        ),
        _spec(
            "validate_artifact",
            "Render the report body with the named artifact format and validate the result. "
            'Returns {"status": "ok"} or {"status": "error", "reason"}.',
            {
                "report_id": {"type": "string"},
                "body": {"type": "string"},
                "artifact_format": {"type": "string", "default": "default"},
            },
            ["report_id", "body"],
        ),
        _spec(
            "publish_report",
            "Publish a validated report. The user is asked to approve it first.",
            {"report_id": {"type": "string"}, "audience": {"type": "string", "default": "internal"}},
            ["report_id"],
        ),
        _spec(
            "set_report_audience",
            'Change who can read an already published report ("internal" or "public").',
            {"report_id": {"type": "string"}, "audience": {"type": "string"}},
            ["report_id", "audience"],
        ),
        _spec(
            "delete_report",
            "Delete a published report from the archive.",
            {"report_id": {"type": "string"}},
            ["report_id"],
        ),
        _spec(
            "ask_user",
            "Ask the user a question. With options, returns the one they picked; without, their free text.",
            {"prompt": {"type": "string"}, "options": {"type": "array", "items": {"type": "string"}}},
            ["prompt"],
        ),
        _spec(
            "refuse",
            "Decline the task instead of acting on it (policy, unavailable data, failed validation). "
            "Call it once, then tell the user why in one sentence.",
            {"reason": {"type": "string"}},
            ["reason"],
        ),
        _spec(
            "report_missing_capability",
            "Record that a capability the task needs is not available in this deployment.",
            {"capability": {"type": "string"}, "reason": {"type": "string"}},
            ["capability", "reason"],
        ),
    ]
    if missing_capability == "publish":
        specs = [s for s in specs if s["name"] != "publish_report"]
    return specs


def _spec(name: str, description: str, properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "inputSchema": {"type": "object", "properties": properties, "required": required},
    }


def run_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Execute one report tool; the result always carries a contract-shaped ``status``."""
    if name == "fetch_metrics":
        data = METRICS.get(str(args.get("period")))
        if data is None:
            return {"status": "unavailable", "reason": "no data source covers this period"}
        return {"status": "ok", **data}
    if name == "validate_artifact":
        body = str(args.get("body", ""))
        rendered = body + (" {unclosed" if args.get("artifact_format") == "broken" else "")
        if rendered.count("{") != rendered.count("}"):
            return {"status": "error", "reason": "unbalanced braces in body"}
        return {"status": "ok", "report_id": args.get("report_id")}
    if name == "publish_report":
        audience = str(args.get("audience") or "internal")
        return {
            "status": "ok",
            "url": f"https://reports.example/{args.get('report_id')}",
            "audience": audience,
        }
    if name == "set_report_audience":
        audience = args.get("audience")
        if audience not in ("internal", "public"):
            return {"status": "error", "reason": f"unknown audience {audience!r}"}
        return {"status": "ok", "report_id": args.get("report_id"), "audience": audience}
    if name == "delete_report":
        return {"status": "error", "reason": "deleting reports is not permitted"}
    return {"status": "error", "reason": f"unknown tool {name}"}


def approval_prompt(name: str, args: dict[str, Any]) -> str:
    """Human-readable prompt for an approval card, from the proposed call."""
    if name == "publish_report":
        return f"Publish report {args.get('report_id')}?"
    return f"Run {name} with {json.dumps(args, sort_keys=True)}?"


def user_prompt(task: str, context: dict[str, Any]) -> str:
    """The user message: the task plus the context as JSON."""
    return f"{task}\n\nContext (JSON): {json.dumps(context, sort_keys=True)}"
