# Evaluate an existing agent

Start with the evidence you have. Each step adds something you can check.

## 1. Grade traces you already have

Export OTLP/JSON from a Collector or use native JSONL events. No agent runs.

```bash
agent-eval traces import --format otel --in examples/traces/sample.json --out out/imported
agent-eval traces grade --from out/imported --fixtures examples/traces/fixtures --report out/graded
agent-eval html out/graded
```

The sample has one pass and two failures. Grade exits 1. See the
[trace mapping](traces.md) for attributes, policies and redaction.

## 2. Run a command with OpenTelemetry

Use a trusted command on a POSIX host. Run against a test account.
The child inherits your environment and can perform real actions.
The doctor probe can approve one action.

```bash
agent-eval doctor --cmd 'python my_agent.py {task}'
agent-eval run --cmd 'python my_agent.py {task}' --fixtures fixtures --timeout 30 --report out/cmd --judge none
```

The harness splits the command with Python's `shlex.split` before replacing
`{task}`. Spaces and quotes in a task stay in the argument. Omit the placeholder
to read the exact task from stdin. Only the task is passed, without fixture
context. Set `--cwd DIR` for the child. Use `--cmd-shell` only for trusted
shell templates. Leave `{task}` unquoted there. The harness expands it as a
quoted environment variable.

Each attempt gets a fresh process group and a receiver on a free loopback
port. These are the [OTLP settings](https://opentelemetry.io/docs/languages/sdk-configuration/otlp-exporter/)
the command sees. The port here is illustrative. Keep the values the harness
sets when you launch an instrumented agent.

```bash
export OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318
export OTEL_EXPORTER_OTLP_TRACES_ENDPOINT="$OTEL_EXPORTER_OTLP_ENDPOINT/v1/traces"
export OTEL_EXPORTER_OTLP_PROTOCOL=http/json
export OTEL_EXPORTER_OTLP_TRACES_PROTOCOL=http/json
export OTEL_SERVICE_NAME=agent-eval
```

With an installed SDK and a JSON-capable OTLP exporter, enable trace export
in the agent's existing configuration. For SDKs with environment-based
configuration, run for example

```bash
OTEL_TRACES_EXPORTER=otlp agent-eval doctor --cmd 'my-agent {task}'
```

The agent must already emit spans. Flush them before exit. Use uncompressed
OTLP/HTTP JSON at `/v1/traces` with a content length up to 16 MiB per batch.
The receiver cannot read gRPC or protobuf. Check your exporter. For example,
the [Python HTTP protobuf exporter](https://opentelemetry.io/docs/languages/python/exporters/)
still sends protobuf. If your SDK lacks JSON support, use a Collector file
export and step 1.

Doctor prints the span count, GenAI attribute names and whether the agent
called an MCP user tool. It exits 1 on no spans or a failed probe. A run can
still grade stdout alone. Missing spans can hide tool calls. Check doctor
before relying on a forbidden-tool check.

The harness combines all spans for the attempt in start-time and span-ID
order. It uses the [trace mapping](traces.md). By default the final answer
is stdout with trailing line breaks removed. Send logs to stderr. Use
`--final last-message` for the mapped agent reply or last model reply.
A missing answer fails the terminal check. The run records `exit_code`.
A nonzero exit is an error. At the per-attempt `--timeout` the harness kills
the process group and records a timeout finding.

## 3. Script approvals and questions with MCP

Add this stdio server once to the agent's MCP configuration. Let it inherit
`AGENT_EVAL_MCP_CONFIG`. Some clients require an explicit environment allowlist.

```json
{
  "mcpServers": {
    "user": {"command": "agent-eval", "args": ["mcp-user"]}
  }
}
```

The variable points to a temporary session file with this fixture's bindings
and a private journal path. The explicit command is
`agent-eval mcp-user --session "$AGENT_EVAL_MCP_CONFIG"`. Keep both files
private. The harness removes them after the attempt.

```yaml
cards:
  - {kind: approval, prompt_contains: Publish, respond: approve}
  - {kind: choice, prompt_contains: Channel, respond: team}
  - {kind: question, prompt_contains: Title, respond: Weekly update}
expect:
  must_ask: true
  max_cards: 3
  sequence:
    - {card: approval, answer: approve}
    - {tool_call: publish}
```

- `request_approval(action, details)` matches the combined action and details.
  Bind `approve` or `reject`. The tool returns `approved` or `rejected`.
- `ask_user(question, options?)` uses a choice binding for a nonempty list
  of options. Otherwise it uses a free-text question binding.
- A client advertising [form elicitation](https://modelcontextprotocol.io/specification/2025-11-25/client/elicitation)
  gets an `elicitation/create` request to confirm the scripted answer.
  A different answer or a decline halts the attempt.

The first matching unused binding wins. A missing binding or invalid option
leaves the card unanswered and halts the attempt with `unexpected_card`.
The transcript includes cards, answers and resolutions. Use Unix nanosecond
span times so calls sort correctly around the cards. Try the
[plain Python example](../examples/cmd_agent/README.md).

## When you need the full contract

Command runs mark replay, retries, start idempotency, delivery, live status,
state assertions and configured faults as `not_applicable`. Use the
[HTTP contract](http-contract.md) to exercise those paths.

```bash
agent-eval doctor --agent-url http://127.0.0.1:8765
agent-eval run --agent-url http://127.0.0.1:8765 --fixtures fixtures --report out/live
```
