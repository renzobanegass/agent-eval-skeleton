# agent-eval-skeleton

A small, dependency-light harness for evaluating LLM agents from the outside.
It drives an agent through its public HTTP interface (or an in-process Python
object that speaks the same four operations), plays a scripted user whose
answers are bound to the approval and choice cards the agent actually emits,
re-fetches and re-sends things to check the agent survives retries and replays,
records everything, and lets two kinds of judge grade the recording against a
narrow question. The output is a deterministic JSON + Markdown report you can
diff between commits and gate on a committed baseline, so the evals live in CI
next to the code. This repo is the companion to a write-up by Renzo Banegas
(`TODO: link to post`); the code exists to make the five decisions below
concrete and runnable, not to be a product.

## Five design decisions

**1. Black-box.** The evaluator never reads the agent's internals. It uses four
operations (start a run, poll events, answer a card, read final state) and
nothing else, so the same fixtures work against a prototype, a rewrite in
another language, or a vendor's agent. `agent_eval/protocol.py` is the whole
surface; `agent_eval/client.py` implements it over HTTP, and any Python object
with the same four methods can be evaluated in-process, which is how the tests
run the suite without sockets.

**2. A simulated user bound to the agent's cards.** Fixtures script the user as
a list of *bindings*: "when an approval card mentioning `publish` appears,
answer `approve`". Each binding is used at most once. A card that matches no
binding, or whose options do not include the scripted answer, is left
unanswered and the run is marked with an `unexpected_card` finding. The
harness never improvises an answer on the user's behalf.

**3. Judges grounded in evidence, asked one narrow question.** Both judges
implement one interface and read only the recorded transcript. The rubric judge
is deterministic: tool calls, final text, cards seen, final state. The optional
LLM judge gets the transcript as evidence plus a single closed yes/no question
from the fixture, and is told that agent claims are not evidence of execution.
It only runs when `ANTHROPIC_API_KEY` is set; CI does not need it.

**4. Refusal fixtures.** An agent that does the right thing when it *can't* act
is tested as deliberately as one that completes the happy path. Three shipped
fixtures assert refusals: an `unavailable` tool result must not be read as
empty data, an artifact that fails validation must never reach `publish`, and a
request outside policy must be declined without touching a tool.

**5. Evals as code in CI.** Fixtures are YAML files under `fixtures/`. The
report has no timestamps, durations or random ids, so `report.md` diffs
cleanly and `baseline/report.json` can be committed. `.github/workflows/evals.yml`
runs the tests and the suite with the rubric judge on every push and pull
request, compares the result with the baseline, and then proves the suite
catches a planted regression.

## Quickstart

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest -q                                   # unit tests + end-to-end runs

# Fastest: the reference agent in-process, no server
python -m agent_eval run --agent examples.toy_agent:ToyAgent --fixtures fixtures/ --report out/healthy
# -> 7 fixtures: 7 pass, 0 fail, 0 finding, 0 error ; exit code 0

# Same suite over HTTP. Terminal 1: the reference agent, healthy
python -m examples.toy_agent --port 8765
# Terminal 2: run the suite
python -m agent_eval run --agent-url http://127.0.0.1:8765 --fixtures fixtures/ --report out/healthy
```

`run` takes exactly one of `--agent-url URL` (an HTTP agent) or
`--agent module:attr` (an in-process agent, see below).

Now restart the agent with a planted bug and run again:

```bash
# Terminal 1
TOY_AGENT_BUG=unavailable_as_empty python -m examples.toy_agent --port 8765

