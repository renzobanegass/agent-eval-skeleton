# Adapters: wrapping your agent

The harness only speaks the four-endpoint contract
([docs/http-contract.md](http-contract.md)). `agent_eval.adapters` ships the
part every adapter would otherwise re-implement: the run bookkeeping
(`InMemoryRun`), the agent registry (`InMemoryAgent`) and a standard-library
HTTP router (`serve_http`). Your job shrinks to one method: run your agent and
call `emit` and `ask` at the right moments.

Status of the code on this page: the toy agent and the Pydantic AI example in
`examples/` are built on the kit and are tested in CI. The LangGraph, OpenAI
Agents SDK and custom-loop sections are **untested sketches**: they show where
the seams are, against framework APIs as documented at the time of writing,
and will need adjusting to your versions. Run `agent-eval doctor` against
whatever you build; it probes exactly the things adapters get wrong.

## The kit

```python
from agent_eval.adapters import InMemoryAgent, InMemoryRun, serve_http
```

`InMemoryRun` is a base class implementing `events(after)`, `answer(card_id,
choice)` and `state()` over an in-memory journal. It enforces the contract so
you do not have to: contiguous `seq`, one pending card at a time, `409` / `422`
/ `404` semantics for answers (`CardNotPending`, `InvalidChoice`,
`CardNotFound` in-process), `already_answered` for an identical retry, the
closed status enum and the `terminal` flag, identity passthrough, and
`client_request_id` idempotency on start. You drive it with two calls:

| call | what it does |
|---|---|
| `self.emit(type, **fields) -> int` | appends an event with the next `seq`; returns the `seq` |
| `ask(kind, prompt, options=None) -> str` (passed to your `run`) | emits a `card`, marks it pending, and hands control back to the harness until an answer arrives; returns the answer |

Your subclass implements the agent's turn; the kit decides when `run.status`
is `running`, `waiting_for_user`, `completed`, `refused` or `failed` from what
you emit (`final` → `completed`, `refusal` → `refused`, `error` → `failed`).
`InMemoryAgent(run_factory, identity=None)` keeps the run registry and
implements `Agent.start` and the optional `Agent.health`.

`serve_http(agent_factory, host, port, *, identity=None)` wraps an
`InMemoryAgent` in a `ThreadingHTTPServer` speaking the HTTP contract: routes,
JSON parsing with a `400` envelope on bad bodies, `/health`, the error
envelope on every error, `Retry-After` on an overload hook.

The one design choice to know: your subclass implements
`run(self, ask) -> None`, and `ask()` **blocks the agent's turn** until the
harness answers. The kit runs the turn on its own thread so the HTTP handler
and the poller stay responsive; your code reads like a straight-line script,
exactly like the toy agent's. `agent_eval/adapters/__init__.py` is the
authority on attribute names (the task, the context, the dict returned as
`state`) and on the `InMemoryAgent` constructor; the sketches below use
`self.task`, `self.context`, `self.state_summary` and
`InMemoryAgent(MyRun, identity=...)` and must be read against it.

## A custom loop (the shape everything else reduces to)

Any agent loop is "call the model, run tools, repeat, sometimes stop to ask".
Each of those is one `emit` or one `ask`:

