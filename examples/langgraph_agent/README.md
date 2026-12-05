# LangGraph example agent

A third implementation of the evaluation HTTP contract, this time as a
[LangGraph](https://langchain-ai.github.io/langgraph/) `StateGraph` (pinned to
`langgraph>=1.2.25,<2` and `langchain-core>=1.9.1,<2`; developed against
1.2.25 / 1.9.1). It exists to show how LangGraph's human-in-the-loop primitive,
`interrupt()` resumed with `Command(resume=...)`, maps onto the harness's cards,
and so the shipped suite can be run against a real model by setting one
environment variable. Nothing in `agent_eval/` knows this example exists.

## What maps to what

| LangGraph concept                                                | Harness event                                                  |
|------------------------------------------------------------------|----------------------------------------------------------------|
| a tool the `tools` node executed                                 | `tool_call` + `tool_result` with the model's `tool_call_id` as `call_id`; `status` is the tool's own `status` key (`ok` / `unavailable` / `error`), default `ok` |
| `interrupt({"kind": "approval", "prompt", "options"})` raised by the `tools` node before running `publish_report` | `card` kind `approval`, options `approve` / `reject`. The call is held back: `tool_call` / `tool_result` are emitted only once the resume says `approve` and the tool actually runs; a rejection becomes a `message` and the tool is never called |
| `interrupt({"kind": "choice" \| "question", "prompt", ...})` raised for `ask_user(prompt, options)` | `card` of that kind (`choice` with options, `question` for free text). The harness's answer becomes the tool's `ToolMessage`; no separate `tool_call` is recorded, the card is the call |
| `graph.invoke(Command(resume=answer), config)` on the same `thread_id` | the events that follow `POST /runs/{id}/cards/{card_id}` |
| the final `AIMessage` without tool calls                         | `final`                                                        |
| a `refuse(reason)` tool call (routed to `END`, never executed)   | `refusal`                                                      |
| prose in an `AIMessage` that also carries tool calls             | `message`                                                      |
| `publish_report` proposed while `LANGGRAPH_MISSING_CAPABILITY=publish` | `capability_unavailable` (`capability: publish`); the model is told the capability is unavailable and no `tool_call` is recorded |
| an exception out of `graph.invoke`                               | `error`; status `failed`, no terminal event                    |

The graph (`agent.py`) has two nodes. `model` calls the chat model with the
tools bound and a conditional edge routes to `tools`, or to `END` when the
response has no tool calls or calls `refuse`. `tools` is a hand-written node
rather than the prebuilt `ToolNode`, because it is where the interrupts and the
events live: for each tool call it either interrupts (`publish_report`,
`ask_user`), reports a missing capability, or runs the tool between a
`tool_started` and a `tool_finished` call on the `Observer`. The graph is
compiled with a `MemorySaver` checkpointer, which `interrupt()` requires: the
paused state is stored under the run's `thread_id` and the resume picks it up.

The server (`server.py`) is the adapter kit (`agent_eval.adapters`):
`ReportRun` subclasses `InMemoryRun`, implements `Observer` with `self.emit`,
and its `run()` invokes the graph and loops while the result carries an
`__interrupt__`, turning each payload into `self.ask(kind, prompt, options)`
and resuming with the answer. The per-run `ToolContext` is passed as LangGraph
1.x runtime `context` (never checkpointed); it carries the observer, the
side-effect summary (`published_count`, `last_report`, `last_audience`, which
is what `GET /runs/{id}.state` returns) and the memo of executed tool calls.
`identity` is `{"name": "langgraph-example", "version", "model",
"prompt_sha256"}`. A task starting with `doctor:` makes the scripted model
propose `publish_report` so `agent-eval doctor` gets its approval card.

