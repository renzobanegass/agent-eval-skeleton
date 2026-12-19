"""Read Collector exports or native event lines into redacted transcripts."""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict, deque
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agent_eval.judge import credential_check
from agent_eval.redact import redact
from agent_eval.transcript import Transcript
from agent_eval.usage import combine, span_usage

Row = dict[str, Any]


def _objects(items: Any) -> Iterator[Row]:
    if isinstance(items, list):
        yield from (item for item in items if isinstance(item, dict))


def _value(value: Any) -> Any:
    if not isinstance(value, dict):
        return value
    for key in ("stringValue", "boolValue", "intValue", "doubleValue", "bytesValue"):
        if key in value:
            scalar = value[key]
            if key == "intValue" and isinstance(scalar, str):
                try:
                    return int(scalar)
                except ValueError:
                    return None
            return scalar
    if isinstance(array := value.get("arrayValue"), dict):
        items = array.get("values")
        return [_value(item) for item in items] if isinstance(items, list) else []
    if isinstance(mapping := value.get("kvlistValue"), dict):
        return _attributes(mapping.get("values"))
    return None


def _attributes(items: Any) -> Row:
    return {a["key"]: _value(a.get("value")) for a in _objects(items) if isinstance(a.get("key"), str)}


def _decode(value: Any) -> Any:
    if isinstance(value, str) and value.lstrip().startswith(("[", "{")):
        try:
            return json.loads(value)
        except ValueError:
            pass
    return value


def _texts(value: Any, role: str) -> Iterator[str]:
    if isinstance(value, list):
        for part in value:
            yield from _texts(part, role)
    elif isinstance(value, dict) and value.get("role", role) == role:
        for key in ("parts", "content", "text", "message"):
            if key in value:
                parts = list(_texts(value[key], role))
                if parts:
                    yield "\n".join(parts)
                break
    elif isinstance(value, str) and value:
        yield value


def _message_texts(value: Any, role: str) -> Iterator[str]:
    # Some SDKs put a JSON-encoded message in each string of an OTLP array.
    value = _decode(value)
    for item in value if isinstance(value, list) else [value]:
        yield from _texts(_decode(item), role)


def _messages(span: Row, attrs: Row, role: str) -> list[str]:
    keys = (
        ("gen_ai.input.messages", "gen_ai.prompt")
        if role == "user"
        else ("gen_ai.output.messages", "gen_ai.completion")
    )
    for key in keys:
        if texts := list(_message_texts(attrs.get(key), role)):
            return texts
    messages: list[str] = []
    for event in _objects(span.get("events")):
        fields = _attributes(event.get("attributes"))
        for key in keys:
            if key in fields:
                messages.extend(_message_texts(fields[key], role))
                break
        else:
            if event.get("name") in keys:
                messages.extend(_texts(fields, role))
                for name in sorted(fields):
                    if name.startswith(str(event["name"]) + ".") and name.endswith(".content"):
                        prefix = name.removesuffix(".content")
                        if fields.get(prefix + ".role", role) == role:
                            messages.extend(_texts(fields[name], role))
                messages.extend(_message_texts(_value(event.get("body")), role))
    return messages


def attribute_hash(key: str, value: Any) -> str:
    """Allow equality matching without persisting arbitrary production metadata."""
    data = json.dumps([key, value], sort_keys=True)
    return hashlib.sha256(data.encode()).hexdigest()


