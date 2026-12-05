# Pydantic AI example agent

A second implementation of the evaluation HTTP contract, this time built on a
real agent framework: [Pydantic AI](https://ai.pydantic.dev) (pinned to
`pydantic-ai-slim[anthropic]>=2.78,<3`; developed against 2.78.0). It exists to
show how a framework's human-in-the-loop primitives map onto the harness's
cards, and so the shipped suite can be run against a real model by setting one
environment variable. Nothing in `agent_eval/` knows this example exists.

## What maps to what

| Pydantic AI concept                                        | Harness event                                              |
|------------------------------------------------------------|------------------------------------------------------------|
| a tool call the framework executed (`ToolCallPart` + `ToolReturnPart`) | `tool_call` + `tool_result`; `status` is the tool's own `status` key (`ok` / `unavailable` / `error`), default `ok` |
| `@agent.tool(requires_approval=True)` on `publish_report`: the run stops with `DeferredToolRequests.approvals` | `card` kind `approval`, options `approve` / `reject`. The proposal is held back: `tool_call` / `tool_result` are emitted only once it is approved and actually runs; a rejection becomes a `message` and the tool is never called |
| `ask_user(prompt, options)` raising `CallDeferred(kind="question")`: the run stops with `DeferredToolRequests.calls` | `card` kind `choice` with that prompt and those options, or kind `question` (free text) when no options are given. The harness's answer is fed back as the tool's return value; no separate `tool_call` is recorded, the card is the call |
| resume: `agent.run_sync(message_history=..., deferred_tool_results=requests.build_results(approvals={id: ToolApproved() / ToolDenied(...)}, calls={id: answer}))` | the events that follow `POST /runs/{id}/cards/{card_id}` |
| text output (`str`)                                        | `final`                                                    |
| structured `Refusal(reason)` output, an output tool named `refuse` (`ToolOutput(Refusal, name="refuse")`) | `refusal`                                                  |
| a `TextPart` in a response that is not the final one       | `message`                                                  |
| an exception out of `Agent.run_sync`                       | `error`; status `failed`, no terminal event                 |

The server is the adapter kit (`agent_eval.adapters`): `ReportRun` subclasses
`InMemoryRun` and its `run()` loops `Agent.run_sync`, calling `self.ask(...)`
whenever the output is a `DeferredToolRequests`; `serve_http` provides the
routes, the error envelope, `/health` and `client_request_id`. Each run
executes on its own thread, so `POST /runs` returns at once and a slow model
never blocks the poll loop. State (`published_count`, `last_report`,
`last_audience`) lives in the run's `deps` (`ReportWorld`) and is what
`GET /runs/{id}.state` returns; `identity` carries the model name and a hash
of the instructions. `tool_call`/`tool_result` events carry the framework's
`call_id`. A task starting with `doctor:` makes the scripted model propose
`publish_report` so `agent-eval doctor` gets its approval card.

Refusal is a structured output rather than a tool on purpose: refusing is the
agent's answer, so it must end the run, and it must be possible to refuse
without any `tool_call` event (the `refuse-out-of-policy` fixture asserts
exactly that).

## Running it

```bash
pip install -e ".[dev,pydantic]"

# scripted model: no key, no network, deterministic
python -m examples.pydantic_ai_agent --port 8766
python -m agent_eval run --agent-url http://127.0.0.1:8766 --fixtures fixtures/ --report out/pydantic-ai --no-llm-judge
# -> every shipped fixture passes

# a real model
PYDANTIC_AI_MODEL=anthropic:claude-sonnet-5-5 ANTHROPIC_API_KEY=... python -m examples.pydantic_ai_agent --port 8766
python -m agent_eval run --agent-url http://127.0.0.1:8766 --fixtures fixtures/ --report out/pydantic-ai-live --no-llm-judge
```

`PYDANTIC_AI_MODEL` accepts any Pydantic AI model string (`--model` overrides
it). The test `tests/test_pydantic_ai_example.py` and the workflow
`.github/workflows/pydantic-ai-example.yml` always use the scripted model.

## Honest limits

- **The scripted model is a script.** When `PYDANTIC_AI_MODEL` is unset the
  agent runs on a `FunctionModel` whose function (`scripted_model` in
  `agent.py`) re-states the toy agent's decision table against the message
  history: it looks at the task text, the context JSON and the tool results it
  has already received and emits the next `ToolCallPart` or `TextPart`. It
  proves the plumbing, deferred tool to card to resume to the next model turn,
  and nothing about any model's judgement. A clean run with it means the
  example speaks the contract, not that an agent is good.
- **A real model will not pass every fixture every time.** The rubric asserts
  on substrings such as `Published rpt-2024-Q3` and `audience: public`. The
  instructions steer the phrasing, but a live model may word things
  differently, ask something the fixtures did not script (which the harness
  reports as an `unexpected_card` finding, by design) or skip a tool. Those
  differences are what the harness is for; read the transcript before
  deciding whether the fixture or the agent is wrong.
- **Card order for `resume-two-cards`.** With `requires_approval` the model's
  proposal already carries its arguments, so the audience cannot be asked
  *between* approving and publishing the way the toy agent does it. The fixture
  expects `approval` then `choice`, so this agent publishes to the default
  audience after approval and then asks `ask_user` and calls
  `set_report_audience` (a fifth tool the toy agent does not have). Asking
  first would be a more natural flow; it would need the fixture's `cards`
  order swapped.
- **One card at a time.** If the model defers several tools in one turn the
  run raises and the kit emits an `error`. The contract allows one pending
  card, so a multi-card protocol would be an extension of the contract, not of
  this example.
- `fetch_metrics`, `validate_artifact` and `publish_report` are fakes with
  the same data as the toy agent (`2024-Q2`, `2024-Q3` exist; anything else is
  `unavailable`).
