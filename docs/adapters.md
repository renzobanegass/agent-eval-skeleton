# Adapters: wrapping your agent

The harness only speaks the four-endpoint contract
([docs/http-contract.md](http-contract.md)). `agent_eval.adapters` ships the
part every adapter would otherwise re-implement: the run bookkeeping
(`InMemoryRun`), the agent registry (`InMemoryAgent`) and a standard-library
HTTP router (`serve_http`). Your job shrinks to one method: run your agent and
call `emit` and `ask` at the right moments.

Status of the code on this page: the toy agent, the Pydantic AI example and
the LangGraph example in `examples/` are built on the kit and are tested in CI.
The OpenAI Agents SDK and custom-loop sections are **untested sketches**: they
show where the seams are, against framework APIs as documented at the time of
writing, and will need adjusting to your versions. Run `agent-eval doctor`
against whatever you build; it probes exactly the things adapters get wrong.

## The kit

```python
from agent_eval.adapters import InMemoryAgent, InMemoryRun, serve_http
```

`InMemoryRun` is a base class implementing `events(after)`, `answer(card_id,
choice)` and `state()` over an in-memory journal (`agent_eval/adapters/memory.py`). It enforces the contract so
you do not have to: contiguous `seq`, one pending card at a time, `409` / `422`
/ `404` semantics for answers (`CardNotPending`, `InvalidChoice`,
`CardNotFound` in-process), `already_answered` for an identical retry, the
closed status enum and the `terminal` flag, identity passthrough, and
`client_request_id` idempotency on start. You drive it with two calls:

| call | what it does |
|---|---|
| `self.emit(type, **fields) -> int` | appends an event with the next `seq`; returns the `seq` |
| `self.ask(kind, prompt, options=None) -> str` | emits a `card`, marks the run `waiting_for_user`, and **blocks** until the harness answers; returns the chosen option (or the free text of a `question` card) |

Your subclass implements `run(self) -> None` as plain sequential code; the kit
runs it on a daemon thread per run, so the HTTP handler and the poller stay
responsive while `ask` waits. It decides the status from what you emit
(`running` → `waiting_for_user` while a card is pending → `completed` /
`refused` / `failed` for `final` / `refusal` / `error`), derives the `terminal`
flag, and turns a `run()` that raises, or returns without a terminal event,
into an `error` event so the harness never waits on a run that silently
stopped. The attributes you touch: `self.task`, `self.context`, `self.run_id`,
`self.public_state` (the dict `GET /runs/{id}` returns as `state`; set it in
`__init__` or fill it as you go) and `self.identity` (set by the agent). If
you need the two halves of `ask` separately (for example to emit the card from
one callback and collect the answer in another), they are `post_card(...) ->
card_id` and `await_answer(card_id) -> str`.

`InMemoryAgent(run_factory, *, identity=None)` keeps the run registry and
implements `Agent.start` (idempotent by `client_request_id`) and `health`.
`run_factory` is any `(task, context) -> InMemoryRun`; a subclass whose
`__init__` takes `(task, context)` is one, so `InMemoryAgent(MyRun)` works.

`serve_http(agent_factory, host, port, *, identity=None)` returns a
`ThreadingHTTPServer` (not yet serving; call `.serve_forever()`, or run it in a
thread and read `.url`) that maps the HTTP contract onto any `Agent`: routes,
JSON parsing with a `400` envelope on bad bodies, `/health`, the error
envelope on every error, `client_request_id` on `POST /runs`, and
`Retry-After` on the `overload()` test hook. `port=0` picks a free port.

## A custom loop (the shape everything else reduces to)

Any agent loop is "call the model, run tools, repeat, sometimes stop to ask".
Each of those is one `emit` or one `ask`:

