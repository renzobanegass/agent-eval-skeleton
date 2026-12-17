# A command with scripted approval

Run from the repo root with the harness installed in your active Python
environment. The example uses the standard library. No model key is needed.
The scripted agent asks an MCP server for approval, simulates publication
only on approval and sends an OTLP/HTTP JSON batch to the harness.

```bash
agent-eval doctor --cmd 'python examples/cmd_agent/agent.py {task}'
agent-eval run --cmd 'python examples/cmd_agent/agent.py {task}' --fixtures examples/cmd_agent/fixtures --report out/cmd --judge none --html
```

Both commands exit 0. Doctor reports two spans, GenAI attributes including
`gen_ai.tool.name`, and `MCP simulator called: yes`. Expect two passes.
Open `out/cmd/report.html`. The approve case calls `publish` after the card
resolves. The reject case keeps the draft private and makes no tool call.

To try stdin and grade the last model message, run

```bash
agent-eval run --cwd examples/cmd_agent --cmd 'python agent.py' --final last-message --fixtures examples/cmd_agent/fixtures --report out/cmd-stdin --judge none
```

Expect the same two passes. See [configuration for your agent](../../docs/zero-integration.md).
