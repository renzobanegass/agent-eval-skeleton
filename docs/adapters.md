# Adapters: wrapping your agent

The harness only speaks the four-endpoint contract
([docs/http-contract.md](http-contract.md)). `agent_eval.adapters` ships the
part every adapter would otherwise re-implement: the run bookkeeping
(`InMemoryRun`), the agent registry (`InMemoryAgent`) and a standard-library
HTTP router (`serve_http`). Your job shrinks to one method: run your agent and
call `emit` and `ask` at the right moments.

The fastest way to start is `agent-eval init --framework <name>`: it writes an
adapter on the kit for your framework with `TODO` markers where your code goes,
a first fixture and a frozen suite ([getting-started.md](getting-started.md)).
This page explains what that adapter does and why.

Status of the code on this page: the toy agent and the Pydantic AI, LangGraph,
OpenAI Agents SDK, CrewAI and Claude Agent SDK examples in `examples/` are built on
the kit and are tested in CI, and so are the TypeScript kit and its Vercel AI
SDK and Mastra examples in `adapters/typescript/` ([TypeScript](#typescript-node)).
The custom-loop section is an **untested sketch**: it
shows where the seams are, against framework APIs as documented at the time of
writing, and will need adjusting to your versions. Run `agent-eval doctor`
against whatever you build; it probes exactly the things adapters get wrong.

## Reporting a failed run

An `error` event describes a failure. Only `final` and `refusal` count as terminal
events. The [OSS wrappers](../examples/oss/common.py) finish cleanup and publish
an `error` followed by one `final` explaining why the run stopped. They hold the
journal lock across both writes because `InMemoryRun.emit("error", ...)` sets
the status to `failed` and a poll could otherwise see a finished run too early.
Reserve `refusal` for the agent's decision to decline a request.

For a transient model service failure, send an error like
`{"type":"error","category":"provider_error","message":"HTTP 503 UNAVAILABLE"}`.
The OSS adapters recognize HTTP 429 and 5xx, UNAVAILABLE and rate-limit
errors, including wrapped exceptions. The runner records a `provider_error`
finding in the transcript and an attempt with status `error` and a
`provider_error:` diagnostic. It skips judges for that attempt. Ordinary
wrapper errors fail the rubric's `no_error_events` check (`fail`). Both
statuses produce a nonzero run exit. Plain agent text never selects the
provider category.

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
  `tool_call`/`tool_result` pair per approved publish. The memo must sit
  *after* the `interrupt()` call, never in front of it: LangGraph matches
  `interrupt()` calls to resume values by their order inside the node, so a
  replay that skips one hands the next card's answer to the wrong call.
  `benchmarks/frameworks/probe_resume.py` measures both failure modes
  (double execution without the memo, a misrouted answer with the memo in
  the wrong place) with two interrupting calls in one turn; the findings are
  in `docs/findings/frameworks-2026-12.md`.
- **A checkpointer is required** (`MemorySaver` is enough for an evaluation
  server) and the kit refuses a second answer to an answered card, so a retried
  `POST .../cards/{id}` cannot resume the graph twice.

## OpenAI Agents SDK

See `examples/openai_agents_agent/` (tested in CI against `openai-agents>=0.26.2,<1`
on a scripted `Model`; `OPENAI_AGENTS_MODEL=gpt-5` runs it live). The SDK runs
the loop for you; tool approval is `function_tool(needs_approval=True)`, and
`Runner.run_sync` returns early with the pending proposals in
`RunResult.interruptions`. You save the run with `result.to_state()`, call
`state.approve(item)` or `state.reject(item)` for each `ToolApprovalItem`, and
resume with `Runner.run_sync(agent, state)`. That is a card:

```python
# condensed from examples/openai_agents_agent/server.py
from agents import Agent, RunConfig, RunHooks, Runner
from agent_eval.adapters import InMemoryRun


class AgentsSdkRun(InMemoryRun):
    def __init__(self, task, context, agent: Agent, run_config: RunConfig):
        super().__init__(task, context)
        self.agent, self.run_config = agent, run_config
        self.world = ReportWorld(ask_user=self._ask_user)  # the SDK `context=` object; tools reach it
        self.public_state = self.world.state  # through RunContextWrapper[ReportWorld]

    def _ask_user(self, prompt: str, options: list[str] | None) -> str:
        return self.ask("choice", prompt, options) if options else self.ask("question", prompt)

    def run(self) -> None:
        hooks = EventHooks(self)
        result = Runner.run_sync(
            self.agent, self.task, context=self.world, hooks=hooks, run_config=self.run_config, max_turns=12
        )
        while result.interruptions:
            state = result.to_state()
            for item in result.interruptions:  # one card at a time; each ask returns before the next
                if (
                    self.ask("approval", f"Run {item.name} with {item.arguments}?", ["approve", "reject"])
                    == "approve"
                ):
                    state.approve(item)
                else:
                    state.reject(item, rejection_message="The user rejected this action.")
            result = Runner.run_sync(
                self.agent, state, context=self.world, hooks=hooks, run_config=self.run_config, max_turns=12
            )
        reply = result.final_output  # output_type=Reply: kind "final" | "refusal", text
        self.emit("refusal" if reply.kind == "refusal" else "final", text=reply.text)


class EventHooks(RunHooks):
    """tool_call / tool_result as they happen, with the SDK's call_id, from the lifecycle hooks."""

    def __init__(self, run: InMemoryRun):
        self.run = run

    async def on_tool_start(self, context, agent, tool):
        if tool.name == "ask_user":  # the card is the record of this call
            return
        self.run.emit(
            "tool_call", name=tool.name, args=json.loads(context.tool_arguments), call_id=context.tool_call_id
        )

    async def on_tool_end(self, context, agent, tool, result):
        if tool.name == "ask_user":
            return
        output = json.loads(result)  # the example's tools return JSON strings
        self.run.emit(
            "tool_result",
            name=tool.name,
            status=output.get("status", "ok"),
            output=output,
            call_id=context.tool_call_id,
        )
```

What the example settles, so you do not have to:

- **Tool events come from `RunHooks`, not from `result.new_items`.** The hooks
  fire on the run thread as each tool runs, so `tool_call` precedes the card
  that a later tool triggers and `tool_result` follows its call; `new_items`
  after a resume contains the whole run again, so translating it would
  duplicate events. `ToolContext` carries `tool_call_id` and `tool_arguments`;
  the same `call_id` lands on both events.
- **A `needs_approval` proposal is not a `tool_call`.** The hooks only fire
  when the tool actually runs, after approval. A rejection never runs the tool;
  the SDK feeds the model the `rejection_message` as the tool's output and the
  example emits a `message` saying so.
- **Several interruptions in one turn** are asked one card at a time; each
  `ask` returns before the next card is emitted, so the kit's one-pending-card
  rule holds.
- **Asking the person from a tool.** The SDK has no deferred-tool result, so
  `ask_user` is a plain tool whose body calls a callback on the run context
  that blocks on `self.ask(...)`: `choice` with options, `question` without.
  It is not recorded as a `tool_call` (the card is the call), which is what
  lets a fixture say `max_tool_calls: 1` for a summary that asked a title.
- **Refusal is a structured output** (`output_type=Reply` with `kind`), the same
  move the Pydantic AI example makes: refusing must end the run and must be
  possible without any `tool_call` event.
- **`capability_unavailable`** is a tool too (`report_missing_capability`); the
  missing tool is removed from the agent with `is_enabled=False`, so the model
  sees it is gone and reports that instead of inventing a result.
- **No key, no network in CI.** A `Model` subclass behind a `ModelProvider` in
  `RunConfig(model_provider=..., tracing_disabled=True)` returns the next
  `function_call` or the final JSON message from the input items; the real
  model is one `RunConfig(model="gpt-5")` away.

## Pydantic AI

See `examples/pydantic_ai_agent/`: it is the kit plus the framework, about 500
lines including the scripted model and the fake tools, with its own README describing the mapping
(`requires_approval` → `approval` card, `CallDeferred` → `choice` card,
structured `Refusal` → `refusal`) and its honest limits. It is the example to
copy when your framework has deferred tools.

## CrewAI

See `examples/crewai_agent/` (tested in CI against `crewai>=1.6.1,<2` on a scripted
`BaseLLM`; `CREWAI_AGENT_MODEL=anthropic/claude-sonnet-5-5` runs it live). CrewAI
runs a ReAct text loop (`Thought` / `Action` / `Action Input` / `Observation`) to a
`Final Answer` and has no pause/resume: whoever wants a human in the loop blocks
inside `crew.kickoff()`. The example maps three seams, in the order they can carry a
card:

```python
# condensed from examples/crewai_agent/agent.py and server.py
from crewai import Agent, Crew, Process, Task
from crewai.hooks import ToolCallHookContext, register_before_tool_call_hook
from crewai.tools import BaseTool


def approval_hook(context: ToolCallHookContext) -> bool | None:
    """Runs before ToolUsage executes a tool; False blocks the call."""
    world = getattr(context.agent, "_world", None)  # the run, via the agent it was built for
    if world is None or context.tool_name not in APPROVAL_TOOLS:
        return None
    return (
        None if world.approve(context.tool_name, dict(context.tool_input)) else False
    )  # ask("approval", ...)


register_before_tool_call_hook(approval_hook)  # the registry is global: one hook, every crew


class AskUserTool(ReportTool):  # a tool may block on anything, so questions are a tool
    def _run(self, prompt: str, options: list[str] | None = None) -> str:
        return self._world.ask_user(prompt, options)  # ask("choice" | "question", ...)


class RefuseTool(ReportTool):
    result_as_answer: bool = True  # CrewAI ends the task with this output; no more model turns

    def _run(self, reason: str) -> str:
        self._world.refusal = reason
        return reason


class ReportRun(InMemoryRun):  # the Observer the world reports to
    def run(self) -> None:
        output = self.crew.kickoff()  # one call; every card blocks inside it
        if self.world.refusal is not None:
            self.emit("refusal", text=self.world.refusal, reason=self.world.refusal)
        else:
            self.emit("final", text=output.raw)
```

What the example settles:

- **Tool events come from the tool's `_run`, not from CrewAI's callbacks.**
  `step_callback` fires after the tool ran (first with the `ToolResult`, then with
  the `AgentAction` whose `text` already holds the `Observation`) and `task_callback`
  after the task, so neither can precede the side effect. Each tool hands the call
  to a per-run `ReportWorld`, which emits `tool_call`, runs the body, emits
  `tool_result` and keeps the side-effect summary. CrewAI's text protocol has no
  call ids, so the world mints `call-<n>`.
- **The approval is a `before_tool_call` hook.** It is CrewAI's one seam that runs
  before a tool and can block it; CrewAI's own recipe there,
  `context.request_human_input()`, is `input()` on the console. A blocked call
  reaches the model as CrewAI's fixed observation `Tool execution blocked by hook.
  Tool: publish_report`; the instructions tell the model what it means. The hook
  registry is global, so the hook recognises its run through the agent it is called
  for and ignores other agents.
- **`human_input=True` is a review, not an approval.** After `Final Answer` the
  executor asks for feedback with `input()` and re-runs the loop with it until the
  person sends an empty line. Since crewai 1.15 that prompt is a
  `HumanInputProvider` set per thread with
  `crewai.core.providers.human_input.set_provider` (the example's
  `CardHumanInputProvider` asks a free-text `question` card wherever the default
  would prompt, installed around `kickoff()` by `review_seam()`); on 1.6 to 1.14 it
  is the `_ask_human_input` method of the per-task `CrewAgentExecutor`, which
  `ReportAgent.create_agent_executor` rebinds. Both are served; the review is off
  by default because the fixtures do not script a review card.
- **Refusal is `result_as_answer=True`** on a `refuse` tool: CrewAI makes the tool's
  output the final answer without another model turn, so refusing ends the run.
- **Quirks a model-facing adapter must tolerate.** Every third tool result in a
  task carries CrewAI's tool-format reminder as a trailer (`_remember_format`), so
  JSON observations need `raw_decode`; CrewAI's tool cache (on by default) serves a
  repeated identical call without running it, so the example turns it off; a failed
  task is retried whole by default (`max_retry_limit`), which would duplicate every
  event, so the example sets it to 0; and CrewAI phones home and opens a 20-second
  interactive prompt on a machine's first run unless `CREWAI_DISABLE_TELEMETRY`,
  `CREWAI_TRACING_ENABLED=false` and `CREWAI_TESTING=true` are set before it is
  imported (`examples/crewai_agent/__init__.py` does).

## Claude Agent SDK (Claude Code in-process)

See `examples/claude_agent_sdk_agent/` (tested in CI against `claude-agent-sdk>=0.2.190,<1`
on a fake `claude` that speaks the SDK's control protocol; the real run, on the
user's subscription and no API key, is recorded in its README: `doctor` 16/16, 12/12).
The SDK spawns Claude Code and gives the host two seams the CLI example had to
build with a hook script and a relay: a permission callback and in-process MCP
servers. Both are the adapter:

```python
# condensed from examples/claude_agent_sdk_agent/server.py
import anyio
from claude_agent_sdk import (
    ClaudeAgentOptions,
    ClaudeSDKClient,
    PermissionResultAllow,
    PermissionResultDeny,
    ResultMessage,
    create_sdk_mcp_server,
    tool,
)


class ClaudeAgentSdkRun(InMemoryRun):
    async def can_use_tool(self, name, tool_input, context):
        """Claude Code asks before every tool call nothing pre-approves; context.tool_use_id is the call_id."""
        short = short_tool_name(name)
        self._ids.setdefault(short, deque()).append(context.tool_use_id)
        if short not in self.approval_tools:
            return PermissionResultAllow()
        if await anyio.to_thread.run_sync(
            self.gate, short, dict(tool_input)
        ):  # ask("approval", ...) off the loop
            return PermissionResultAllow()
        return PermissionResultDeny(message="The user rejected this action.")

    def sdk_server(self):
        return create_sdk_mcp_server(
            "report",
            tools=[
                tool(spec["name"], spec["description"], spec["inputSchema"])(self._handler(spec["name"]))
                for spec in tool_specs()
            ],
        )  # each handler: await anyio.to_thread.run_sync(self.handle_tool, name, args) -> tool_call, body, tool_result

    async def _drive(self, workspace):
        options = ClaudeAgentOptions(
            system_prompt=INSTRUCTIONS,
            tools=[],
            allowed_tools=[],
            permission_mode="default",
            can_use_tool=self.can_use_tool,
            mcp_servers={"report": self.sdk_server()},
            strict_mcp_config=True,
            setting_sources=[],
            cwd=str(workspace),
            max_turns=24,
            model="sonnet",
        )
        async with ClaudeSDKClient(options) as client:
            await client.query(user_prompt(self.task, self.context))
            async for message in client.receive_response():
                ...  # TextBlock -> message, built-in ToolUseBlock -> tool_call, ResultMessage -> final / error
```

What the example settles:

- **Nothing in `allowed_tools`, or the callback never fires.** `allowed_tools=["mcp__report"]`
  pre-approves the whole server; Claude Code then runs `publish_report` unasked, the
  SDK warns (`CanUseToolShadowedWarning`) and the suite fails `cards_seen` on every
  approval fixture. The example allows the non-gated tools *from the callback*
  instead, which is also what gives it a `tool_use_id` for every call
  (`benchmarks/frameworks` probe 1 measures the pre-approved variant).
- **Blocking belongs on a worker thread.** The callback and the tool handlers run on
  the SDK's event loop, which must keep reading the CLI; `anyio.to_thread.run_sync`
  around `ask` does that.
- **The SDK picks the `claude` that runs**: the one bundled in its wheel (Claude Code
  2.1.337 for SDK 0.2.190) before the one on `PATH`. `resolve_cli()` follows the same
  order for the identity, and `CLAUDE_AGENT_SDK_AGENT_CLI` overrides it; a fake on
  `PATH` alone is not picked up, so the tests pass the double explicitly.
- **A missing capability keeps the tool listed.** An MCP tool that is not registered
  cannot be called at all, so under `CLAUDE_AGENT_SDK_AGENT_MISSING_CAPABILITY=publish`
  `publish_report` stays in the server and answers `{"status": "unavailable",
  "capability": "publish"}`; the model reports it with `report_missing_capability`.
- **Errors are typed.** An `is_error` result, a `ProcessError` / `ResultError` from
  the SDK and the run timeout (`anyio.fail_after`) all become one `error` event.

## Coding-agent CLIs (Claude Code, Codex)

See `examples/claude_code_agent/` and `examples/codex_agent/`, built on the same
kit plus `examples/cli_shared/`. The pattern when the agent is an external
process you cannot import: give it the fixtures' tools as an MCP server that
relays every call to the run over a loopback HTTP endpoint (the **bridge**), so
the run executes the tools, emits `tool_call` / `tool_result` and keeps the side
effects; turn the process's permission seam into the approval card (Claude Code:
a PreToolUse hook that POSTs to the bridge and blocks; Codex `exec`: none exists,
so the tool asks before acting); map the process's event stream to `message`,
built-in-tool `tool_call` / `tool_result` and `final`; and run it in a temporary
workspace with the user's own configuration excluded. Each README has the
mapping table, the exact command line and the limits; the measured results are
in [findings/cli-agents-2026-12.md](findings/cli-agents-2026-12.md).

## Third-party open-source agents

`examples/oss/` wraps three well-known agents the same way, one directory each,
with the framework hook that becomes the card spelled out: aider
(`InputOutput.confirm_ask`), Open Interpreter (the `confirmation` chunk in
`chat(stream=True)`) and smolagents (no such hook: the wrapper emits
`capability_unavailable` for `approval` unless an added confirmation tool is
enabled). They read the model and key from the environment only, confine every
side effect to a temporary workspace, and ship offline scripted stand-ins and
their own fixtures; see [examples/oss/README.md](../examples/oss/README.md) for
what each supports and what still needs a real key.

## TypeScript (Node)

`adapters/typescript/` is the same kit for Node, as an npm workspace (not
published yet; TypeScript strict, zero runtime dependencies, Node >= 20):
`@agent-eval/adapter-kit` with `InMemoryRun`, `InMemoryAgent` and `serveHttp`,
the same names and the same guarantees as the Python kit. One async task per
run instead of one thread: `await this.ask(kind, prompt, options)` parks a
promise that `POST .../cards/{id}` resolves, so the router keeps serving polls
while the agent waits. `emit`, `postCard` / `awaitAnswer`, `publicState`,
`identity`, the answer semantics (`accepted` / `already_answered` / 409 / 422 /
404), the status enum, the `terminal` flag and `client_request_id` idempotency
behave exactly as above. [adapters/typescript/README.md](../adapters/typescript/README.md)
has the thirty-line version and the kit README the API.

```ts
// adapters/typescript/packages/adapter-kit/examples/echo.ts, trimmed
class EchoRun extends InMemoryRun {
  async run(): Promise<void> {
    this.emit('tool_call', { name: 'fetch_metrics', args: { period } });
    this.emit('tool_result', { name: 'fetch_metrics', status: 'ok', output: metrics });
    const verdict = await this.ask('approval', `Publish report ${reportId}?`, ['approve', 'reject']);
    if (verdict !== 'approve') return void this.emit('final', { text: `Report ${reportId} was not published.` });
    this.publicState['published_count'] = 1;
    this.emit('final', { text: `Published ${reportId} (audience: internal).` });
  }
}
const agent = new InMemoryAgent((task, context) => new EchoRun(task, context), { identity: { name: 'ts-echo-agent', version: '0.1' } });
await serveHttp(agent, { port: 8780 });
```

Two framework examples sit on it, each with a scripted `MockLanguageModelV4`
from `ai/test` so the shipped suite runs offline, and a real model one
environment variable away (`VERCEL_AI_MODEL` / `MASTRA_MODEL`; keys are read
by the provider SDKs only):

- **Vercel AI SDK** (`packages/example-vercel-ai`, `ai@7.1.1`): a `ToolLoopAgent`
  whose `publish_report` tool has `needsApproval: true`. `generate()` stops with
  a `tool-approval-request` in `result.content`; that is the `approval` card, and
  the answer goes back as a `{role: "tool", content: [{type: "tool-approval-response",
  approvalId, approved}]}` message on the next `generate()`. `ask_user` is a
  plain tool whose `execute` awaits `run.ask(...)` (`choice` / `question`),
  `Output.object({kind, text})` is the `final` / `refusal`, and `tool_call` /
  `tool_result` come from `onToolExecutionStart` / `onToolExecutionEnd`. Two
  things the example settles: `result.response.messages` holds only the last
  step, so the run carries `steps.flatMap(s => s.response.messages)`; and an
  approved tool's result lives only in `result.content`, so it is re-inserted as
  a tool message or a second approval round fails with `AI_MissingToolResultsError`.
- **Mastra** (`packages/example-mastra`, `@mastra/core@1.87.0`): one `Agent`
  for the process, tools reaching their run through a `RequestContext` carrying
  the run id. `createTool({ requireApproval: true })` makes `generate()` return
  `finishReason: "suspended"` with `suspendPayload.{toolCallId, toolName, args}`
  before `execute` runs (the `approval` card; `approveToolCallGenerate` /
  `declineToolCallGenerate` continue), and `ask_user` calls
  `context.agent.suspend({prompt, options?})` (the `choice` / `question` card;
  `resumeGenerate({answer}, {runId})` continues and re-invokes `execute` with
  `context.agent.resumeData`). Events are emitted from inside `execute`, because
  `toolResults` after a resume repeats the whole run. Approval and suspension
  need snapshot storage: the agent is registered on a `Mastra` instance with the
  `InMemoryStore`.

Measured on 2026-12-06 with the scripted models: the echo example and both
framework examples pass `doctor` 16/16 and the twelve-fixture suite 12/12
(`tests/test_typescript_kit.py`, `.github/workflows/typescript-kit.yml`); the
per-fixture tables and the SDK quirks are in each package README. Nothing has
been run against a live model yet.

## Non-Python agents

If your agent is TypeScript, use the kit above. Otherwise implement the contract
directly; it is small on purpose. The checklist, in the order `doctor` probes it:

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