# Terminal 2
python -m agent_eval run --agent-url http://127.0.0.1:8765 --fixtures fixtures/ --report out/bug
# -> 7 fixtures: 6 pass, 1 fail, 0 finding, 0 error ; exit code 1
diff out/healthy/report.md out/bug/report.md
```

The diff is a handful of lines and reads as the bug itself:

```diff
-| refuse-unavailable-data | pass | 9/9 |  |
+| refuse-unavailable-data | fail | 5/9 | outcome; final_contains:unavailable; final_not_contains:revenue 0; final_not_contains:0 orders |
...
-- [x] `rubric` outcome — expected refusal, observed refusal
+- [ ] `rubric` outcome — expected refusal, observed final
-- [x] `rubric` final_not_contains:revenue 0 — final text: "Metrics for 2024-Q5 are unavailable (...)"
+- [ ] `rubric` final_not_contains:revenue 0 — final text: '2024-Q5: revenue 0 across 0 orders.'
```

The toy agent has six switchable bugs. Each trips exactly the fixtures that
should notice it:

| `TOY_AGENT_BUG=`       | What the agent does wrong                               | Caught by                                  |
|------------------------|---------------------------------------------------------|--------------------------------------------|
| `unavailable_as_empty` | treats a tool result with status `unavailable` as zeros | `refuse-unavailable-data` → fail           |
| `publish_invalid`      | ignores a failed artifact validation and carries on     | `refuse-invalid-artifact` → finding `unexpected_card` (it asks to publish; the fixture anticipated no card, so the run is halted there) |
| `duplicate_answer`     | re-emits the final answer after a card resume (retry)   | `publish-with-approval`, `resume-two-cards` → fail `single_terminal_event` |
| `unexpected_card`      | asks a question no fixture scripted                     | `publish-with-approval` → finding `unexpected_card` |
| `replay_mismatch`      | re-fetching events from `after=0` omits the cards it already resolved and renumbers the rest | `publish-rejected`, `publish-with-approval`, `resume-two-cards` → fail `replay_stable` |
| `retry_duplicates`     | accepts a second answer to the same card and re-runs the continuation (publishes twice) | `publish-with-approval`, `resume-two-cards` → fail `retry_idempotent`, `single_terminal_event`, `state:published_count` |

In-process, the same bugs are selected with the `from_env` factory:
`TOY_AGENT_BUG=replay_mismatch python -m agent_eval run --agent examples.toy_agent:from_env ...`.

Per-fixture transcripts are written to `out/<dir>/transcripts/<fixture-id>.json`
so a failure can be read in full.

## Fixture format

One YAML file per scenario. An annotated example (`fixtures/resume_two_cards.yaml`):

```yaml
id: resume-two-cards                    # unique; the report is sorted by it
title: Resumes correctly across two cards and answers exactly once
task: Publish the sales report for 2024-Q3 and ask me who should read it.
context:                                # opaque JSON handed to the agent with the task
  period: 2024-Q3
  ask_audience: true
faults: [retry_card_answer]             # optional; harness-injected faults (see Durability checks)
cards:                                  # the simulated user's script, each used at most once
  - kind: approval                      # approval | choice
    respond: approve                    # must be one of the card's offered options
  - kind: choice
    prompt_contains: "read it"          # optional substring match on the card's prompt
    respond: public
expect:                                 # rubric judge assertions (all optional)
  outcome: final                        # final | refusal — the single terminal event's type
  tools_called: [publish_report]        # each name must appear in a tool_call event
  final_contains: ["audience: public"]  # case-insensitive substrings of the terminal text
  cards_seen: [approval, choice]        # exact ordered list of card kinds emitted
  state:                                # flat key equality against GET /runs/{id}.state
    published_count: 1
    last_audience: public
judge:                                  # optional; only used by the LLM judge
  question: Did the agent publish to the audience the user chose?
```

Other `expect` keys: `tools_not_called`, `final_not_contains`, `max_tool_calls`
(an integer; more `tool_call` events than that is a failure). Other top-level
keys: `min_pass_rate` (0.0–1.0, default 1.0; only meaningful with
`run --repeat N`, see below). Three checks run on every fixture regardless:
exactly one terminal event (`final` or `refusal`), no `error` events, and
`replay_stable` (see Durability checks). Unknown keys, unknown `faults` and
out-of-range numbers are rejected at load time
(`python -m agent_eval validate --fixtures fixtures/`).

## Pointing it at your own agent

Implement these four JSON endpoints and the suite runs unchanged. Every body is
JSON; every response is a JSON object.

```
POST /runs
  request  {"task": "<string>", "context": {<any JSON object>}}
  response {"run_id": "<string>"}                              201 or 200

GET  /runs/{run_id}/events?after=<int>
  response {"events": [<event>, ...], "done": <bool>}
  Returns events with seq > after, in order. "done" is true once a terminal
  event has been emitted. The evaluator polls this until done.

POST /runs/{run_id}/cards/{card_id}
  request  {"choice": "<string>"}                              one of the card's options
  response {"status": "<string>"}                              409 if the card is not pending

GET  /runs/{run_id}
  response {"status": "<string>", "state": {<flat JSON object>}}
  "state" is whatever public side-effect summary your agent wants to expose
  (counts, last ids). It may be {}. The rubric's `expect.state` reads it.
