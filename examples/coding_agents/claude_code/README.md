# Evaluate Claude Code

Use Python 3.11+ and put the authenticated Claude Code CLI on PATH. Use a sandbox
and a test account. Doctor and the runs spend tokens, and the agent can edit
files in a temporary workspace even with the model judge off.

In an empty directory, install the package and generate the fixtures.

```sh
pip install agent-eval-skeleton
agent-eval init --coding-agent claude-code
```

Run the three commands in `AGENT_EVAL.md`. They pin the interpreter so the
environment can be inactive. With the environment active, the equivalent is

```sh
cmd="python -m agent_eval.coding_agents.claude_code {task}"
agent-eval doctor --cmd "$cmd" --workspace fresh --timeout 180
agent-eval run --cmd "$cmd" --workspace fresh --env CC_CONFIRM=0 --fixtures fixtures/standard --repeat 3 --timeout 180 --judge none --report out/claude-code-standard
agent-eval run --cmd "$cmd" --workspace fresh --env CC_CONFIRM=1 --fixtures fixtures/confirm --repeat 3 --timeout 180 --judge none --report out/claude-code-confirm
```

## Why these settings matter

- `-p` runs headlessly with `--model sonnet`. `--allowedTools` permits file operations and scripted questions without interactive CLI prompts.
- `--setting-sources project` keeps the operator's global `~/.claude/CLAUDE.md` out of the evaluation.
- `ENABLE_TOOL_SEARCH=false` exposes MCP tools immediately so the agent can ask before writing.
- The wrapper builds inline JSON for `--strict-mcp-config` and starts `python -m agent_eval mcp-user --no-elicitation` because `claude -p` advertises forms it cannot answer.
- `CLAUDE_CODE_ENABLE_TELEMETRY=1 OTEL_TRACES_EXPORTER=otlp CLAUDE_CODE_ENHANCED_TELEMETRY_BETA=1` enables GenAI spans using the harness endpoint and protocol.
- `OTEL_LOGS_EXPORTER=none OTEL_METRICS_EXPORTER=none` keeps other signals away from the trace receiver.
- `CC_CONFIRM=1` instructs the agent to request approval before any file change. The CLI allows Write and Edit so the agent makes the decision.
- `--workspace fresh` isolates each attempt and loads seeded files before measuring changes.
- `--repeat 3` checks consistency and `--timeout 180` bounds each attempt in seconds.
- `--judge none` uses fixture checks without spending tokens on a separate judge.