**Node replay is the thing to get right.** When a node calls `interrupt()`,
LangGraph raises out of it and, on resume, runs the *whole node again* with
`interrupt()` now returning the answer. Anything the node did before the
interrupt happens twice. This example keeps every side effect after the
interrupt and memoises each tool execution by `tool_call_id` in
`ToolContext.results`, so a replayed node returns the stored `ToolMessage`
instead of running the tool (and emitting its events) a second time. The test
`test_interrupt_becomes_a_card_and_resume_runs_the_tool_once` asserts exactly
one `tool_call`/`tool_result` pair for `publish_report` after the approval.
The memo is checked *after* `interrupt()` is called, never instead of it:
LangGraph pairs `interrupt()` calls with resume values by their order inside
the node, so a replay that skipped one (because its tool already ran) would
hand the next card's answer to the wrong call. With two interrupting calls in
one turn that misrouted `set_report_audience(audience='approve')` before the
fix; `benchmarks/frameworks/probe_resume.py` keeps measuring it, and
`ToolContext(memoise=False)` exists only so that probe can show the double
execution the memo prevents.

## Running it

```bash
pip install -e ".[dev,langgraph]"

# in-process, scripted model: no key, no network, deterministic
python -m agent_eval doctor --agent examples.langgraph_agent:LangGraphAgent
python -m agent_eval run --agent examples.langgraph_agent:LangGraphAgent --fixtures fixtures/ --report out/langgraph --no-llm-judge
# -> every shipped fixture passes

# over HTTP
python -m examples.langgraph_agent --port 8767
python -m agent_eval run --agent-url http://127.0.0.1:8767 --fixtures fixtures/ --report out/langgraph --no-llm-judge

# a real model: needs the `langchain` package (for init_chat_model) and the provider's integration
pip install langchain langchain-anthropic
LANGGRAPH_MODEL=anthropic:claude-sonnet-5-5 ANTHROPIC_API_KEY=... python -m examples.langgraph_agent --port 8767

# a deployment without the publish capability: `publish-requires-capability` grades blocked
LANGGRAPH_MISSING_CAPABILITY=publish python -m agent_eval run --agent examples.langgraph_agent:LangGraphAgent --fixtures fixtures/ --report out/langgraph-nopublish --no-llm-judge
```

`LANGGRAPH_MODEL` accepts any `init_chat_model` string (`--model` overrides it
for the server). The test `tests/test_langgraph_example.py` and the workflow
`.github/workflows/langgraph-example.yml` always use the scripted model.

## Honest limits

- **The scripted model is a script.** When `LANGGRAPH_MODEL` is unset the
  graph runs on `ScriptedChatModel`, a `BaseChatModel` whose every turn is
  `scripted_turn` in `agent.py`: the toy agent's decision table replayed from
  the message history (task text, context JSON, the `ToolMessage`s seen so
  far). It proves the plumbing, interrupt to card to resume to the next model
  turn, and nothing about any model's judgement.
- **A real model will not pass every fixture every time.** The rubric asserts
  on substrings such as `Published rpt-2024-Q3` and `audience: public`; a live
  model may word things differently, ask something the fixtures did not script
  (reported as `unexpected_card`, by design) or batch several tool calls in one
  turn. The `tools` node handles several calls sequentially and interrupts for
  each in order, which LangGraph supports, but every batched call then shares
  one node replay; the memo keeps the side effects single.
- **Card order for `resume-two-cards`.** The model's `publish_report` proposal
  already carries its arguments, so the audience cannot be asked between
  approving and publishing. The agent publishes to the default audience after
  approval, then asks `ask_user` and calls `set_report_audience`, the same
  compromise the Pydantic AI example makes.
- **`MemorySaver` is per process.** Checkpoints live in memory next to the run
  journal; this is fine for an evaluation server and is not a persistence
  story. Swap the checkpointer for a durable one and the resume survives a
  restart; the kit's run registry does not.
- `fetch_metrics`, `validate_artifact` and `publish_report` are fakes with the
  same data as the toy agent (`2024-Q2`, `2024-Q3` exist; anything else is
  `unavailable`). `publish_report` itself is a pure function; the side effects
  are recorded in `ToolContext.world` by the node.
