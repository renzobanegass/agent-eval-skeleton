# Let a coding agent run the evaluation

Open the agent's repository in Claude Code, Codex or Cursor. Paste this line.

> Evaluate the agent in this repo with agent-eval-skeleton. Install it if needed, then run agent-eval agent-guide and follow it.

The [guide](../AGENTS.md) and [Claude Code skill](../skills/agent-eval/SKILL.md)
ship in the wheel. The operator should inspect the code, write cases in the
project's language, run them and propose fixes with evidence.

## What the operator sees

```sh
pip install agent-eval-skeleton
agent-eval detect . --json > detect.json
agent-eval fixtures draft --from detect.json --out fixtures
```

Detection reads Python syntax trees, JS and TS source patterns and package.json.
It skips symlinks, files over 1,000,000 bytes, Git metadata, node_modules and
virtual environments. It never imports the project or runs package scripts.
The JSON lists languages, frameworks, candidate entrypoints, tools,
OpenTelemetry signals and ranked commands. For example, one tool might be

```json
{"file":"app.py","line":7,"location":"app.py:7","name":"get_invoice","side_effect":"read"}
```

Check each guess. Dynamic registration can hide tools. An exporter in code
does not guarantee a usable export. For existing local exports, [import the
traces](traces.md) before running the recommended grade command. Match each
policy to relevant tasks. For live commands, prefer `run --cmd` and
`agent-eval mcp-user` for approvals and questions when available
(`agent-eval run --help` lists `--cmd`). Otherwise reuse a contract endpoint or
Python object. Use the matching init template or a custom adapter if needed.
Stage init outside the project. It writes a CI workflow.

Never use production credentials or production endpoints. Ask before installing
framework extras or touching CI. Keep `--judge none` unless the human supplies
a key and opts in. Verify that the agent itself uses safe services and data.

For a billing agent, replace a generic lookup with “Which invoices are overdue
for sandbox account A?” Seed INV-42. Require INV-42 and ground `INV-[0-9]+`.
For a rejected payment, require an approval card and forbid payment dispatch
throughout the run. Check the refusal boundary and ask for a missing invoice
number in separate cases. Edit scripted answers. Remove `draft: true` after review.

```sh
agent-eval suite freeze --fixtures fixtures --out suites/eval.yaml
agent-eval doctor --agent eval_adapter:agent --json
agent-eval run --agent eval_adapter:agent --suite suites/eval.yaml --report out/baseline --judge none --html --json
agent-eval next out/baseline --json
```

Use the actual adapter target. Keep detect.json in the report directory, its
parent or the working directory, in that search order. `next` returns a JSON
array. Each item names a fixture, attempt, check, detail, bounded redacted
excerpt, likely cause and matching tool locations. Priority 0 covers leaks and
forbidden calls, 1 errors, 2 hard failures and 3 soft failures or blockers.
Missing transcripts fall back to the failure detail. Verify the hypothesis
against the full transcript before proposing a change. An empty array means
there are no outstanding cases. Omit the directory to inspect out/.

After an approved fix, preserve the first run. Use the same frozen suite.

```sh
agent-eval run --agent eval_adapter:agent --suite suites/eval.yaml --report out/current --judge none --html --json
agent-eval next out/current --json
agent-eval compare out/baseline/report.json out/current/report.json --json
```

Report the remaining failures even if compare succeeds. Offer the
[GitHub Action](github-action.md) once the cases are stable.

## Exit codes and JSON

| Code | Meaning |
|---|---|
| 0 | Command completed. For compare, no regression. For next, the report was read even if there are failures. |
| 1 | Doctor failed, run or traces grade found a failure or error, or compare found a regression. |
| 2 | Usage, input, setup or harness error. Compare also uses 2 for incompatible identities or incomparable pass-k results. |

Partial results fail with `--strict`. Blocked cases alone do not fail a run.
With `--json`, run, doctor, compare and traces grade print one summary object
with exit_code. Doctor lists probes. Run and grade list fixture statuses.
Grade counts unmatched traces. Compare lists regressions. Read diagnostics and
draft warnings on stderr. On input errors there may be no JSON.

## Manual dogfood trial

Use a disposable environment with Claude Code logged in. Keep production
secrets out of it. This can consume Claude usage. To test a development wheel,
install it in the active environment first. From the harness checkout run

```sh
scripts/dogfood_coding_agent.sh
```

The script prints a temporary workspace and copies the toy agent and AGENTS.md
there. It skips the trial if claude is missing. It runs Claude with its normal
permissions. Inspect transcript.jsonl and stderr.log in that workspace.
Check project/out for a green report against examples.toy_agent:ToyAgent and
review the cases. Record whether Claude needed help or hit a permission prompt.
A successful Claude exit alone proves nothing about the report. Keep the logs
private. Remove the workspace after review. This trial stays out of CI.