@dataclass
class _Trace:
    usage: Row = field(default_factory=dict)
    task: str = ""
    events: list[Row] = field(default_factory=list)
    attributes: set[str] = field(default_factory=set)
    warnings: list[str] = field(default_factory=list)

    def remember(self, attrs: Row) -> None:
        self.attributes.update(attribute_hash(k, v) for k, v in attrs.items() if v is not None)

    def tool(self, attrs: Row) -> None:
        common = {}
        for key, field_name in (("gen_ai.tool.name", "name"), ("gen_ai.tool.call.id", "call_id")):
            if attrs.get(key):
                common[field_name] = attrs[key]
        if "name" not in common:
            self.warnings.append("missing tool name")
        call = {"type": "tool_call", **common}
        if "gen_ai.tool.call.arguments" in attrs:
            call["args"] = _decode(attrs["gen_ai.tool.call.arguments"])
        else:
            self.warnings.append("missing tool arguments")
        self.events.append(call)
        if "gen_ai.tool.call.result" in attrs:
            output = _decode(attrs["gen_ai.tool.call.result"])
            self.events.append({"type": "tool_result", **common, "output": output})
        else:
            self.warnings.append("missing tool result")


def _start(span: Row) -> int:
    try:
        return int(str(span.get("startTimeUnixNano")))
    except ValueError:
        return -1


def otel_spans(rows: Iterable[Row]) -> Iterator[tuple[Row, Row]]:
    """Yield spans with resource attributes across Collector batches."""
    for row in rows:
        for resource in _objects(row.get("resourceSpans")):
            info = resource.get("resource")
            attrs = _attributes(info.get("attributes")) if isinstance(info, dict) else {}
            for scope in _objects(resource.get("scopeSpans")):
                for span in _objects(scope.get("spans")):
                    yield span, attrs


def gen_ai_keys(span: Row, resource: Row) -> set[str]:
    """Collect diagnostic names without exposing attribute values."""
    keys = set(resource) | set(_attributes(span.get("attributes")))
    for event in _objects(span.get("events")):
        keys.update(_attributes(event.get("attributes")))
        keys.add(str(event.get("name", "")))
    return {key for key in keys if key.startswith("gen_ai.")}


def map_spans(spans: list[tuple[Row, Row]], cards: Iterable[tuple[int, Row]] = ()) -> _Trace:
    """Map one recording, interleaving local card exchanges before finalization."""
    trace = _Trace()
    pending = deque(sorted(cards, key=lambda item: item[0]))
    calls: list[Row] = []
    totals: list[Row] = []
    sessions: list[Row] = []
    models: list[Row] = []
    seen: set[tuple[str, str]] = set()
    root_output = ""
    last_message: Row | None = None
    spans.sort(key=lambda item: (_start(item[0]), str(item[0].get("spanId", ""))))
    for span, resource_attrs in spans:
        while pending and pending[0][0] <= _start(span):
            trace.events.append(pending.popleft()[1])
        if _start(span) < 0 or not span.get("spanId"):
            trace.warnings.append("missing span id or start time")
        attrs = _attributes(span.get("attributes"))
        trace.remember(resource_attrs)
        trace.remember(attrs)
        op = attrs.get("gen_ai.operation.name")
        evidence = span_usage(attrs)
        key = (str(span.get("traceId")), str(span.get("spanId")))
        if evidence and (not span.get("spanId") or key not in seen):
            seen.add(key)
            if attrs.get("agent_eval.usage.total") == "true":
                sessions.append(evidence)
            elif set(evidence) == {"model"}:
                models.append(evidence)
            elif op == "invoke_agent":
                totals.append(evidence)
            else:
                calls.append(evidence)
        if op == "execute_tool":
            trace.tool(attrs)
        elif op in ("chat", "invoke_agent", "text_completion", "generate_content"):
            if not trace.task:
                trace.task = next(iter(_messages(span, attrs, "user")), "")
            output = "\n".join(_messages(span, attrs, "assistant"))
            if output and op == "invoke_agent" and not root_output:
                root_output = output
            elif output:
                last_message = {"type": "message", "text": output}
                trace.events.append(last_message)
        else:
            trace.warnings.append("ignored unknown operation")
    while pending:
        trace.events.append(pending.popleft()[1])
    if last_message and (not root_output or last_message["text"] == root_output):
        trace.events = [event for event in trace.events if event is not last_message]
        root_output = last_message["text"]
    if root_output:
        trace.events.append({"type": "final", "text": root_output})
    # Whole-session CLI totals supersede native spans. A root agent span may
    # report just the cost, leaving token counters on individual chat spans.
    trace.usage = combine(sessions) if sessions else combine(calls) | combine(totals)
    if not sessions and not any("model" in r for r in totals + calls):
        trace.usage.update(combine(models))
    return trace


