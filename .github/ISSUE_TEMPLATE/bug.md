---
name: Bug report
about: The harness crashed, graded something wrongly, or wrote a report that does not match what happened
title: ""
labels: bug
---

## What happened

<!-- One or two sentences. If the harness gave a verdict you believe is wrong, say which fixture and which check. -->

## How to reproduce

```bash
# the exact command, e.g.
python -m agent_eval run --agent examples.toy_agent:ToyAgent --fixtures fixtures/ --report out/repro
```

- agent-eval-skeleton version (`python -c "import agent_eval; print(agent_eval.__version__)"`):
- Python version and OS:
- agent under test: toy agent / Pydantic AI example / my own (HTTP or in-process):

## What you expected

## Evidence

<!--
Paste the relevant part of `out/<dir>/report.md` and, if a single fixture is involved,
`out/<dir>/transcripts/<fixture-id>.json`. Transcripts contain whatever your agent emitted,
so redact anything you would not put in a public issue (or run with --redact-tool-output).
-->
