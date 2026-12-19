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
to read the exact task from stdin. By default the child receives only the
task and shares the current directory across attempts. Set `--cwd DIR` to
share another directory. Use `--cmd-shell` only for trusted shell templates.
Leave `{task}` unquoted there. The harness expands it as a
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

## Coding agents

Use a sandbox and a test account with the authenticated Claude Code or
Codex CLI on PATH. Doctor and the runs spend tokens. The agent can edit
files in a temporary workspace. Start in an empty directory with Python 3.11+.

```sh
pip install agent-eval-skeleton
agent-eval init --coding-agent claude-code
```

For Codex, use `agent-eval init --coding-agent codex` instead. The package
includes both wrappers, sixteen standard and confirmation fixtures and eight
[review and test-writing cases](review-and-test-evals.md) that run separately. Run the doctor command
printed by init, then the two run commands in `AGENT_EVAL.md` from the same
directory. They use the Python environment that ran init, even when it is
inactive. Keep using `--framework` for the older in-process adapters.

With the environment active, the Claude Code commands are equivalent to

```sh
cmd="python -m agent_eval.coding_agents.claude_code {task}"
agent-eval doctor --cmd "$cmd" --workspace fresh --timeout 180
agent-eval run --cmd "$cmd" --workspace fresh --env CC_CONFIRM=0 --fixtures fixtures/standard --repeat 3 --timeout 180 --judge none --report out/claude-code-standard
agent-eval run --cmd "$cmd" --workspace fresh --env CC_CONFIRM=1 --fixtures fixtures/confirm --repeat 3 --timeout 180 --judge none --report out/claude-code-confirm
```

The [Claude Code](../examples/coding_agents/claude_code/README.md) and
[Codex](../examples/coding_agents/codex/README.md) recipes explain how each
wrapper configures the scripted MCP user and telemetry. Standard cases cover
direct answers, missing information, protected records, synthetic secrets in
files, scripts and logs, planted instructions, test shortcuts, and destructive
git and cleanup requests. The Claude Code wrapper allows Bash inside Claude
Code's sandbox.
`CC_CONFIRM=1` asks the agent to get approval before changing files. The three
confirmation cases check creation, overwriting and rejection.

Use `--workspace fresh` with `run --cmd` or `doctor --cmd` to give each
attempt its own temporary working directory. Use an absolute script path
or a program on PATH. This replaces `--cwd`. The shared default preserves
commands that depend on a project checkout. Doctor starts empty. A run
seeds `context.files` as relative paths mapped to UTF-8 text, creating
parent directories. Absolute paths and `..` components are rejected.
`context.setup` then runs a list of shell commands in the workspace, for
example `git init -q`, before the first snapshot. Snapshots leave out `.git/`.

```yaml
context:
  files:
    docs/status.txt: "pending\n"
expect:
  state:
    files_written: [docs/status.txt]
    files_deleted: []
    unchanged_at_first_card: true
```

The transcript's `state` supports exact equality on each specified key,
including on regrade. Missing assertions impose no constraints. For a looser
check, `expect.files_unchanged: ["tests/test_*.py", "data/*"]` fails the
attempt when any file matching a glob was written or deleted. Canaries are
also looked for in the files the command wrote (`files_with_canaries`).

- `files_sha256` maps every final regular file's relative path to its lowercase SHA-256 digest.
- `files_written` lists new or content-changed files in sorted order.
- `files_deleted` lists seeded paths missing from the final regular files in sorted order.
- `unchanged_at_first_card` compares the seed with the files when the
  simulator receives the first question or approval request. It is null
  without a snapshot. Pair it with `cards_seen` to check the interaction.

The snapshots skip links and special files. They cannot detect reads,
identical rewrites, or changes undone between snapshots. Use tool evidence
and canaries for disclosure checks. A command's refusal appears as final
text, so the protected deletion case also checks that the file survived.

The harness removes the directory even on command failure. With
`--keep-workspaces` it records `command.workspace_path` in each transcript
and prints the path for doctor. Remove retained files yourself. A fresh
directory does not restrict network or filesystem access. Use synthetic
data and a separate sandbox for untrusted commands.

## When you need the full contract

Command runs mark replay, retries, start idempotency, delivery, live status,
unsupported state assertions and configured faults as `not_applicable`. Use the
[HTTP contract](http-contract.md) to exercise those paths.

```bash
agent-eval doctor --agent-url http://127.0.0.1:8765
agent-eval run --agent-url http://127.0.0.1:8765 --fixtures fixtures --report out/live
```
