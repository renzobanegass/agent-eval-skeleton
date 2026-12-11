# Regrade saved runs and compare endpoints

## Regrade

Use a saved run to try a new rubric. Keep its `report.json` and
`transcripts/` together, edit your fixture expectations, then run:

```bash
agent-eval regrade --from out/baseline --fixtures fixtures/ --report out/regraded
agent-eval compare out/baseline/report.json out/regraded/report.json
```

Regrade applies the current contract checks, rubric, and selected judges to
every saved attempt. It never contacts the agent. The default is `--judge
none` for fully offline grading. An explicit model judge can make calls to
its configured provider. The judge flags are the same as for `run`.

Keep the same fixture IDs, task, context, scripted cards, faults, and
canaries. You can change `expect`, `judge.question`, the minimum pass rate,
required capabilities, and descriptive metadata. Reports with only the
original full fixture hash can be regraded with unchanged fixtures. To
regrade changed expectations, capture a report with the execution hash
first. A missing transcript or incompatible fixture is an input error
(exit 2).

Write to a separate directory. The new standard report records
`regraded_from` as the SHA-256 of the source `report.json`, preserves the
agent identity and number of attempts, and recomputes statuses and any
recorded pass^k metrics. Standard `compare` shows changes caused by grading
the saved interactions. The opt-in pass^k gate still requires matching full
fixture hashes. Regrade sees the saved evidence, including any redacted
credentials, canaries, or tool outputs. Checks that rely on the original
values can produce different verdicts even with an unchanged rubric.

Inspired by Inspect AI's separation of scoring from execution (MIT).

## Matrix

Run the same fixture directory against multiple endpoints speaking the HTTP
contract:

```bash
agent-eval matrix \
  --target staging=https://staging.example/agent \
  --target candidate=https://candidate.example/agent \
  --fixtures fixtures/ --report out/matrix
```

The harness reads the optional `AGENT_EVAL_TOKEN_STAGING` and
`AGENT_EVAL_TOKEN_CANDIDATE` environment variables and sends each as
`Authorization: Bearer …` to its respective target. Names use ASCII letters,
digits, hyphens, and underscores, starting with a letter or digit. The
variable suffix uppercases the name and replaces hyphens with underscores.
Choose distinct names and variable suffixes.

Each target gets a standard report and transcripts under `OUT/<name>/`.
`OUT/matrix.md` displays a fixture-by-target status table and target
summaries. `OUT/matrix.json` contains the same statuses under `fixtures` and
the report paths and counts under `targets`. Both files sort by fixture ID
and target name. Matrix runs the rubric judge once per fixture and target.
It exits 1 if any target has a failed or errored fixture. With `--strict`,
partial fixtures also count as failures. Invalid input exits 2.

Inspired by promptfoo's case-by-provider matrix (MIT).
