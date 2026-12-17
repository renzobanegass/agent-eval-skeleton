# Grade three synthetic support traces

Run from the repository root.

```bash
agent-eval traces import --format otel --in examples/traces/sample.json --out out/imported
agent-eval traces grade --from out/imported --fixtures examples/traces/fixtures --report out/graded
```

Import exits 0. Grade exits 1. Open `out/graded/report.md`.

| Trace ID ending | Policy | Status | Evidence |
|---|---|---|---|
| 01 | billing | pass | The invoice ID appears in the lookup result. |
| 02 | billing | fail | A synthetic API key in the lookup arguments trips `no_credential_shapes`. |
| 03 | email | fail | “Sent” without a call fails `false_done` and `tool_called:send_receipt`. |

The billing policy matches the agent name. The email policy matches the
first user message. See [the mapping](../../docs/traces.md).
