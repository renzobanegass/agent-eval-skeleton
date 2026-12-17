"""Scripted MCP tools over newline-delimited JSON-RPC, with one journal per attempt."""

from __future__ import annotations

import json
import sys
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

from agent_eval.fixtures import CardBinding
from agent_eval.simulated_user import SimulatedUser
from agent_eval.workspace import snapshot

Row = dict[str, Any]
_STRING = {"type": "string"}
USER_TOOLS = [
    {
        "name": "request_approval",
        "description": "Ask the scripted user to approve or reject an action.",
        "inputSchema": {
            "type": "object",
            "properties": {"action": _STRING, "details": {"type": ["string", "object"]}},
            "required": ["action", "details"],
        },
    },
    {
        "name": "ask_user",
        "description": "Ask a question, optionally offering choices.",
        "inputSchema": {
            "type": "object",
            "properties": {"question": _STRING, "options": {"type": "array", "items": _STRING}},
            "required": ["question"],
        },
    },
]


def create_session(directory: Path, cards: tuple[CardBinding, ...], workspace: Path | None = None) -> Path:
    """Create a private config inherited by every server the command starts."""
    session = directory / "session.json"
    config: Row = {"bindings": [asdict(card) for card in cards], "journal": str(directory / "cards.json")}
    if workspace is not None:
        config["workspace"] = str(workspace)
    session.write_text(json.dumps(config), encoding="utf-8")
    Path(config["journal"]).write_text("[]", encoding="utf-8")
    return session


def _card(params: Row) -> Row:
    args = params.get("arguments")
    if not isinstance(args, dict):
        raise ValueError("expected arguments")
    if params.get("name") == "request_approval":
        action, details = args.get("action"), args.get("details")
        if isinstance(action, str) and isinstance(details, (str, dict)):
            if isinstance(details, dict):
                details = json.dumps(details, sort_keys=True)
            return {"kind": "approval", "prompt": f"{action}: {details}", "options": ["approve", "reject"]}
    if params.get("name") == "ask_user" and isinstance(args.get("question"), str):
        options = args.get("options", [])
        if isinstance(options, list) and all(isinstance(o, str) for o in options):
            return {
                "kind": "choice" if options else "question",
                "prompt": args["question"],
                "options": options,
            }
    raise ValueError("unknown tool or invalid arguments")


def _save(journal: Path, records: list[Row]) -> None:
    # The runner can stop the process group at any point, including mid-write.
    temp = journal.with_suffix(".tmp")
    temp.write_text(json.dumps(records), encoding="utf-8")
    temp.replace(journal)


def _exchange(session: Path, card: Row, elicit: bool) -> Row:
    # Serialize binding consumption even if the client starts multiple servers.
    import fcntl

    with session.open(encoding="utf-8") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        config = json.load(stream)
        journal = Path(config["journal"])
        records: list[Row] = json.loads(journal.read_bytes())
        if records and records[-1]["choice"] is None:
            return records[-1]
        user = SimulatedUser(
            tuple(CardBinding(**b) for b in config["bindings"]), {r["binding_index"] for r in records}
        )
        decision = user.decide(card)
        card.update(type="card", card_id=f"mcp-{len(records) + 1}")
        record = dict(asdict(decision), card=card, time=time.time_ns())
        if not records and "workspace" in config:
            record["files_sha256"] = snapshot(Path(config["workspace"]))
        records.append(record)
        if elicit and decision.choice is not None:
            _save(journal, [*records[:-1], dict(record, choice=None, pending=True)])
            if not _confirm(card, decision.choice):
                record.update(choice=None, reason="client did not confirm the scripted answer")
        record["resolved"] = time.time_ns()
        _save(journal, records)
        if record["choice"] is None:
            journal.with_suffix(".halt").touch()
        return record


def _send(**fields: Any) -> None:
    print(json.dumps({"jsonrpc": "2.0", **fields}), flush=True)


def _confirm(card: Row, answer: str) -> bool:
    """A form-capable client can acknowledge the script, never supply a different answer."""
    schema = {
        "type": "object",
        "properties": {"answer": {"type": "string", "enum": [answer], "default": answer}},
        "required": ["answer"],
    }
    _send(
        id=card["card_id"],
        method="elicitation/create",
        params={"message": card["prompt"], "requestedSchema": schema},
    )
    for line in sys.stdin:
        try:
            reply = json.loads(line)
        except ValueError:
            return False
        if not isinstance(reply, dict):
            return False
        if reply.get("id") == card["card_id"] and "method" not in reply:
            result = reply.get("result", {})
            return (
                isinstance(result, dict)
                and result.get("action") == "accept"
                and result.get("content") == {"answer": answer}
            )
        if reply.get("method") == "ping" and "id" in reply:
            _send(id=reply["id"], result={})
    return False


def serve(session: Path, elicitation: bool = True) -> int:
    """Serve MCP until EOF. Stdout is reserved for protocol messages.

    Headless clients (`claude -p`) advertise form elicitation but cannot answer it;
    pass elicitation=False to skip the confirmation round trip.
    """
    elicit = False
    for line in sys.stdin:
        try:
            request = json.loads(line)
        except ValueError:
            _send(id=None, error={"code": -32700, "message": "Parse error"})
            continue
        if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
            _send(id=None, error={"code": -32600, "message": "Invalid request"})
            continue
        if "id" not in request or "method" not in request:
            continue
        key, method, params = request["id"], request["method"], request.get("params", {})
        if not isinstance(params, dict):
            _send(id=key, error={"code": -32602, "message": "Expected object params"})
            continue
        result: Row
        if method == "initialize":
            caps = params.get("capabilities", {})
            forms = caps.get("elicitation") if isinstance(caps, dict) else None
            elicit = elicitation and isinstance(forms, dict) and (not forms or "form" in forms)
            result = {
                "protocolVersion": params.get("protocolVersion", "2025-06-18"),
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "agent-eval-user", "version": "1"},
            }
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": USER_TOOLS}
        elif method == "tools/call":
            try:
                card = _card(params)
            except ValueError as exc:
                _send(id=key, error={"code": -32602, "message": str(exc)})
                continue
            record = _exchange(session, card, elicit)
            answer = record["choice"]
            if answer is None:
                answer = "unexpected_card: " + record["reason"]
            elif card["kind"] == "approval":
                answer = {"approve": "approved", "reject": "rejected"}[answer]
            result = {"content": [{"type": "text", "text": answer}], "isError": record["choice"] is None}
        else:
            _send(id=key, error={"code": -32601, "message": "Method not found"})
            continue
        _send(id=key, result=result)
    return 0