```python
# untested sketch
from agent_eval.adapters import InMemoryAgent, InMemoryRun, serve_http


class MyRun(InMemoryRun):
    def __init__(self, task, context):
        super().__init__(task, context)
        self.public_state = {"published_count": 0}

    def run(self) -> None:
        task, ctx = self.task, self.context
        messages = [{"role": "user", "content": task}]
        for _ in range(12):  # loop guard
            step = call_model(messages, tools=TOOLS)  # your model call
            if step.text and not step.tool_calls:
                self.emit("final", text=step.text)
                return
            for call in step.tool_calls:
                if call.name in NEEDS_APPROVAL:
                    answer = self.ask(
                        "approval", f"Run {call.name} with {call.args}?", options=["approve", "reject"]
                    )
                    if answer != "approve":
                        self.emit("final", text=f"Stopped: {call.name} was not approved.")
                        return
                self.emit("tool_call", name=call.name, args=call.args, call_id=call.id)
                status, output = run_tool(call)  # ("ok"|"unavailable"|"error", payload)
                self.emit("tool_result", name=call.name, status=status, output=output, call_id=call.id)
                messages.append(tool_message(call, output))
                if call.name == "publish_report" and status == "ok":
                    self.public_state["published_count"] += 1  # what GET /runs/{id}.state returns
        self.emit("error", message="loop guard: 12 steps without a final answer")


if __name__ == "__main__":
    agent = InMemoryAgent(MyRun, identity={"name": "my-agent", "version": "1.0"})
    serve_http(lambda: agent, host="127.0.0.1", port=8765).serve_forever()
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

See `examples/langgraph_agent/`: a two-node `StateGraph` on the kit, tested in
CI (`tests/test_langgraph_example.py`, `.github/workflows/langgraph-example.yml`),
with its own README describing the mapping and its limits. LangGraph's
human-in-the-loop primitive is `interrupt(value)` inside a node: the graph
stops, `invoke` returns with an `__interrupt__` entry carrying `value`, and you
resume with `Command(resume=answer)` on the same `thread_id`. That is a card,
and the run loop is the whole adapter:

```python
# examples/langgraph_agent/server.py, trimmed
class ReportRun(InMemoryRun):
    def run(self) -> None:
        config: RunnableConfig = {"configurable": {"thread_id": self.run_id}}
        result = self.graph.invoke({"messages": [HumanMessage(...)]}, config, context=self.tool_context)
        while result.get("__interrupt__"):
            payload = result["__interrupt__"][0].value  # {"kind", "prompt", "options"?} from the node
            answer = self.ask(payload["kind"], payload["prompt"], payload.get("options"))
            result = self.graph.invoke(Command(resume=answer), config, context=self.tool_context)
        kind, text = final_answer(result["messages"])  # "final" | "refusal" (a `refuse` tool call)
        self.emit(kind, text=text)
```

Three things the example settles that the sketch this replaced did not:

- **Tool events come from a hand-written `tools` node, not `ToolNode`.** The
  node is where the interrupts and the events live: for each tool call it
  interrupts first (`publish_report` → `approval`, `ask_user` → `choice` or
  `question`), or runs the tool between a `tool_call` and a `tool_result`
  emitted through an `Observer` the run implements with `self.emit`. The run
  object reaches the node as LangGraph 1.x runtime `context` (a dataclass
  passed to `invoke(..., context=...)`), which the checkpointer never
  serialises.
- **Node replay.** After a resume LangGraph re-runs the interrupted node from
  its start, so anything before the `interrupt()` happens twice. The node keeps
  side effects after the interrupt and memoises each tool execution by
  `tool_call_id`, so a replay returns the stored `ToolMessage` instead of
  running the tool and emitting its events again. The test asserts one
  `tool_call`/`tool_result` pair per approved publish.
- **A checkpointer is required** (`MemorySaver` is enough for an evaluation
  server) and the kit refuses a second answer to an answered card, so a retried
  `POST .../cards/{id}` cannot resume the graph twice.

## OpenAI Agents SDK

The Agents SDK runs a loop for you; tool approval is a `needs_approval` flag
on a function tool, and the run result exposes the pending approvals as
interruptions you approve or reject before resuming from the saved run state.

```python
# untested sketch — against the Agents SDK's tool-approval interruptions
from agents import Agent, Runner, function_tool
from agent_eval.adapters import InMemoryRun


class AgentsSdkRun(InMemoryRun):
    agent = Agent(
        name="report-assistant",
        instructions=INSTRUCTIONS,
        tools=[fetch_metrics, function_tool(publish_report, needs_approval=True)],
    )

    def run(self) -> None:
        result = Runner.run_sync(self.agent, input=self.task, context=self.context)
        while result.interruptions:
            state = result.to_state()
            for item in result.interruptions:
                answer = self.ask(
                    "approval",
                    f"Call {item.raw_item.name} with {item.raw_item.arguments}?",
                    options=["approve", "reject"],
                )
                (state.approve if answer == "approve" else state.reject)(item)
            result = Runner.run_sync(self.agent, state)
        self._translate(result.new_items)
        self.emit(
            "final",
            text=result.final_output if isinstance(result.final_output, str) else str(result.final_output),
        )

    def _translate(self, items) -> None:
        for item in items:  # ToolCallItem / ToolCallOutputItem pairs
            if item.type == "tool_call_item":
                self.emit(
                    "tool_call",
                    name=item.raw_item.name,
                    args=json.loads(item.raw_item.arguments),
                    call_id=item.raw_item.call_id,
                )
            elif item.type == "tool_call_output_item":
                self.emit(
                    "tool_result",
                    name=item.raw_item.name if hasattr(item.raw_item, "name") else "?",
                    status="ok",
                    output=item.output,
                    call_id=item.raw_item["call_id"],
                )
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

See `examples/pydantic_ai_agent/`: it is the kit plus the framework, about 500
lines including the scripted model and the fake tools, with its own README describing the mapping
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
