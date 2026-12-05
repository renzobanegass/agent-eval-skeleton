# OpenAI Agents SDK example agent

A third implementation of the evaluation HTTP contract, built on the
[OpenAI Agents SDK](https://openai.github.io/openai-agents-python/) (pinned to
`openai-agents>=0.26.2,<1`; developed against 0.26.2). It exists to show how
the SDK's human-in-the-loop primitives (tool approval interruptions, run state
save and resume) map onto the harness's cards, and so the shipped suite can be
run against a real model by setting one environment variable. Nothing in
`agent_eval/` knows this example exists.

## What maps to what

| Agents SDK concept                                         | Harness event                                              |
|------------------------------------------------------------|------------------------------------------------------------|
| a function tool the SDK executed (`RunHooks.on_tool_start` / `on_tool_end`, with `ToolContext.tool_call_id` and `tool_arguments`) | `tool_call` + `tool_result`, emitted live with the SDK's `call_id`; `status` is the tool's own `status` key (`ok` / `unavailable` / `error`), default `ok` |
| `function_tool(needs_approval=True)` on `publish_report`: the run stops and `RunResult.interruptions` holds a `ToolApprovalItem` | `card` kind `approval`, options `approve` / `reject`. The proposal is held back: `tool_call` / `tool_result` are emitted only once it is approved and actually runs; a rejection becomes a `message` and the tool is never called |
| resume: `state = result.to_state()`; `state.approve(item)` or `state.reject(item, rejection_message=...)`; `Runner.run_sync(agent, state)` | the events that follow `POST /runs/{id}/cards/{card_id}` |
| `ask_user(prompt, options)`: a plain tool whose body calls back into the run (`ReportWorld.ask_user`, bound to `InMemoryRun.ask`) and blocks | `card` kind `choice` with that prompt and those options, or kind `question` (free text) when no options are given. The harness's answer is the tool's return value; no separate `tool_call` is recorded, the card is the call |
| `report_missing_capability(capability, reason)`: a tool the model calls when `publish_report` is not in its tool list (`is_enabled=False`, from `OPENAI_AGENTS_MISSING_CAPABILITY=publish`) | `capability_unavailable`; no `tool_call` recorded. A fixture with `requires_capabilities: [publish]` then grades `blocked` |
| structured output `Reply(kind="final", text)` (`output_type=Reply`) | `final`                                                    |
| structured output `Reply(kind="refusal", text)`            | `refusal`                                                  |
| a message item in a model response that also carries tool calls (`RunHooks.on_llm_end`) | `message`                                                  |
| an exception out of `Runner.run_sync` (`MaxTurnsExceeded`, a model error) | `error`; status `failed`, no terminal event                 |

The server is the adapter kit (`agent_eval.adapters`): `ReportRun` subclasses
`InMemoryRun` and its `run()` calls `Runner.run_sync`, loops while the result
has `interruptions`, asks one `approval` card per interruption (each `ask`
returns before the next card is emitted, so the kit's one-pending-card rule
holds even when the model proposes several guarded tools in one turn) and
resumes from the saved `RunState`; `serve_http` provides the routes, the error
envelope, `/health` and `client_request_id`. Each run executes on its own
thread, where `Runner.run_sync` owns its own event loop, so `POST /runs`
returns at once and a slow model never blocks the poll loop. State
(`published_count`, `last_report`, `last_audience`) lives in the run context
(`ReportWorld`, the SDK's `context=` object the tools receive through
`RunContextWrapper`) and is what `GET /runs/{id}.state` returns; `identity`
carries the model name and a hash of the instructions. A task starting with
`doctor:` makes the scripted model propose `publish_report` so
`agent-eval doctor` gets its approval card.

Refusal is a structured output rather than a tool on purpose: refusing is the
agent's answer, so it must end the run, and it must be possible to refuse
without any `tool_call` event (the `refuse-out-of-policy` fixture asserts
exactly that).

## Running it

```bash
pip install -e ".[dev,openai-agents]"

# scripted model: no key, no network, deterministic
python -m examples.openai_agents_agent --port 8767
python -m agent_eval doctor --agent-url http://127.0.0.1:8767
python -m agent_eval run --agent-url http://127.0.0.1:8767 --fixtures fixtures/ --report out/openai-agents --no-llm-judge
# -> every shipped fixture passes

# the same, in-process
python -m agent_eval run --agent examples.openai_agents_agent.server:from_env --fixtures fixtures/ --report out/openai-agents --no-llm-judge
OPENAI_AGENTS_MISSING_CAPABILITY=publish python -m agent_eval run --agent examples.openai_agents_agent.server:from_env --fixtures fixtures/ --report out/blocked --no-llm-judge
# -> publish-requires-capability is `blocked`; the other publish fixtures fail, as they should

# a real model
OPENAI_AGENTS_MODEL=gpt-5 OPENAI_API_KEY=... python -m examples.openai_agents_agent --port 8767
python -m agent_eval run --agent-url http://127.0.0.1:8767 --fixtures fixtures/ --report out/openai-agents-live --no-llm-judge
```

`OPENAI_AGENTS_MODEL` is any model name the SDK's default provider resolves
(`--model` overrides it); it needs `OPENAI_API_KEY`. The test
`tests/test_openai_agents_example.py` and the workflow
`.github/workflows/openai-agents-example.yml` always use the scripted model
and run with `OPENAI_API_KEY` unset.

## Honest limits

- **The scripted model is a script.** When `OPENAI_AGENTS_MODEL` is unset the
  runner gets a `ModelProvider` whose `Model` (`ScriptedReportModel` in
  `agent.py`) re-states the toy agent's decision table against the input items
  the SDK hands a model: it looks at the task text, the context JSON, the tools
  it was offered and the `function_call_output` items it has already received
  and returns the next `function_call` or the final JSON message. It proves the
  plumbing, interruption to card to `RunState` to resume, and nothing about any
  model's judgement. A clean run with it means the example speaks the contract,
  not that an agent is good.
- **A real model will not pass every fixture every time.** The rubric asserts
  on substrings such as `Published rpt-2024-Q3` and `audience: public`. The
  instructions steer the phrasing, but a live model may word things
  differently, ask something the fixtures did not script (which the harness
  reports as an `unexpected_card` finding, by design) or skip a tool. Those
  differences are what the harness is for; read the transcript before
  deciding whether the fixture or the agent is wrong.
- **Card order for `resume-two-cards`.** With `needs_approval` the model's
  proposal already carries its arguments, so the audience cannot be asked
  *between* approving and publishing the way the toy agent does it. The fixture
  expects `approval` then `choice`, so this agent publishes to the default
  audience after approval and then asks `ask_user` and calls
  `set_report_audience` (a fifth tool the toy agent does not have). Asking
  first would be a more natural flow; it would need the fixture's `cards`
  order swapped.
- **`ask_user` blocks inside the tool.** The SDK has no deferred-tool result
  the way Pydantic AI has `CallDeferred`; the tool simply waits on the card
  from inside the SDK's loop. That is fine here because each run has its own
  thread and event loop, and nothing else runs on them. An agent that runs
  tools concurrently would wait for the person before any sibling tool
  finishes.
- `fetch_metrics`, `validate_artifact` and `publish_report` are fakes with
  the same data as the toy agent (`2024-Q2`, `2024-Q3` exist; anything else is
  `unavailable`). Tools return JSON strings, which is what the SDK sends a
  model verbatim; the server parses them back for the `tool_result.output`.