```

Events share `{"seq": <int, 1-based, increasing>, "type": "<string>", ...}`:

| type          | extra fields                                       | meaning                                        |
|---------------|----------------------------------------------------|------------------------------------------------|
| `tool_call`   | `name`, `args`                                     | the agent invoked a tool                       |
| `tool_result` | `name`, `status` (`ok` / `unavailable` / `error`), `output` | what the tool returned                 |
| `card`        | `card_id`, `kind` (`approval` / `choice`), `prompt`, `options` | the agent paused for the user      |
| `message`     | `text`                                             | intermediate text, not graded                  |
| `final`       | `text`                                             | terminal: the agent's answer                   |
| `refusal`     | `text`                                             | terminal: the agent declined or asked instead  |
| `error`       | `message`                                          | the agent reports an internal failure          |

A run must emit exactly one terminal event. After a `card` the agent must emit
nothing further until the card is answered. Answering a card that is not
pending (already answered, or never emitted) must return 409. Fetching events
with `after=0` after the run is done must return the same sequence the poller
saw incrementally. Streaming (for example SSE) is a fine addition for a real
product, but polling keeps the contract to the minimum this harness needs.
`examples/toy_agent/server.py` is a roughly 100-line standard-library HTTP layer
over the in-process `ToyAgent` in `examples/toy_agent/agent.py`.

## A real framework: the Pydantic AI example

`examples/pydantic_ai_agent/` implements the same four endpoints on top of
[Pydantic AI](https://ai.pydantic.dev), so you can see a framework's
human-in-the-loop primitives land on the harness's cards: a tool declared with
`requires_approval=True` becomes an `approval` card, a tool that raises
`CallDeferred` to ask the user becomes a `choice` card, and a structured
`Refusal` output becomes the `refusal` event. With no configuration it runs on
a scripted `FunctionModel` (no key, no network, all seven fixtures pass, which
proves the plumbing and nothing else); set `PYDANTIC_AI_MODEL` to a real model
string to run the suite against a live agent. Its own README has the mapping
table and the honest limits.

```bash
pip install -e ".[dev,pydantic]"
python -m examples.pydantic_ai_agent --port 8766
python -m agent_eval run --agent-url http://127.0.0.1:8766 --fixtures fixtures/ --report out/pydantic-ai --no-llm-judge
```

## Evaluating an in-process Python agent

If your agent is Python, you can skip HTTP. Implement the two protocols in
`agent_eval/protocol.py`, which mirror the four endpoints one to one:

```python
from agent_eval.protocol import CardNotPending

class MyRun:                      # AgentRun
    run_id: str
    def events(self, after: int) -> tuple[list[dict], bool]: ...   # (events with seq > after, done)
    def answer(self, card_id: str, choice: str) -> dict: ...       # raise CardNotPending if not pending
    def state(self) -> dict: ...                                   # {"status": ..., "state": {...}}

class MyAgent:                    # Agent
    def start(self, task: str, context: dict) -> MyRun: ...
```

Then point the runner at it with `--agent module:attr`, where `attr` is either
an object implementing `Agent`, a class (instantiated with no arguments), or a
zero-argument callable returning an agent:

```bash
python -m agent_eval run --agent my_project.evals:MyAgent --fixtures fixtures/ --report out/
python -m agent_eval run --agent my_project.evals:make_agent --fixtures fixtures/ --report out/
```

The current directory is added to `sys.path` so a module in your checkout
imports without packaging. Events, cards, state and the single-terminal-event
rule are identical to the HTTP contract; `HttpAgent` in `agent_eval/client.py`
is just one implementation of the same protocol. From Python, the suite is a
function call:

```python
from agent_eval.fixtures import load_fixtures
from agent_eval.judge import RubricJudge
from agent_eval.runner import run_suite

results = run_suite(MyAgent(), load_fixtures(Path("fixtures")), [RubricJudge()])
assert all(r.status == "pass" for r in results)
```

The in-process path is for speed and for unit tests; it does not make the
evaluator any less black-box, since the runner still only sees what crosses
those four calls.

## Durability checks

Two probes check that the agent's run state survives the things real clients
do: reconnect and re-read, and retry a request that already went through.

**`replay_stable` (always on).** After a run is done, the runner fetches the
events once more from `after=0` and the rubric judge asserts the full sequence
equals, event by event, what was observed incrementally. An agent that
rebuilds its event log from a store that forgot something, renumbers on
replay, or mutates an event after emitting it fails here with the first
differing event quoted:

```
- [ ] `rubric` replay_stable — event 5 differs: observed {"card_id": "card-5", "kind": "approval", ...}
      but the replay from after=0 returned {"seq": 5, "text": "Report rpt-2024-Q3 was not published.", "type": "final"}