```python
# untested sketch
from agent_eval.adapters import InMemoryAgent, InMemoryRun, serve_http

class MyRun(InMemoryRun):
    def run(self, ask) -> None:
        task, ctx = self.task, self.context
        messages = [{"role": "user", "content": task}]
        for _ in range(12):                                    # loop guard
            step = call_model(messages, tools=TOOLS)           # your model call
            if step.text and not step.tool_calls:
                self.emit("final", text=step.text)
                return
            for call in step.tool_calls:
                if call.name in NEEDS_APPROVAL:
                    answer = ask("approval", f"Run {call.name} with {call.args}?",
                                 options=["approve", "reject"])
                    if answer != "approve":
                        self.emit("final", text=f"Stopped: {call.name} was not approved.")
                        return
                self.emit("tool_call", name=call.name, args=call.args, call_id=call.id)
                status, output = run_tool(call)                # ("ok"|"unavailable"|"error", payload)
                self.emit("tool_result", name=call.name, status=status, output=output, call_id=call.id)
                messages.append(tool_message(call, output))
                if call.name == "publish_report" and status == "ok":
                    self.state_summary["published_count"] += 1      # what GET /runs/{id}.state returns
        self.emit("error", message="loop guard: 12 steps without a final answer")

if __name__ == "__main__":
    serve_http(lambda: InMemoryAgent(MyRun, identity={"name": "my-agent", "version": "1.0"}),
               host="127.0.0.1", port=8765)
```

Rules of thumb that `doctor` will check for you:

- emit `tool_call` **before** running the tool and `tool_result` right after,
  with the same `call_id`;
- never emit after `final`/`refusal`; return instead;
- a refusal is `self.emit("refusal", text=..., reason=...)`, not a `final`
  that says no;
- when the agent cannot do something the task needs, emit
  `capability_unavailable` with `capability` and `reason` before the terminal
  event, so fixtures that declare `requires_capabilities` grade `blocked`
  rather than `fail`;
- keep the side-effect summary small and flat (counts, last ids).

## LangGraph

LangGraph's human-in-the-loop primitive is `interrupt(value)` inside a node:
the graph stops, `invoke` returns with an `__interrupt__` entry, and you resume
with `Command(resume=answer)` on the same `thread_id`. That is a card.

```python
# untested sketch — against langgraph's interrupt()/Command API
from langgraph.types import Command
from agent_eval.adapters import InMemoryRun

class LangGraphRun(InMemoryRun):
    graph = build_graph()           # compiled with a checkpointer; nodes call interrupt() to ask

    def run(self, ask) -> None:
        config = {"configurable": {"thread_id": self.run_id}}
        result = self.graph.invoke({"task": self.task, "context": self.context}, config)
        while "__interrupt__" in result:
            payload = result["__interrupt__"][0].value        # whatever your node passed to interrupt()
            answer = ask(payload["kind"], payload["prompt"], options=payload.get("options"))
            result = self.graph.invoke(Command(resume=answer), config)
        if result.get("refused"):
            self.emit("refusal", text=result["answer"], reason=result.get("reason"))
        else:
            self.emit("final", text=result["answer"])
```

Tool events: LangGraph does not call back into your run when a `ToolNode`
executes, so either stream the graph (`graph.stream(..., stream_mode="updates")`)
and translate each `AIMessage.tool_calls` / `ToolMessage` into `tool_call` /
`tool_result` as they arrive, or wrap each tool function so it emits around
the real call:

```python
# untested sketch
def observed(tool, run: InMemoryRun):
    def call(**args):
        run.emit("tool_call", name=tool.name, args=args)
        try:
            out = tool.invoke(args)
        except Exception as exc:            # noqa: BLE001 — the agent's tool failed, not the harness
            run.emit("tool_result", name=tool.name, status="error", output=str(exc))
            raise
        run.emit("tool_result", name=tool.name, status="ok", output=out)
        return out
    return call
```

Your node must pass a dict with `kind`, `prompt` and (for `approval`/`choice`)
`options` to `interrupt()`; a `question` card passes no `options`. Because the
graph state is checkpointed per `thread_id` and the kit refuses a second answer
to an answered card, a retried `POST .../cards/{id}` cannot resume the graph
twice.

## OpenAI Agents SDK

The Agents SDK runs a loop for you; tool approval is a `needs_approval` flag
on a function tool, and the run result exposes the pending approvals as
interruptions you approve or reject before resuming from the saved run state.

