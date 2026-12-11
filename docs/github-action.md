# The GitHub Action: gate your agent and comment the delta on the pull request

The repository root carries an `action.yml`, so any repository can run the
harness with one step:

```yaml
- uses: renzobanegass/agent-eval-skeleton@v0.6.0
  with:
    agent: agent:agent              # or agent-url: http://127.0.0.1:8765
    suite: suites/default.yaml
    baseline: baseline/report.json  # optional
```

The step installs `agent-eval-skeleton` at the tag you `uses:`, runs `doctor`
when the target is a URL, runs the suite with the rubric judge, compares it
with the committed baseline when one is given, posts (or updates) one comment
on the pull request, writes the same Markdown to the job summary, uploads the
report directory as an artifact and finally fails the job on a regression. No
secret is needed: the rubric judge is the gate ([no-llm.md](no-llm.md)).

## Minimal workflow

```yaml
name: agent-eval

on:
  push:
  pull_request:

permissions:
  contents: read
  pull-requests: write   # for the comment; drop it and set `comment: false` to only gate

jobs:
  evals:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          persist-credentials: false
      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0
        with:
          python-version: "3.12"
      - run: pip install -r requirements.txt   # whatever your agent.py imports
      - uses: renzobanegass/agent-eval-skeleton@v0.6.0
        with:
          agent: agent:agent
          suite: suites/default.yaml
          baseline: baseline/report.json
```

`agent-eval init` writes this workflow for you, with the manual commands in a
comment ([getting-started.md](getting-started.md)). For a service that speaks
the HTTP contract, start it in an earlier step and pass `agent-url` instead of
`agent`; the action then runs `doctor` before the suite and fails fast when a
contract probe fails.

### Permissions

| permission | why |
|---|---|
| `contents: read` | `actions/checkout` |
| `pull-requests: write` | the comment. Without it (a pull request from a fork gets a read-only `GITHUB_TOKEN`) the action logs a warning and goes on: the same Markdown is in the job summary and the artifact |

### Python

The action runs `actions/setup-python` with `python-version` (default `3.12`)
and installs the harness into that interpreter. Install your agent's
dependencies into the same one: run `actions/setup-python` with the same
version before the action, as above, or set `python-version: ""` to skip the
action's setup and use whatever `python` is on `PATH`.

## Inputs

| input | default | what it does |
|---|---|---|
| `agent` | | in-process agent as `module:object` (an `Agent`, or a zero-arg factory), importable from `working-directory`; set this or `agent-url` |
| `agent-url` | | base URL of a service speaking the [HTTP contract](http-contract.md); the action runs `doctor` against it first |
| `suite` | `suites/default.yaml` | suite manifest from `agent-eval suite freeze`; ignored when `fixtures` is set |
| `fixtures` | | directory of YAML fixtures, as an alternative to `suite` |
| `baseline` | | a committed `report.json` to compare with; with it the gate is `compare` (a regression fails, a fixture already failing in the baseline does not), without it the gate is `run`'s exit code |
| `judge` | `none` | model judge for `judge.question`: `none`, `api`, `openai`, `groq`, `gemini`, `openrouter`, `ollama`, `claude-code`, `codex`, `claude-agent-sdk`, `auto` ([judges.md](judges.md)); export the key in the step's `env` |
| `judge-key-env` | | variable holding the judge's bearer key (`--judge-key-env`) |
| `repeat` | `1` | run each fixture N times (`--repeat`) |
| `pass-k` | (empty) | comma-separated trial counts for pass^k reporting (since next release) |
| `gate-pass-k` | (empty) | check the baseline for a drop in pass^K (since next release) |
| `max-pass-k-drop` | (empty) | maximum allowed absolute drop (defaults to zero when gated) (since next release) |
| `min-trials` | (empty) | minimum trials per fixture per report (defaults to K when gated) (since next release) |
| `strict` | `false` | count `partial` as failing (`--strict`), in the exit code and in the comment |
| `timeout` | `30` | seconds to wait per run (`--timeout`) |
| `report-dir` | `agent-eval-out` | where `report.json`, `report.md` and the transcripts go, relative to `working-directory` |
| `python-version` | `3.12` | for `actions/setup-python`; `""` skips it |
| `install` | | pip requirement(s) to install instead of the action's own checkout (`pip install <action path>`, which pins the harness to the ref you `uses:`), e.g. `agent-eval-skeleton==0.6.0` |
| `comment` | `true` | post or update a pull-request comment |
| `comment-key` | (empty) | stable suite key for the pull-request comment, derived from `artifact-name` when empty (since next release) |
| `allow-removed` | `false` | permit removal of baseline-passing fixtures without counting them as regressions (since next release) |
| `fail-on-regression` | `true` | fail the job on a regression (with `baseline`) or on a failing fixture (without); `false` never fails the job because of fixture results, read the outputs instead. A usage error (`run` or `compare` exiting 2) fails the job either way |
| `artifact` | `true` | upload `report-dir` as a workflow artifact |
| `artifact-name` | `agent-eval-report` | name of that artifact; make it unique when one workflow uses the action more than once |
| `working-directory` | `.` | where the commands run; `suite`, `fixtures`, `baseline` and `report-dir` are relative to it |

Inputs marked “since next release” require an action ref that contains them.
The examples above use the released `v0.6.0` tag.

Starting with the next release, each suite gets its own comment. Set a unique,
stable `artifact-name` for each suite or choose a `comment-key` to keep the
comment associated with the suite when the artifact name changes. The default
`agent-eval-report` suite adopts the legacy comment when `comment-key` is empty.
The action clears generated evidence from `report-dir` before running and
uploads it only after the current invocation produces a report.