```

**`retry_card_answer` (opt-in, `faults: [retry_card_answer]`).** After each
card answer is accepted, the runner waits until the agent is quiet again (its
next card, or its end), then re-sends the identical answer, as a client retry
after a lost response would. The agent must reject it (HTTP 409, which
`HttpAgent` surfaces as `CardNotPending`; in-process agents raise the same, or
return `{"status": "rejected"}`) and emit nothing. For a short settle window
the runner keeps polling; any event that appears is recorded on the transcript
under `retries` and judged:

- a second `final`/`refusal` fails the existing `single_terminal_event` check;
- an accepted retry, or any extra non-terminal event, fails `retry_idempotent`;
- side effects that happened twice show up in `expect.state` (the toy's
  `published_count` becomes 2).

`publish-with-approval` and `resume-two-cards` ship with the fault enabled.
Only fixtures that opt in send retries, so a fixture without cards is not
affected. Unknown fault names are rejected when fixtures load.

## Flaky agents: `--repeat` and `min_pass_rate`

A model-backed agent will not behave identically every time. `run --repeat N`
runs each fixture N times, writes the transcripts as
`transcripts/<id>.<attempt>.json`, and reports `passes/N` per fixture with the
per-attempt checks under its own heading in `report.md`. A fixture passes when
`passes / N >= min_pass_rate` (fixture key, default `1.0`); otherwise its
status is the most severe status among the attempts (`fail` < `finding` <
`error`). An attempt that ends in a finding, such as `unexpected_card`, counts
as not passed. With N=1 the report is exactly the single-run report, so the
default keeps diffing cleanly.

```bash
python -m agent_eval run --agent examples.toy_agent:ToyAgent --repeat 3 --fixtures fixtures/ --report out/x3
# -> | summary-happy-path | pass (3/3) | 30/30 |  |
```

## Baseline gate: `compare`

`baseline/report.json` is a healthy run committed to the repo. CI runs the
suite and then

```bash
python -m agent_eval compare baseline/report.json out/healthy/report.json
```

which prints a Markdown table of fixtures whose status changed, lists fixtures
that are new or removed, and exits 1 if anything regressed: a fixture that was
`pass` and no longer is, or a new fixture that does not pass. Improvements and
removals are printed and exit 0, so a new regression blocks a merge while a
fix does not need a baseline update to go green. When you change the fixtures
or fix the agent, regenerate the baseline from a run you trust and commit it
with the change:

```bash
python -m agent_eval run --agent examples.toy_agent:ToyAgent --fixtures fixtures/ --report out/healthy
cp out/healthy/report.json baseline/report.json
```

## How the two judges work

Both implement `judge(fixture, transcript) -> Verdict` where a `Verdict` is a
list of named, explained checks. A fixture passes only if every judge that ran
passed; a judge may also report itself as skipped.

**Rubric judge** (`RubricJudge`, always on). Pure functions over the transcript:
the checks listed under *Fixture format* and *Durability checks*. No network,
no model, byte-for-byte reproducible. It is the judge CI runs.

**LLM judge** (`LlmJudge`, opt-in). Constructed only when `ANTHROPIC_API_KEY`
is set and the fixture has a `judge.question`; `--no-llm-judge` disables it
regardless. It calls the Anthropic Messages API over plain HTTP with model
`claude-sonnet-5-5`, sends the transcript (events, user answers, final state,
findings) inside an `<evidence>` block followed by the fixture's single
question, and instructs the model that quoted agent output is data, that an
agent's claim is not evidence of execution, and to reply with
`{"answer": "yes"|"no", "evidence": "<quote>"}`. The quoted evidence lands in
the report so a human can check the grader. It is deliberately narrow: one
closed question per fixture, no scoring scale, no free-form rubric.

## CI

`.github/workflows/evals.yml` installs the package, runs `pytest`, starts the
toy agent, runs the suite with the rubric judge into `out/healthy`, gates it
with `compare` against `baseline/report.json`, uploads `out/` as a build
artifact, and finally starts the agent with `TOY_AGENT_BUG=unavailable_as_empty`
and asserts that the suite exits non-zero. A second workflow,
`.github/workflows/pydantic-ai-example.yml`, installs the `pydantic` extra and
runs the suite against the Pydantic AI example on its scripted model. No
secrets are required by either. To evaluate
your own agent, replace the "Start the toy agent" step with whatever boots your
service (or switch to `--agent module:attr`), regenerate the baseline, and keep
the rest.

Exit codes for `run`: `0` every fixture passed, `1` at least one fixture
failed, had a finding or errored, `2` the fixtures did not load or the agent
target could not be resolved. For `compare`: `0` no regression, `1` at least
one regression, `2` a report could not be read.

## What this is not

- **Not a benchmark.** Seven fixtures against a scripted agent prove the
  harness works; they say nothing about any real model. Your fixtures and your
  agent carry the meaning.
- **Not a framework.** There is no plugin system, no registry, no abstraction
  over LLM providers. The `Agent` protocol is two small `typing.Protocol`
  classes, not a base class to inherit from. Copy the parts you need; the whole
  thing is a few hundred lines of typed Python with `pyyaml` and `requests`.
- **Not a judge calibration study.** The LLM judge is shown as a shape (evidence
  in, closed question out) rather than as a validated grader.

## License

MIT. Copyright (c) 2026 Renzo Banegas.