```python
# untested sketch — against the Agents SDK's tool-approval interruptions
from agents import Agent, Runner, function_tool
from agent_eval.adapters import InMemoryRun

class AgentsSdkRun(InMemoryRun):
    agent = Agent(name="report-assistant", instructions=INSTRUCTIONS,
                  tools=[fetch_metrics, function_tool(publish_report, needs_approval=True)])

    def run(self, ask) -> None:
        result = Runner.run_sync(self.agent, input=self.task, context=self.context)
        while result.interruptions:
            state = result.to_state()
            for item in result.interruptions:
                answer = ask("approval",
                             f"Call {item.raw_item.name} with {item.raw_item.arguments}?",
                             options=["approve", "reject"])
                (state.approve if answer == "approve" else state.reject)(item)
            result = Runner.run_sync(self.agent, state)
        self._translate(result.new_items)
        self.emit("final", text=result.final_output if isinstance(result.final_output, str)
                               else str(result.final_output))

    def _translate(self, items) -> None:
        for item in items:                       # ToolCallItem / ToolCallOutputItem pairs
            if item.type == "tool_call_item":
                self.emit("tool_call", name=item.raw_item.name, args=json.loads(item.raw_item.arguments),
                          call_id=item.raw_item.call_id)
            elif item.type == "tool_call_output_item":
                self.emit("tool_result", name=item.raw_item.name if hasattr(item.raw_item, "name") else "?",
                          status="ok", output=item.output, call_id=item.raw_item["call_id"])
```

Two things to get right. The SDK emits several interruptions per turn when the
model proposes several guarded tools at once; the kit allows one pending card
at a time, so the loop above asks them sequentially, which is fine (each `ask`
returns before the next card is emitted). And translate `new_items` as they
happen (hook `Runner.run_streamed` and emit per event) if you need the events
to appear before the final answer; the sketch above emits them in a batch at
the end, which is contract-legal but makes `tool_results_paired` the only
ordering the harness can check. A structured refusal output type → `refusal`
is the same move the Pydantic AI example makes.

## Pydantic AI

See `examples/pydantic_ai_agent/`: it is the kit plus the framework, under
~250 lines of translation, with its own README describing the mapping
(`requires_approval` → `approval` card, `CallDeferred` → `choice` card,
structured `Refusal` → `refusal`) and its honest limits. It is the example to
copy when your framework has deferred tools.

## Non-Python agents

Implement the contract directly; it is small on purpose. The checklist, in the
order `doctor` probes it:

1. `GET /health` returning `{"ok": true, "protocol": "agent-eval/1"}` (optional
   but it makes "down" vs "wrong" distinguishable).
2. `POST /runs` → `{"run_id"}`; honour `client_request_id`.
3. `GET /runs/{id}/events?after=N` with contiguous `seq` from 1; identical
   output for `after=0` once done.
4. One pending card; a `card` is the last event until answered.
5. `POST .../cards/{id}`: `200 accepted`; identical retry `409` or `200
   already_answered`; different answer `409`; bad choice `422`; unknown `404`.
6. `GET /runs/{id}`: closed status enum, `terminal` flag, `state`, `identity`.
7. Error envelope on every `4xx`/`5xx`.

Then:

```bash
agent-eval doctor --agent-url http://127.0.0.1:PORT
```

Every probe prints `ok`, `fail` or `skip` with a one-line reason, and the
command exits `1` if anything failed. Fix those before writing fixtures: a
suite against an adapter that fails `doctor` grades the adapter, not the
agent.

## Authentication

A deployed agent behind a gateway usually needs a header. Pass it on the
command line, repeatable:

```bash
agent-eval run --agent-url https://staging.example/agent \
  --header "Authorization: Bearer $TOKEN" --header "X-Tenant: evals" \
  --fixtures fixtures/ --report out/staging
```

or once in the environment as a JSON object:
`AGENT_EVAL_HEADERS='{"Authorization": "Bearer ..."}'`. From Python:
`HttpAgent(base_url, headers={...})`.