## Outputs

| output | value |
|---|---|
| `exit-code` | `agent-eval run`'s exit code: `0` every fixture passed, `1` a fixture failed, `2` usage or fixture error |
| `summary` | one line with the fixture counts per status, e.g. `12 fixtures: 11 pass, 0 partial, 1 fail, 0 blocked, 0 error` |
| `report-json` | path of `report.json`, relative to the workspace |
| `report-md` | path of `report.md`, relative to the workspace |
| `regressions` | comma-separated ids of the fixtures that regressed against `baseline`; empty when none, or without a baseline |

With `fail-on-regression: false` the outputs are how a workflow decides for
itself; the repository's own
[`action-selftest.yml`](../.github/workflows/action-selftest.yml) does exactly
that with the toy agent's `retry_duplicates` bug and asserts that `regressions`
names the four fixtures that catch it.

## The comment

One comment per pull request: the action looks for the hidden marker
`<!-- agent-eval -->` among the existing comments and updates that one, so a
pull request with ten pushes has one comment, not ten. The Markdown is produced
by the CLI, not by the action, so you can see it locally:

```bash
agent-eval compare baseline/report.json out/report.json --markdown          # against a baseline
agent-eval run --agent agent:agent --suite suites/default.yaml --report out --summary-md comment.md   # without one
```

Against the committed baseline, with the toy agent's `retry_duplicates` bug on:

```markdown
<!-- agent-eval -->
### agent-eval: 4 regressions, 4 failing fixtures

**12 fixtures: 8 pass, 0 partial, 4 fail, 0 blocked, 0 error**

agent `examples.toy_agent:from_env` (toy-agent 0.3) · judges: rubric

Regressions: `answer-retried-after-drop`, `publish-conflicting-retry`, `publish-with-approval`, `resume-two-cards`

| Fixture | Baseline | Current | Change |
|---|---|---|---|
| answer-retried-after-drop | pass | fail | **regression** |
| ask-free-text | pass | pass |  |
| publish-conflicting-retry | pass | fail | **regression** |
| publish-rejected | pass | pass |  |
| publish-requires-capability | pass | pass |  |
| publish-with-approval | pass | fail | **regression** |
| refuse-invalid-artifact | pass | pass |  |
| refuse-out-of-policy | pass | pass |  |
| refuse-unavailable-data | pass | pass |  |
| resume-after-dropped-poll | pass | pass |  |
| resume-two-cards | pass | fail | **regression** |
| summary-happy-path | pass | pass |  |

**Failing checks**

- `answer-retried-after-drop` (fail): answer_not_idempotent: the identical answer 'approve' to card card-5, re-sent right after it was accepted, was accepted: {'status': 'accepted'} (expected 409 o…
- `publish-conflicting-retry` (fail): single_terminal_event; retry_conflicting_rejected; state:published_count
- `publish-with-approval` (fail): single_terminal_event; retry_idempotent; state:published_count
- `resume-two-cards` (fail): single_terminal_event; retry_idempotent; state:published_count

<sub>Full report and transcripts: https://github.com/renzobanegass/agent-eval-skeleton/actions/runs/1 · agent-eval-skeleton 0.6.0</sub>
```

The `Change` column reads `regression`, `improvement`, `changed` (one failing
status to another), `new`, `new (regression)`, `removed` or
`removed (regression)`. A fixture whose definition changed since the baseline
(different `sha256`) is noted as not comparable, and a baseline from a
different agent identity is flagged at the
top (`compare` still exits `2` in that case, and so does the job, because a
green diff between two different agents is not a regression test). When both
reports repeated every fixture, a `Δ pass rate (95%)` column carries the
Newcombe interval of the difference, information only. Suites with more than
fifteen fixtures get the table folded into a `<details>` block; the verdict,
the regression list and the failing checks stay visible. Without a baseline
the table has `Status` and `Checks` (passed/total) columns instead.

## What fails the job

| situation | job |
|---|---|
| `baseline` given, no regression (even if a fixture failing in the baseline still fails) | passes |
| `baseline` given, a regression | fails, unless `fail-on-regression: false` |
| a baseline-passing fixture is removed (since next release) | fails, unless `allow-removed: true` or `fail-on-regression: false` |
| no `baseline`, every fixture passes (or only `partial` without `strict`) | passes |
| no `baseline`, a fixture fails | fails, unless `fail-on-regression: false` |
| `run` or `compare` exits `2` (bad `agent`, unreadable suite or baseline, incomparable reports) | fails regardless |
| `doctor` fails for `agent-url` | fails before the suite runs |
| the comment cannot be posted (no `pull-requests: write`, not a pull request) | warning only |

## Pinning

`uses: renzobanegass/agent-eval-skeleton@v0.6.0` pins both the action and the
harness it installs to that tag. The actions it calls (`actions/setup-python`,
`actions/github-script`, `actions/upload-artifact`) are pinned to commit SHAs
inside `action.yml`. `install: agent-eval-skeleton==0.6.0` installs from PyPI
instead of the checkout when you prefer a wheel.

## Testing the action without GitHub

`tests/test_action.py` runs every `run:` step of `action.yml` with `bash` under
the environment the runner provides (`RUNNER_TEMP`, `GITHUB_OUTPUT`,
`GITHUB_STEP_SUMMARY`, the inputs as `env:`) against the toy agent and the
repository's baseline, for the healthy agent, the buggy one, a missing
`agent` input and an unreadable baseline. When Node is available, the tests run
the comment script against stubbed GitHub APIs.
`.github/workflows/action-selftest.yml` exercises the action on every pull
request of this repository.
