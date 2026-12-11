# Reliability across trials

```bash
agent-eval run --agent examples.toy_agent:ToyAgent --fixtures fixtures/ --judge none \
  --repeat 20 --pass-k 1,3,5 --report out/current
```

For a fixture with `c` passes in `n` attempts, pass^k is
`C(c, k) / C(n, k)`. It measures the fraction of size-`k` samples drawn
without replacement in which every attempt passed. Only attempts with status
`pass` count toward `c`. With four passes in five attempts, pass^1 is 0.80,
pass^3 is 0.40 and pass^5 is zero. Each requested `k` must be between 1
and `--repeat`.

JSON reports store each fixture's `pass_k` and attempt status counts.
The `reliability` section records the unweighted fixture mean for each
`k`, the fixture count, and the count and fraction of fixtures with both
passing and non-passing attempts. Markdown reports display the same metrics.

Each run records `trial_config` with the scripted simulated-user policy and
version, the effective judge settings, timeout, number of jobs, and isolation
mode. Each attempt gets a fresh scripted user and starts a new run on the
shared agent instance or HTTP service. Agent or service state may carry over
between attempts.

## Gate a baseline comparison

```bash
agent-eval compare baseline/report.json out/current/report.json \
  --gate-pass-k 3 --max-pass-k-drop 0.10 --min-trials 20 \
  --json --markdown --out out/comment.md
```

The command exits 1 for a status regression or when any comparable fixture
loses more than 0.10 in pass^3, even if its overall status is still passing.
A drop exactly equal to the threshold passes the reliability gate. The default
allowed drop is zero. Both sides need at least `k` trials and any higher
minimum requested by `--min-trials`.

The command exits 2 if a common fixture has insufficient or invalid trial
counts, or either report has a missing or different fixture hash or trial
configuration. Existing identity checks also apply. The gate recomputes pass^k
from `passes` and `attempts`, so reports can omit precomputed pass^k. Reports
that predate trial metadata need a new baseline run for this gate.

In the GitHub Action, set `baseline`, `repeat`, and `gate-pass-k` to enable
the gate. Set `max-pass-k-drop` and `min-trials` to override the defaults.
The optional `pass-k` input adds metrics to the run report.

## Credits

The pass^k metric comes from Sierra's [τ-bench paper](https://arxiv.org/abs/2406.12045)
and [MIT-licensed benchmark](https://github.com/sierra-research/tau-bench/blob/main/LICENSE).
The repeated-trial reporting draws on ideas from [Inspect AI's epochs and sample reducers](https://inspect.aisi.org.uk/metrics.html)
and [Terminal-Bench's repeated evaluations](https://arxiv.org/abs/2601.11868).
The implementation uses these ideas with original code and documentation.
