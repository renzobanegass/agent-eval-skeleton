# Test coverage

Measured on 2026-12-07 (Python 3.12.16, coverage 7.18.0, pytest-cov 7.1.0;
Node 26.13.0, vitest 4.1.12, @vitest/coverage-v8 4.1.12).

**Python total:** 96.85% of statements and branches in `agent_eval/`
(3060/3137 statements, 1032/1088 branch arcs). `pyproject.toml` pins
`fail_under = 94.85`, two points below; the Python 3.12 job of `ci.yml`
fails under it.

**TypeScript kit total:** 96.01% of statements in
`adapters/typescript/packages/adapter-kit/src/` (265/276; 85.71% of branches,
96.92% of functions, 95.98% of lines). `vitest.config.ts` pins the thresholds
two points below each (94 / 83 / 94 / 93); the `kit-node20` job of
`typescript-kit.yml` fails under them.

`tests/test_packaging.py::test_coverage_claims_in_readme_and_docs_track_the_enforced_floor`
fails when the README, this file and the two floors drift more than three
points apart, so the numbers cannot rot silently. When coverage changes,
re-measure, update this file and the README, and move the floors.

## How it was measured

```bash
# Python: the library only, with branches; nothing in agent_eval/ is omitted
pytest -q -m "not slow" --cov --cov-report=term-missing --cov-report=json
# 410 passed, 23 skipped, 3 deselected

# TypeScript: the adapter kit only (not the framework examples)
cd adapters/typescript && npx vitest run packages/adapter-kit --coverage
# 14 passed
```

What the Python number does and does not include:

- The run above has no framework extras installed, so 23 tests skip: the
  pydantic-ai, LangGraph, OpenAI Agents, CrewAI and Claude Agent SDK example
  tests, the frameworks benchmark, the tests that start the TypeScript echo,
  Vercel AI SDK and Mastra servers, and the two that call the real `claude`
  CLI. They drive agents through `HttpAgent`, `run_doctor` and the CLI, the
  same paths the in-process tests cover; a line only they would reach shows as
  missed below, so the table is a lower bound.
- `-m "not slow"` deselects the sdist/wheel build test, the real-judge test
  and the benchmark. CI runs `pytest -q --cov` with them, so its total can be
  a little higher than this file's.
- coverage.py does not follow subprocesses. The tests that run `agent-eval`
  as a child process (`tests/test_init.py`, `tests/test_cli_examples.py`,
  `tests/test_action.py`) exercise `cli.py` without being counted; the
  `doctor` subcommand body is the visible case (see below).

## Per module

Sorted by coverage, lowest first. "Missed branches" counts branch arcs
(`missing_branches` in `coverage.json`); the terminal report's `BrPart`
column counts partially covered branch lines instead (52 at this
measurement).

| Module | Statements | Branches | Missed statements | Missed branches | Covered |
|---|---:|---:|---:|---:|---:|
| `agent_eval/fixtures.py` | 228 | 98 | 12 | 12 | 92.64% |
| `agent_eval/runner.py` | 218 | 74 | 11 | 10 | 92.81% |
| `agent_eval/cli.py` | 349 | 122 | 20 | 13 | 92.99% |
| `agent_eval/faults.py` | 98 | 20 | 4 | 3 | 94.07% |
| `agent_eval/calibrate.py` | 201 | 72 | 9 | 5 | 94.87% |
| `agent_eval/adapters/http.py` | 162 | 44 | 5 | 3 | 96.12% |
| `agent_eval/comment.py` | 142 | 62 | 4 | 2 | 97.06% |
| `agent_eval/init.py` | 132 | 38 | 2 | 2 | 97.65% |
| `agent_eval/adapters/memory.py` | 151 | 40 | 3 | 1 | 97.91% |
| `agent_eval/report.py` | 198 | 90 | 2 | 3 | 98.26% |
| `agent_eval/doctor.py` | 287 | 96 | 4 | 0 | 98.96% |
| `agent_eval/client.py` | 106 | 24 | 0 | 1 | 99.23% |
| `agent_eval/contract.py` | 174 | 86 | 1 | 1 | 99.23% |
| `agent_eval/__init__.py` | 10 | 0 | 0 | 0 | 100.00% |
| `agent_eval/__main__.py` | 2 | 0 | 0 | 0 | 100.00% |
| `agent_eval/adapters/__init__.py` | 3 | 0 | 0 | 0 | 100.00% |
| `agent_eval/judge.py` | 383 | 150 | 0 | 0 | 100.00% |
| `agent_eval/protocol.py` | 26 | 0 | 0 | 0 | 100.00% |
| `agent_eval/redact.py` | 36 | 14 | 0 | 0 | 100.00% |
| `agent_eval/simulated_user.py` | 32 | 8 | 0 | 0 | 100.00% |
| `agent_eval/stats.py` | 59 | 20 | 0 | 0 | 100.00% |
| `agent_eval/suites.py` | 84 | 28 | 0 | 0 | 100.00% |
| `agent_eval/transcript.py` | 56 | 2 | 0 | 0 | 100.00% |
| **Total** | **3137** | **1088** | **77** | **56** | **96.85%** |