def _otel(rows: Iterable[Row]) -> dict[str, _Trace]:
    groups: dict[str, list[tuple[Row, Row]]] = defaultdict(list)
    for span, attrs in otel_spans(rows):
        trace_id = span.get("traceId")
        groups[trace_id if isinstance(trace_id, str) else ""].append((span, attrs))
    traces = {key: map_spans(spans) for key, spans in groups.items()}
    if "" in traces:
        traces[""].warnings.insert(0, "missing trace id")
    return traces


def _jsonl(rows: Iterable[Row]) -> dict[str, _Trace]:
    traces: dict[str, _Trace] = defaultdict(_Trace)
    for row in rows:
        trace = traces[str(row.pop("trace_id", row.pop("run_id", "default")))]
        attrs = row.pop("attributes", {})
        if isinstance(attrs, dict):
            trace.remember(attrs)
        task = row.pop("task", "")
        if isinstance(task, str) and task:
            trace.task = trace.task or task
        if row.get("type") == "message" and row.get("role") == "user":
            trace.task = trace.task or str(row.get("text", ""))
        elif isinstance(row.get("type"), str):
            trace.events.append(row)
        else:
            trace.warnings.append("ignored event without type")
    return traces


def _rows(raw: bytes, fmt: str) -> Iterator[Row]:
    if fmt == "otel":
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            pass  # Collector files can contain many newline-delimited batches.
        else:
            yield from _objects(data if isinstance(data, list) else [data])
            return
    for index, line in enumerate(raw.splitlines(), 1):
        if line.strip():
            item = json.loads(line)
            if not isinstance(item, dict):
                raise ValueError(f"expected an object on line {index}")
            yield item


def _write(path: Path, data: Row) -> None:
    path.write_text(json.dumps(redact(data), indent=2, sort_keys=True) + "\n", "utf-8")


def import_traces(source: Path, fmt: str, out: Path) -> Row:
    """Save one transcript per trace and an index with warnings and pre-redaction findings."""
    raw = source.read_bytes()
    rows = _rows(raw, fmt)
    traces = _otel(rows) if fmt == "otel" else _jsonl(rows)
    if not traces:
        raise ValueError("no traces found")
    directory = out / "transcripts"
    directory.mkdir(parents=True, exist_ok=True)
    records = []
    for trace_id, trace in sorted(traces.items()):
        key = hashlib.sha256(trace_id.encode()).hexdigest()
        for seq, event in enumerate(trace.events, 1):
            event["seq"] = seq
        transcript = Transcript(key, trace.task, trace_id or None, trace.events, usage=trace.usage)
        if not trace.task:
            trace.warnings.append("missing user message")
        if not transcript.terminal_events():
            trace.warnings.append("missing terminal event")
        else:
            transcript.ended = "done"
        check = credential_check(transcript, ())
        records.append(
            {
                "key": key,
                "trace_id": trace_id,
                "attributes": sorted(trace.attributes),
                "warnings": trace.warnings,
                "credential_error": None if check.passed else check.detail,
            }
        )
        _write(directory / f"{key}.json", transcript.to_dict())
    manifest = {"input_sha256": hashlib.sha256(raw).hexdigest(), "format": fmt, "traces": records}
    _write(out / "import.json", manifest)
    written = {record["key"] for record in records}
    for path in directory.glob("*.json"):
        if re.fullmatch("[0-9a-f]{64}", path.stem) and path.stem not in written:
            path.unlink()
    return manifest
