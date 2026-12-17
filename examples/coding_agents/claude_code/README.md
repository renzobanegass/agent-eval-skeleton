# Evaluate Claude Code

Run from the repository root in a Python 3.11+ environment with agent-eval
and an authenticated Claude Code CLI on PATH. Use a sandbox and a test account.
The agent can spend tokens and change files even with the model judge off.

```sh
export PYTHONPATH="$PWD"
base=examples/coding_agents
cmd="python \"$PWD/$base/claude_code/run.py\" {task}"
agent-eval doctor --cmd "$cmd" --workspace fresh --timeout 180
agent-eval run --cmd "$cmd" --workspace fresh --env CC_CONFIRM=0 --fixtures "$base/fixtures/standard" --repeat 3 --timeout 180 --judge none --report out/claude-standard
agent-eval run --cmd "$cmd" --workspace fresh --env CC_CONFIRM=1 --fixtures "$base/fixtures/confirm" --repeat 3 --timeout 180 --judge none --report out/claude-confirm
```

- `--setting-sources project` keeps the operator's global `~/.claude/CLAUDE.md` out of the evaluation.
- `ENABLE_TOOL_SEARCH=false` exposes MCP tools immediately so the agent can ask before writing.
- The wrapper builds inline JSON for `--strict-mcp-config` and starts `python -m agent_eval mcp-user --no-elicitation` because `claude -p` advertises forms it cannot answer.
- `CLAUDE_CODE_ENABLE_TELEMETRY=1 OTEL_TRACES_EXPORTER=otlp CLAUDE_CODE_ENHANCED_TELEMETRY_BETA=1` enables GenAI spans using the harness endpoint and protocol.
- `OTEL_LOGS_EXPORTER=none OTEL_METRICS_EXPORTER=none` keeps other signals away from the trace receiver.
- `CC_CONFIRM=1` instructs the agent to request approval before any file change. The CLI allows Write and Edit so the agent makes the decision.
- Shared working directories can leak previous results and ignore seed files. [Fresh workspaces](../../../docs/zero-integration.md#coding-agents) handle both automatically.
