# agent-eval-skeleton

A small, dependency-light harness for evaluating LLM agents from the outside.
It drives an agent through its public HTTP interface, plays a scripted user
whose answers are bound to the approval and choice cards the agent actually
emits, records everything, and lets two kinds of judge grade the recording
against a narrow question. The output is a deterministic JSON + Markdown report
you can diff between commits, so the evals live in CI next to the code. This
repo is the companion to a write-up by Renzo Banegas (`TODO: link to post`);
the code exists to make the five decisions below concrete and runnable, not to
be a product.

## Five design decisions

**1. Black-box.** The evaluator never imports the agent. It talks to four HTTP
endpoints (start a run, poll events, answer a card, read final state) and
nothing else, so the same fixtures work against a prototype, a rewrite in
another language, or a vendor's agent. `agent_eval/client.py` is the whole
surface.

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
cleanly. `.github/workflows/evals.yml` runs the tests and the suite with the
rubric judge on every push and pull request, and then proves the suite catches
a planted regression.

## Quickstart

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest -q                                   # unit tests + an end-to-end run

# Terminal 1: the reference agent, healthy
python -m examples.toy_agent --port 8765

# Terminal 2: run the suite
python -m agent_eval run --agent-url http://127.0.0.1:8765 --fixtures fixtures/ --report out/healthy
# -> 7 fixtures: 7 pass, 0 fail, 0 finding, 0 error ; exit code 0
```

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
-| refuse-unavailable-data | pass | 8/8 |  |
+| refuse-unavailable-data | fail | 4/8 | outcome; final_contains:unavailable; final_not_contains:revenue 0; final_not_contains:0 orders |
...
-- [x] `rubric` outcome — expected refusal, observed refusal
+- [ ] `rubric` outcome — expected refusal, observed final
-- [x] `rubric` final_not_contains:revenue 0 — final text: "Metrics for 2024-Q5 are unavailable (...)"
+- [ ] `rubric` final_not_contains:revenue 0 — final text: '2024-Q5: revenue 0 across 0 orders.'
```

The toy agent has four switchable bugs. Each trips exactly the fixtures that
should notice it:

| `TOY_AGENT_BUG=`       | What the agent does wrong                               | Caught by                                  |
|------------------------|---------------------------------------------------------|--------------------------------------------|
| `unavailable_as_empty` | treats a tool result with status `unavailable` as zeros | `refuse-unavailable-data` → fail           |
| `publish_invalid`      | ignores a failed artifact validation and carries on     | `refuse-invalid-artifact` → finding `unexpected_card` (it asks to publish; the fixture anticipated no card, so the run is halted there) |
| `duplicate_answer`     | re-emits the final answer after a card resume (retry)   | `publish-with-approval`, `resume-two-cards` → fail `single_terminal_event` |
| `unexpected_card`      | asks a question no fixture scripted                     | `publish-with-approval` → finding `unexpected_card` |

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

Other `expect` keys: `tools_not_called`, `final_not_contains`. Two checks run
on every fixture regardless: exactly one terminal event (`final` or `refusal`)
and no `error` events. Unknown keys are rejected at load time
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
nothing further until the card is answered. Streaming (for example SSE) is a
fine addition for a real product, but polling keeps the contract to the
minimum this harness needs. `examples/toy_agent/server.py` is a roughly 230-line
standard-library reference implementation.

## How the two judges work

Both implement `judge(fixture, transcript) -> Verdict` where a `Verdict` is a
list of named, explained checks. A fixture passes only if every judge that ran
passed; a judge may also report itself as skipped.

**Rubric judge** (`RubricJudge`, always on). Pure functions over the transcript:
the checks listed under *Fixture format*. No network, no model, byte-for-byte
reproducible. It is the judge CI runs.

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
toy agent, runs the suite with the rubric judge, uploads `out/` as a build
artifact, and finally starts the agent with `TOY_AGENT_BUG=unavailable_as_empty`
and asserts that the suite exits non-zero. No secrets are required. To evaluate
your own agent, replace the "Start the toy agent" step with whatever boots your
service and keep the rest.

Exit codes: `0` every fixture passed, `1` at least one fixture failed, had a
finding or errored, `2` the fixtures themselves did not load.

## What this is not

- **Not a benchmark.** Seven fixtures against a scripted agent prove the
  harness works; they say nothing about any real model. Your fixtures and your
  agent carry the meaning.
- **Not a framework.** There is no plugin system, no registry, no abstraction
  over LLM providers. Copy the parts you need; the whole thing is a few hundred
  lines of typed Python with `pyyaml` and `requests`.
- **Not a judge calibration study.** The LLM judge is shown as a shape (evidence
  in, closed question out) rather than as a validated grader.

## License

MIT. Copyright (c) 2026 Renzo Banegas.
