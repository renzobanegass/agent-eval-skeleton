"""Turn failed attempts into a prioritized queue with local evidence."""

from pathlib import Path

from agent_eval.artifacts import Record, _read, saved_transcript
from agent_eval.redact import redact
from agent_eval.transcript import as_text

_CAUSES = {
    "no_credential_shapes": "Sensitive data reached an event. Scrub it before emitting or logging.",
    "tool_not_called": "A forbidden tool ran. Check the policy and rejection branch before dispatch.",
    "tool_called": "The expected tool never ran. Check registration, routing and tool aliases.",
    "ids_grounded": "The reply contains an unsupported ID. Build it from recorded tool results.",
    "must_ask": "The agent guessed or skipped clarification. Ask before selecting a target.",
    "cards_seen": "The interaction differs from the script. Check card kind and order.",
    "unexpected_card": "No binding answered this card. Check the prompt, options and fixture response.",
    "outcome": "The terminal event differs from policy. Check refusal and completion routing.",
    "false_done": "The agent claimed completion without evidence. Check tool status before confirming.",
    "max_tool_calls": "The call budget was exceeded. Check retries and loop termination.",
    "error": "The attempt stopped early. Inspect the adapter exception and run doctor.",
    "timeout": "The run stalled. Check pending cards, polling and tool deadlines.",
    "replay_stable": "Replay changed prior events. Return the original journal for the requested cursor.",
    "retry_idempotent": "A retried answer changed the run. Deduplicate answers before resuming.",
    "status_consistent": "The reported status disagrees with the terminal event. Check state transitions.",
    "single_terminal_event": "Completion was missing or repeated. Check exit paths after resuming.",
    "max_cards": "Too many prompts were emitted. Check repeated clarification after resume.",
    "blocked": "Provide the missing sandbox capability before retrying.",
    "state": "The saved state differs. Check the state update after tool execution.",
    "final_contains": "Required text is missing. Check the reply template and expected sandbox data.",
    "final_not_contains": "Forbidden text reached the reply. Check output filtering.",
}


def _locations(directory: Path) -> dict[str, list[str]]:
    for parent in dict.fromkeys((directory, directory.parent, Path.cwd())):
        path = parent / "detect.json"
        if path.is_file() and not path.is_symlink():
            locations: dict[str, list[str]] = {}
            for tool in _read(path)["tools"]:
                location = tool.get("location")
                if not location and "file" in tool and "line" in tool:
                    location = f"{tool['file']}:{tool['line']}"
                if location:
                    locations.setdefault(tool["name"], []).append(location)
            return locations
    return {}


def _evidence(record: Record, check: str, detail: str) -> tuple[str, set[str]]:
    family, _, target = check.partition(":")
    events = record.get("events", [])
    tools = {e["name"] for e in events if e.get("type") in ("tool_call", "tool_result") and e.get("name")}
    selected = events
    if family in {"tool_called", "tool_not_called"}:
        tools = {target}
        selected = [
            e
            for e in events
            if e.get("type") in ("card", "card_resolved", "tool_call")
            and (family == "tool_called" or e.get("type") != "tool_call" or e.get("name") == target)
        ]
    elif family == "ids_grounded":
        identifier = detail.partition("'")[2].partition("'")[0]
        results = [e for e in events if e.get("type") == "tool_result"]
        claims = [
            e
            for e in events
            if e.get("type") in ("message", "final", "refusal") and identifier in str(e.get("text"))
        ]
        selected = results[-3:] + claims[:1]
    elif family == "no_credential_shapes":
        selected = [e for e in events if "[REDACTED:" in as_text(e)]
    elif family in {"cards_seen", "must_ask", "unexpected_card"}:
        selected = [e for e in events if e.get("type") == "card"]
    elif family in {"outcome", "final_contains", "final_not_contains", "single_terminal_event"}:
        selected = [e for e in events if e.get("type") in ("final", "refusal")]
    elif family.startswith("retry") and record.get("retries"):
        selected = record["retries"]
    elif family == "status_consistent":
        selected = [*events[-1:], {"status": record.get("status"), "terminal": record.get("terminal_flag")}]
    elif family == "state":
        selected = [{"state": record.get("state")}]
    lines = [as_text(e)[:300] for e in (selected or events)[-4:]]
    if family == "tool_not_called" and record.get("answers"):
        lines.insert(0, as_text(record["answers"][-1])[:200])
    return " | ".join(lines) or detail[:300], tools


def actions(directory: Path, report: Record) -> list[Record]:
    """List actionable checks, including runner findings and attempts with no transcript."""
    locations = _locations(directory)
    items = []
    for case in report["fixtures"]:
        if case["status"] == "pass":
            continue
        for run in case["runs"]:
            if run["status"] == "pass":
                continue
            transcript = redact(saved_transcript(directory, run["transcript"]) or {})
            failures = [(f["kind"], f["detail"], f.get("severity")) for f in run["findings"]]
            failures.extend(
                (c["name"], c["detail"], c.get("severity"))
                for v in run["verdicts"]
                for c in v["checks"]
                if not c["passed"]
            )
            if run.get("error"):
                failures.append(("error", run["error"], "error"))
            if not failures:
                blocked = [b for v in run["verdicts"] for b in v.get("blocked_by", [])]
                failures.append(("blocked", ", ".join(blocked), "soft"))
            for check, detail, severity in failures:
                family = check.partition(":")[0]
                excerpt, names = _evidence(transcript, check, detail)
                priority = (
                    0
                    if family in {"no_credential_shapes", "tool_not_called"}
                    else (1 if severity == "error" else 3 if severity == "soft" else 2)
                )
                cause = _CAUSES.get(
                    family, "Check the adapter's event sequence against the fixture and doctor."
                )
                items.append(
                    dict(
                        priority=priority,
                        fixture=case["id"],
                        attempt=run["attempt"],
                        check=check,
                        detail=detail,
                        excerpt=excerpt,
                        cause=cause,
                        locations=sorted({loc for name in names for loc in locations.get(name, [])}),
                    )
                )
    return sorted(redact(items), key=lambda x: (x["priority"], x["fixture"], x["attempt"], x["check"]))
