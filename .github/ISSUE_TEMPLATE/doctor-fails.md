---
name: My agent fails doctor
about: "`agent-eval doctor` reports a failing probe against your agent and you think the agent is right, or the probe is unclear"
title: "doctor: <probe name> fails against <framework or stack>"
labels: contract
---

## Doctor output

```text
# paste the full output of
python -m agent_eval doctor --agent-url http://127.0.0.1:PORT
```

## About the agent

- framework / stack (LangGraph, OpenAI Agents SDK, Pydantic AI, custom loop, non-Python...):
- built on `agent_eval.adapters` (`InMemoryRun` / `serve_http`) or your own HTTP layer:
- which part of [docs/http-contract.md](../../docs/http-contract.md) the failing probe concerns:

## What the agent does instead, and why

<!--
For example: "we return 200 {"status": "ok"} on a duplicate card answer because our queue is
idempotent upstream". If you believe the contract should allow it, say what the harness would
lose by accepting it. Rules the harness enforces are listed in docs/http-contract.md, section
"What the harness enforces".
-->

## Request / response capture (optional)

<!-- curl -i output for the failing exchange helps more than a description. Redact tokens. -->
