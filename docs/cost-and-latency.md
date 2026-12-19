# Cost and latency

Open **Cost and latency** in `report.md` or `report.html` for the run and
fixture totals. Expand an attempt in HTML to see its model, counters, time and
cost source. The same measures appear in `report.json`. A measured zero is
zero. Missing evidence is `null` in JSON and **n/a** in the rendered reports.

## Comparing runs

Keep fixtures, repeats, concurrency, timeouts, workspace setup and prices the
same. Different repeat counts change total spend even at constant cost per
attempt. For example, compare two saved runs with

```sh
agent-eval compare out/before/report.json out/after/report.json \
  --max-cost-increase 10 --max-latency-increase 20
```

Use `--allow-identity-change` when deliberately comparing different identities.
By default, total USD, median seconds and p90 seconds are informational. Each
flag above independently fails the comparison (exit 1) when the increase is
**greater** than the supplied percentage. Latency gates the median. If either
value is missing, that gate is skipped with a note. From a measured zero, any
positive increase fails and the percentage is undefined. Existing status and
pass^k gates still apply. `compare --json` puts baseline, current, delta,
percent, limit and verdict under `metrics` by measure. `regressions` lists
fixture IDs only. A performance gate can set `regressed` with an empty list.

The flags are available in the CLI. Dedicated GitHub Action inputs are future
work. `matrix.md` and `matrix.json` include one aggregate per target, with
the attempt details in each target's report.

## Optional prices

There is no built-in price list. Rates change, and discounts, cache tiers and
contracts differ. Pass `--prices prices.yaml` to `run`, `matrix`, `traces grade`
or `regrade`. Use **USD per million tokens** and exact, case-sensitive model
IDs. These example numbers are fictional.

```yaml
example-model-v1:
  input: 2
  cached_input: 0.5
  cache_write_input: 3
  output: 8
```

`input` and `output` are required. Subtract cache reads and writes from input
before applying the ordinary input rate. Charge each reported cache category
at its own rate, add the output charge, then divide by one million. Reasoning
is already included in output. With no cache breakdown the input rate applies
to all input. Use a blended rate in that case, or omit the model if this
would be misleading. If only some calls report the cache breakdown, a
positive cache count lacks a rate, or the counters are inconsistent, no
estimate is made. No estimate is made without both token totals and a matching
model. A reported cost, including zero, always wins.

The supplied table is saved as `prices_usd_per_million` in the report.
Regrade reuses it unless given another table. Transcripts save the source
measurements under `usage`. Regrade does not time replay or infer missing
tokens from message lengths. The December 2026 coding-agent findings predate
this capture and cannot supply those measurements.

## Where the numbers come from

- **Live attempts** use the harness's monotonic clock around recording. This
  includes health checks, polling, final state and replay for contract agents,
  or workspace preparation, process startup, collection and cleanup for
  commands. Verification, grading and model judges are excluded. First event
  measures from the start of the contract drive to the first nonempty poll.
  It includes polling delay. Commands may batch telemetry until exit, so
  first event is unavailable there. Imported traces have no harness clock.
- **Claude Code** keeps its sandbox, MCP, model and native tool tracing flags.
  The wrapper adds `--output-format json` to `claude -p`, forwards the final
  `result` text to stdout and returns the child status. It exports
  `total_cost_usd` and `usage` as one authoritative summary span. Logs and
  metrics remain disabled. Claude's input is uncached, so the adapter adds
  `cache_read_input_tokens` and `cache_creation_input_tokens` to it. A single
  `modelUsage` key identifies the model. Multiple keys leave it unknown.
  Claude's [reported cost is a client estimate](https://code.claude.com/docs/en/headless),
  which can differ from a bill or subscription charge.
- **Codex** exports each `codex exec --json` `turn.completed.usage` through
  the JSONL adapter. The bundled recording has 37,312 input tokens, including
  30,744 cached, 104 output and zero reasoning (`reasoning_output_tokens`).
  It supplies neither model nor USD. A price table alone cannot price it.
  Model names are accepted from thread/turn metadata or usage when present.
- **OTLP/HTTP JSON** accepts numeric `gen_ai.usage.input_tokens`,
  `output_tokens`, `cache_read.input_tokens`, `cache_creation.input_tokens`
  and `reasoning.output_tokens` under the same prefix, or the normalized
  counter names below. Standard OTLP `intValue` strings are decoded.
  `gen_ai.response.model` takes precedence over `gen_ai.request.model`.
  USD attributes include `gen_ai.usage.cost_usd`, `gen_ai.cost.usd`,
  `gen_ai.usage.cost` (assumed USD) and `cost_usd`. Duplicate trace/span ID
  pairs count once. Export per-call usage on disjoint spans. Counters are
  summed when present on all usage-bearing calls. An `invoke_agent` total
  overrides the corresponding call counters. Avoid nested rollups.
- **HTTP and in-process agents** can return an optional
  [usage object](http-contract.md#14-get-runsrun_id--run-snapshot) with
  attempt totals. Reported figures come from the agent and are not audited.

## JSON fields and denominators

Each `fixtures[].runs[].metrics` has the following nullable fields.

| Fields | Meaning |
|---|---|
| `wall_seconds`, `first_event_seconds` | Elapsed seconds |
| `model` | Reported model ID |
| `input_tokens`, `output_tokens` | Inclusive token counts |
| `cached_input_tokens`, `cache_write_input_tokens` | Input subsets |
| `reasoning_tokens` | Output subset |
| `cost_usd`, `cost_source` | USD and either `reported` or `computed` |

Both `fixtures[].metrics` and top-level `metrics` pool individual attempts,
including failures. `median_wall_seconds` averages the two middle observations
for even samples. `p90_wall_seconds` uses nearest rank (sorted observation
number `ceil(0.9 × n)`, starting at one). `total_tokens` and `mean_tokens`
use input plus output. Each counter also has `total_` and `mean_` fields,
for example `total_cached_input_tokens`. `total_cost_usd` includes failed
attempts. `cost_per_pass_usd` divides that amount by the number of **passing
attempts** and is unavailable with no passes. Each aggregate requires complete
data for that measure. When several offline policies grade the same trace,
the run total counts it once and a pass requires all matching policies to pass.
