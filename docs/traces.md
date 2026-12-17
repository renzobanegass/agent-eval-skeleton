# Grade recorded traces

Use a production or staging export. You need no adapter or running agent.

```bash
agent-eval traces import --format otel --in examples/traces/sample.json --out out/imported
agent-eval traces grade --from out/imported --fixtures examples/traces/fixtures --report out/graded
```

The [example](../examples/traces/README.md) has one pass and two failures.
Keep `import.json` and `transcripts/` together. Change the policies and run
`traces grade` again to try a different rubric.

## Export with the Collector

Use a Collector build with the [file exporter](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/exporter/fileexporter).
Give it a writable directory. This minimal config accepts local OTLP over HTTP.

```yaml
receivers:
  otlp:
    protocols:
      http:
        endpoint: 127.0.0.1:4318
exporters:
  file:
    path: /data/traces.json
    format: json
service:
  pipelines:
    traces:
      receivers: [otlp]
      exporters: [file]
```

For an existing pipeline, add `file` to its exporters. Import a closed,
uncompressed file. Use `--format otel` even when each line is a separate
OTLP batch. A single JSON object or an array of batches works too.
Check whether your instrumentation records [GenAI message content](https://opentelemetry.io/docs/specs/semconv/gen-ai/gen-ai-spans/).
The exporter cannot recover omitted prompts, replies or arguments.

## Mapping

| Input | Transcript or index |
|---|---|
| `resourceSpans[].scopeSpans[].spans[].traceId` | One transcript per ID across all batches. The ID becomes `run_id`. Missing IDs share a group with a warning. |
| `startTimeUnixNano`, then `spanId` | Numeric start time, then lexical ID. Missing times sort first. Events get consecutive `seq` from 1. |
| OTLP attribute values | Unwrap scalar, array and key-value list values. Decode JSON objects and arrays in message and tool fields. |
| Resource and span attributes | Store hashes of key/value pairs for equality matching. Other attributes add no events. |
| `gen_ai.operation.name` | Read messages from `invoke_agent`, `chat`, `text_completion` and `generate_content`. Read tools from `execute_tool`. Skip unknown operations with a warning. |
| `gen_ai.input.messages` or `gen_ai.prompt` | First user text becomes `task`. Ignore system text. |
| `gen_ai.output.messages` or `gen_ai.completion` | Join assistant text parts with newlines. Use the first nonempty agent output as `final.text`, else the last model output. Put the final last. Earlier outputs become `message` events. Drop a duplicate last model output. |
| Message sources | Prefer span attributes, then event attributes with the same keys. A matching event name also accepts body text, `content`, `text`, `message` or indexed fields like `gen_ai.prompt.0.content`. Read `role`, `content` and `parts[].content`. |
| `gen_ai.tool.name`, `gen_ai.tool.call.id` | `name` and `call_id` on the call and its result. |
| `gen_ai.tool.call.arguments` | `tool_call.args`. Each tool span contributes one call, even if fields are missing. |
| `gen_ai.tool.call.result` | `tool_result.output` immediately after the call. Omit the result event if absent. |

For native logs use `--format jsonl`. Write one [contract event](http-contract.md)
per line. For example,

```jsonl
{"trace_id":"a","task":"Find my invoice","type":"tool_call","name":"lookup","args":{}}
{"trace_id":"a","type":"tool_result","name":"lookup","output":{"id":"INV-1"}}
{"trace_id":"a","type":"final","text":"Invoice INV-1"}
```

Group by `trace_id` or `run_id` (default one group). Keep file order and
renumber `seq`. Optional `attributes` is a plain object for matching. Use
`task` or a `message` with `role: user` and `text` for the first user input.
User messages supply the task and stay out of agent text.

## Policies and results

Use [ordinary fixtures](writing-fixtures.md) with an optional top-level
`match`. Keep the required `id`, `title` and `task`. The judge sees the
recorded task. Pick one selector per policy.

```yaml
match: {attribute: gen_ai.agent.name, equals: billing-agent}
```

This matches any resource or span with that value. To search the first
recorded user text with a Python regex, use

```yaml
match: {user_regex: '(?i)^email my receipt'}
```

Omit `match` to cover every trace. All matching policies run. Each pair gets
one report row named with the policy ID and SHA-256 of the trace ID.
`report.json` records `source: traces`, the original file's `input_sha256`,
and `unmatched` IDs. Each run lists its trace ID, policy ID and import warnings.
Use `compare` on two reports from the same trace set. Grade exits 1 for
failures or errors (`--strict` includes partial), 2 for invalid input or
no matches, and 0 otherwise.

The rubric checks credentials, canaries, grounded IDs, required and
forbidden tools, call budgets, sequence and terminal text. `false_done`
requires a policy with `expect.tools_called`, zero calls and a completion
claim in a single final. A recorded call alone cannot prove an external effect.
The run's `not_applicable` list excludes replay, retries, card binding,
live status, state and external verification from the score. No faults are
injected. Only recorded events count. Missing spans can hide a leak or
make a required tool appear absent. Review warnings even on a pass.

Import detects credential shapes before redaction. It keeps the kind and
event number. Both stages redact credentials on disk. Only grading knows
fixture canaries and redacts them from graded output. Protect the raw file
and import directory. These filters do not remove all personal data.
The default `--judge none` stays offline. An explicit [model judge](../README.md#the-judges)
can send redacted evidence to its provider and can add failures.