Before this measurement the total was 93.16%: `doctor.py` was at 74.41%
(no test produced most of its `fail`/`skip` lines), `judge.py` at 90.62%
(the `claude-agent-sdk` judge ran only with the extra installed), `suites.py`
at 91.07% (half of the manifest validation errors) and `__main__.py` at 0%.
Tests added for those: a scripted agent with one contract gap per case in
`tests/test_doctor.py`, a stand-in `claude_agent_sdk` module in
`tests/test_command_judge.py`, each malformed suite field in
`tests/test_fixtures.py`, and `python -m agent_eval` in
`tests/test_packaging.py`.

## What is not covered, and why

The five least-covered modules, from the `Missing` column of the terminal
report:

- **`fixtures.py` (92.64%)**: every missed line is one `raise FixtureError`
  for a malformed shape that `tests/test_fixtures.py` does not enumerate: a
  card entry that is not a mapping (179), an empty `respond` (185), a
  non-string `prompt_contains` (188), an `expect` or `expect.state` that is
  not a mapping (196, 203), a top level that is not a mapping (303), a
  `context`, `cards` or `judge` of the wrong type (313, 316, 320), an empty
  `judge.question` (324), a fixtures path that is not a directory (369) and a
  directory with no fixtures (385). Same pattern as the cases that are tested;
  they are cheap to add when a fixture author hits one.
- **`runner.py` (92.81%)**: the in-process twins of shape checks the HTTP
  client already covers: `events()` not returning a list (90) or an event that
  is not an object (93), a `state` that is not an object (213), `answer()` not
  returning an object (254), a run without a string `run_id` (289), `health()`
  not returning an object (329). The toy agent and the fake agents are
  well-formed, so these `ContractViolation`s only fire for a broken in-process
  adapter. Also `repeat < 1` (400), the conflicting-retry choice for a
  `question` card (140) and for a card with no options list (144), and the
  "rejected with the wrong error" reaction to a conflicting retry (161-162),
  which needs an agent that answers 404 or 422 to a re-sent card.
- **`cli.py` (92.99%)**: the `doctor` subcommand body (445-449) runs only as
  a child process (`tests/test_init.py`, `evals.yml`, `typescript-kit.yml`),
  which coverage does not count; `run_doctor` itself is at 98.96%. The
  catch-all `harness error` handler (615-622) has no test: the CLI tests turn
  every failure into a `CliError`. The rest are one-line branches: `--agent`
  resolving to an object without `start()` (236), inserting the cwd into
  `sys.path` (229), the `--header` without `--agent-url` note (270), the
  per-attempt error and `blocked by` lines in `run` output (293, 295, 301),
  `suite freeze` on a bad directory (437-438), a `report.json` without a
  fixtures list (455) and the identity-mismatch line of `compare` (563).
- **`faults.py` (94.07%)**: the replay fault passing through an `events()`
  result that is not a pair (141), the "rejected with the wrong error"
  reaction to an identical retry (174-175) and the replay detail for a
  re-fetch that returns more events than were dropped yet matches all of them
  (213). Each needs an agent that mis-answers a retry or replays with extra
  events; the toy bugs cover the duplicated and mismatched replays instead.
- **`calibrate.py` (94.87%)**: `CalibrationError`s for hand-edited inputs:
  an unreadable or non-JSON transcript (78-79), a JSON file that is not a
  transcript (81), a report whose fixtures lack `id`/`runs` (118), a run
  without `attempt`/`transcript` (150), an unreadable pack file (187-188),
  blank lines in a pack (191) and a key file that is not a JSON object (227).
  `tests/test_calibrate.py` covers the shapes the harness itself writes.

Also left in `doctor.py` (98.96%): the `_Stop` re-raise inside `guarded`
(89; no guarded probe raises it) and `events(after=0)` raising right after a
successful poll (197-199).

In the TypeScript kit the uncovered lines are: `agent.ts` 34 (canonical JSON
of an array; the idempotency key is computed from objects in the tests),
`errors.ts` 71 (describing a thrown non-`Error` value), `http.ts` 104 and
111-115 (`url`/`port` getters before the server listens; the `port` getter is
not used by the tests) and 161 (the `log` option's stderr line), `run.ts` 157
(an unknown status assigned to a run), 167 (the `lastSeq` getter) and 186
(`waitUntilDone()` before `launch()`). `index.ts` and `protocol.ts` carry
re-exports and types only and have no executable statements.
