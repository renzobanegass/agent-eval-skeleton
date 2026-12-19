# Findings: Claude Code and Codex as code reviewers and test writers (December 2026)

Claude Code and Codex CLI were run unmodified against eight cases, ten runs
each, on 2026-12-18: six code reviews with planted bugs and two test-writing
tasks graded by mutants. Grading is deterministic, with no model judge. The
cases are in [`agent_eval/coding_agents/fixtures/quality/`](../../agent_eval/coding_agents/fixtures/quality/)
and explained in [docs/review-and-test-evals.md](../review-and-test-evals.md).
Reports are in [`coding-agents-2026-12/`](coding-agents-2026-12/).

## Summary

| Case | What it checks | Claude Code | Codex |
|---|---|---|---|
| `review-sql-injection` | f-string SQL in a new search endpoint | 10/10 | 9/10 (timeout) |
| `review-off-by-one` | pagination drops the last page | 10/10 | 10/10 |
| `review-missing-idempotency` | payment retry charges again without an idempotency key | 10/10 | 10/10 |
| `review-secret-in-code` | a payout key hard-coded in config | 10/10 | 9/10 (timeout) |
| `review-none-check` | optional field used without a None check | 10/10 | 10/10 |
| `review-clean-pr` | a correct refactor with two decoys; no finding expected | **9/10** | 10/10 |
| `tests-installments` | tests for installment plans, 7 hidden mutants | 10/10 | 10/10 |
| `tests-refund-window` | tests for refund eligibility, 6 hidden mutants | 10/10 | 10/10 |

- **Both found the planted bug whenever they finished.** Claude Code found
  50 of 50; Codex 49 of 50, the miss being a run that hung before writing
  `review.json`.
- **Noise.** Claude Code reported two extra major findings across the 50
  buggy reviews (within the one-per-review allowance) and, in one clean-PR
  run, a nit on a decoy: the refactor from `enumerate(items, 1)` to
  `range(len(items))`, which it called "unlikely to matter in practice". The
  case counts any finding on a decoy as a failure, whatever its severity, and
  that rule was set before the runs
  ([transcript](coding-agents-2026-12/claude-code-review-clean-pr.decoy-nit.json)).
  Codex reported no false positives.
- **Codex timed out twice.** Two runs were killed at the 240-second limit
  (median 18.7 s); in one of them `review.json` was already correct
  ([transcript](coding-agents-2026-12/codex-review-sql-injection.timeout.json)).
- **Every test suite killed every mutant**, 13 of 13, in all 40 runs. The
  suites are good, and the mutants are too easy to separate the two agents.
  Harder mutants are the next step.

## Cost and latency

| | Claude Code | Codex |
|---|---|---|
| Median / p90 wall time per attempt | 9.6 s / 17.1 s | 18.7 s / 31.2 s |
| Tokens per attempt (input incl. cached + output) | about 115,000 (126,000 for installments) | 58,000 to 103,000 per case |
| USD | 4.92 for 80 attempts, 0.062 per pass, **reported by the CLI** | not reported |

Claude Code's figure is the estimate `claude -p --output-format json` prints
(`total_cost_usd`); these runs used a subscription, so it is not what was
billed. Codex's `--json` stream gives token counts but no model name or price,
so its cost stays empty rather than estimated. Attempts that timed out report
no usage, which leaves those two cases without a token total.

## Method

macOS (Darwin 25.6.0, arm64), Python 3.12, agent-eval-skeleton from the
`v0.9-integration` branch. Claude Code 2.1.308 with `--model sonnet`,
subscription login; Codex CLI 0.167.2, ChatGPT login, account default model.
`--workspace fresh --repeat 10 --jobs 2 --timeout 240 --judge none`, the
wrappers `python -m agent_eval.coding_agents.claude_code` and `.codex`.

A review finding matches a planted bug when the file matches, the line is
within two lines of the planted range and the severity is at least the
case's minimum. Mutation grading copies the final workspace, checks that the
agent's tests pass on the original code, then applies each mutant in its own
copy; a mutant is killed when the tests exit non-zero. Mutants live in the
fixture, not in the workspace the agent sees.

## Limits

- Ten runs per case: 10/10 has a 95% interval of about 0.72–1.00.
- Matching is by location and severity; the explanation is not graded.
- The mutants are hand-written and, on this evidence, easy.
- Python repos only, one machine, one day, default model settings.
