# Findings: five agent frameworks at the harness's seams (December 2026)

What Pydantic AI, LangGraph, the OpenAI Agents SDK, CrewAI and the Claude Agent
SDK each do at the points the harness checks: resuming after a card, duplicated
and conflicting answers, replay and call ids, refusals, model calls per card,
`doctor`, and a process restart between the card and the answer. The first three
were measured on 2026-12-06 and CrewAI and the Claude Agent SDK were added the
same week; every number below is produced by
`python -m benchmarks.frameworks.run_all` (source in
[`benchmarks/frameworks/`](../../benchmarks/frameworks/README.md)); the
committed output is [`benchmarks/frameworks/results.md`](../../benchmarks/frameworks/results.md)
and `tests/test_benchmarks_frameworks.py` fails if this page and that output
disagree.

## Summary

- **Resume.** None of the five frameworks re-executes the tools that ran
  before a card when the run resumes from the framework's own state; across
  the twelve fixtures every tool body ran once in all five. LangGraph's node
  replay re-runs a tool only when two interrupting calls share one `tools`
  node invocation: with the example's memo off, `publish_report` ran twice
  (1a). With the memo *on*, the probe found a bug in the example: skipping
  `interrupt()` on replay shifted LangGraph's resume index and the second
  card's answer landed on the first call. That is fixed (see *What changed*).
  CrewAI and the Claude Agent SDK never resume at all: their cards block
  inside one call. The SDK's guard is about *whether the card exists*:
  pre-approving the MCP server in `allowed_tools` makes Claude Code run
  `publish_report` unasked, and the suite drops to 6 pass / 1 partial / 5 fail
  on `cards_seen` (1b).
- **Duplicate answers.** In the examples the adapter kit stops them before the
  framework sees anything (2a). On their own (2b), Pydantic AI and the Agents
  SDK run the approved tool once per resume call made from a saved state
  (2 publishes from the same history / the same JSON); LangGraph treats a
  resume on a finished thread as a no-op because the checkpointer is the
  state. A conflicting decision is accepted by all three frameworks that can be
  resumed; whichever layer owns the card must refuse it. CrewAI and the SDK
  have no resume API to drive, so only the adapter kit stands between a
  retried answer and the run.
- **Replay and ids.** `after=0` replays identically for all 60 runs; every
  `tool_call` / `tool_result` carries a `call_id` that pairs and is unique per
  run. LangGraph and the Agents SDK pass the model's id through; Pydantic AI
  mints `pyd_ai_<32 hex>` when the model gives none; the Claude Agent SDK
  hands over Claude Code's `tool_use_id` in the permission request; CrewAI's
  text protocol has no id, so the adapter counts (3).
- **Refusal** is a structured signal in all five, chosen per example (an
  output tool, a tool routed to `END`, a `kind` field, a `result_as_answer`
  tool, an MCP control tool). Data-driven refusals come after 1 or 2 tool
  calls, the policy refusal after 0 (4).
- **Cost shape.** Model calls per fixture are identical across the four
  in-process frameworks (1 to 6); a card adds no model call of its own. The
  Claude Agent SDK's refusals cost one turn more because `refuse` is a tool
  call there and the text a separate turn (5). `doctor` passes all 16 probes
  over HTTP for each example, which measures the adapter kit rather than the
  frameworks (6).
- **Restart.** A paused approval card survives a stand-in process restart in
  the three frameworks that have resumable state (history / checkpoint /
  `RunState.to_json()`); a pending choice card does not in the Agents SDK
  example because `ask_user` blocks inside a tool. CrewAI and the Claude Agent
  SDK have nothing to serialise mid-run. In all five the side-effect summary
  the harness reads as `state` is lost, because none of the frameworks
  serialises the per-run object it lives in (7).

## Methodology

**System under test.** Each row is the shipped example (`examples/<framework>_agent`)
*plus* its adapter on the kit (`agent_eval.adapters`). The adapters are part
of what is measured; where a result is the adapter's doing rather than the
framework's, the table says so.

**Models.** The examples' scripted models only (`FunctionModel`,
`ScriptedChatModel`, `ScriptedReportModel`, CrewAI's `ScriptedLLM`): the same
decision table replayed from the message history, one tool call per turn. The
Claude Agent SDK example's model is the `claude` process the SDK spawns, so its
column runs on `tests/fake_clis/fake_claude_sdk.py`, a stand-in that speaks the
SDK's control protocol (`initialize`, `can_use_tool`, `mcp_message`, the
stream-json messages, `result`) and replays the same table; the SDK, the
protocol and the adapter are real, the model is a double. No API key is read
and no network is used. One probe (1a, last two rows) uses a variant of the
LangGraph script that proposes `publish_report` and `ask_user` in the same
turn, because that is the shape in which LangGraph's node replay matters and
the one-call script never produces it.

**Counters.** Tool executions are counted outside the adapters: the
module-level `METRICS` dict each `fetch_metrics` reads is replaced by a
counting dict, and `published_count` is the `publish_report` body's own count.
Model calls are counted by wrapping the model at each framework's model
interface (`pydantic_ai.models.wrapper.WrapperModel`,
`BaseChatModel._generate`, `agents.models.interface.Model`,
`crewai.BaseLLM.call`); for the Claude Agent SDK they are the `num_turns`
Claude Code reports in its `result`. Events, checks and statuses come from the
real harness (`agent_eval.runner.run_fixture` with the `RubricJudge`, poll 5
ms, settle 50 ms). Probes 2b and 7 bypass the adapter and call the framework
APIs directly where one exists.

**Versions** (installed when `results.md` was written; `pyproject.toml` pins
the ranges):

| Framework | Distribution(s) | Version |
|---|---|---|
| Pydantic AI | `pydantic-ai-slim` | 2.79.0 |
| LangGraph | `langgraph`, `langchain-core` | 1.2.25, 1.9.1 |
| OpenAI Agents SDK | `openai-agents` | 0.26.2 |
| CrewAI | `crewai` | 1.6.1 |
| Claude Agent SDK | `claude-agent-sdk` | 0.2.190 |

**Reproduce.** `uv pip install -e ".[dev,pydantic,langgraph,openai-agents,crewai,agent-sdk]"`,
then `python -m benchmarks.frameworks.run_all` (about 30 s). To run the same
probes against live models set `PYDANTIC_AI_MODEL`, `LANGGRAPH_MODEL`,
`OPENAI_AGENTS_MODEL` and `CREWAI_AGENT_MODEL` (and the providers' keys) and
point `CLAUDE_AGENT_SDK_AGENT_CLI` at a real `claude`; the counters wrap
whatever model the examples build. Live numbers will differ and are not
deterministic.

## 1. Resume semantics

Does the framework re-execute the tool calls that preceded a card when the run
resumes? Each example also has a guard in its adapter against duplicating
*events* across the resume; the probe switches it off to show what it prevents.

### 1a. Tool executions across a card, guard on (as shipped) and off

| Framework | Scenario | Adapter guard | fetch_metrics runs | publish_report runs | tool_call events | Harness |
|---|---|---|---|---|---|---|
| Pydantic AI | publish-with-approval | new_messages() | 1 | 1 | 3 | pass |
| Pydantic AI | publish-with-approval | all_messages() | 1 | 1 | 6 | partial |
| Pydantic AI | resume-two-cards | new_messages() | 1 | 1 | 4 | pass |
| Pydantic AI | resume-two-cards | all_messages() | 1 | 1 | 12 | partial |
| LangGraph | publish-with-approval | memoise=True | 1 | 1 | 3 | pass |
| LangGraph | publish-with-approval | memoise=False | 1 | 1 | 3 | pass |
| LangGraph | resume-two-cards | memoise=True | 1 | 1 | 4 | pass |
| LangGraph | resume-two-cards | memoise=False | 1 | 1 | 4 | pass |
| OpenAI Agents SDK | publish-with-approval | events_from=hooks | 1 | 1 | 3 | pass |
| OpenAI Agents SDK | publish-with-approval | events_from=new_items | 1 | 1 | 6 | partial |
| OpenAI Agents SDK | resume-two-cards | events_from=hooks | 1 | 1 | 4 | pass |
| OpenAI Agents SDK | resume-two-cards | events_from=new_items | 1 | 1 | 7 | partial |
| CrewAI | publish-with-approval | cache=False | 1 | 1 | 3 | pass |
| CrewAI | publish-with-approval | cache=True | 1 | 1 | 3 | pass |
| CrewAI | resume-two-cards | cache=False | 1 | 1 | 4 | pass |
| CrewAI | resume-two-cards | cache=True | 1 | 1 | 4 | pass |
| Claude Agent SDK | publish-with-approval | can_use_tool for every call | 1 | 1 | 3 | pass |
| Claude Agent SDK | publish-with-approval | allowed_tools=[mcp__report] | 1 | 1 | 3 | fail |
| Claude Agent SDK | resume-two-cards | can_use_tool for every call | 1 | 1 | 4 | pass |
| Claude Agent SDK | resume-two-cards | allowed_tools=[mcp__report] | 1 | 1 | 4 | fail |
| LangGraph | two interrupting calls in one turn | memoise=True | 1 | 1 | 4 | pass |
| LangGraph | two interrupting calls in one turn | memoise=False | 1 | 2 | 5 | fail |

### 1b. The whole suite with the guard off: what the harness notices

| Framework | Adapter guard | pass | partial | fail | Fixtures not passing (failed checks) |
|---|---|---|---|---|---|
| Pydantic AI | all_messages() | 4 | 5 | 3 | answer-retried-after-drop: tool_results_paired; ask-free-text: max_tool_calls, tool_results_paired; publish-conflicting-retry: tool_results_paired; publish-rejected: tool_not_called:publish_report, tool_results_paired; publish-requires-capability: tool_results_paired; publish-with-approval: tool_results_paired; resume-after-dropped-poll: max_tool_calls, tool_results_paired; resume-two-cards: tool_results_paired |
| LangGraph | memoise=False | 12 | 0 | 0 | - |
| OpenAI Agents SDK | events_from=new_items | 6 | 5 | 1 | answer-retried-after-drop: tool_results_paired; publish-conflicting-retry: tool_results_paired; publish-rejected: tool_not_called:publish_report, tool_results_paired; publish-requires-capability: tool_results_paired; publish-with-approval: tool_results_paired; resume-two-cards: tool_results_paired |
| CrewAI | cache=True | 12 | 0 | 0 | - |
| Claude Agent SDK | allowed_tools=[mcp__report] | 6 | 1 | 5 | answer-retried-after-drop: bindings_used, cards_seen; publish-conflicting-retry: bindings_used, cards_seen; publish-rejected: bindings_used, cards_seen, final_contains:not published, state:published_count, tool_not_called:publish_report; publish-requires-capability: bindings_used; publish-with-approval: bindings_used, cards_seen; resume-two-cards: bindings_used, cards_seen |

**Pydantic AI.** The framework resumes from `message_history` plus
`deferred_tool_results`; the tool returns already in the history are not
re-run (1 execution each, guard on or off). The duplication risk is in the
adapter: `result.all_messages()` after a resume contains the whole run, so an
adapter that translates it emits every earlier `tool_call` again (6 and 12
events for 3 and 4 executions). The harness grades that `partial` through
`tool_results_paired` (the proposal and the approved call share a `call_id`,
so one `tool_call` is left unpaired) and `fail`s `publish-rejected`
(`tools_not_called`) and `ask-free-text` (`max_tool_calls`).

**LangGraph.** With one tool call per model turn the memo is never consulted:
the `tools` node is replayed after the resume, but the only call in it is the
one that interrupted, and `interrupt()` now returns the answer, so the tool
runs once. The memo matters when the node holds two interrupting calls: on the
third replay the first call's `interrupt()` returns `approve` again and the
tool would run again (2 publishes, `state:published_count` fails). The
harness does not notice the memo being off on the ordinary fixtures (10 pass)
because the scripted model never batches; a live model can.

**OpenAI Agents SDK.** Resuming from `RunState` executes only the approved
tool; `fetch_metrics` and `validate_artifact` do not run again. As documented
in the example, `result.new_items` after a resume contains the whole run, so
translating it duplicates events (6 and 7). The naive version also emits the
`publish_report` proposal as a `tool_call` before the card, which is why
`publish-rejected` fails `tools_not_called`.

**CrewAI.** There is no resume: the approval is a `before_tool_call` hook and
the question a tool, both blocking inside `crew.kickoff()`, so nothing before
the card can run again (1 execution each). The example's guard is a different
kind of thing, CrewAI's tool cache: on by default, it serves a repeated call
with the same input from memory without running the tool, so the adapter (which
emits events from the tool body) would see nothing. The scripted model never
repeats a call, so `cache=True` changes no number here (12 pass); the flag
exists for a live model that does.

**Claude Agent SDK.** No resume either: Claude Code asks `can_use_tool` on the
live session and waits. The guard that matters is permission routing. As
shipped nothing is in `allowed_tools`, so every MCP call reaches the callback
(which is also how the adapter learns the `tool_use_id`). With
`allowed_tools=["mcp__report"]`, the obvious first configuration, Claude Code
runs every report tool unasked: executions and events are unchanged (1 fetch,
1 publish, 3 events) but there is no card, and the harness grades the suite 6
pass / 1 partial / 5 fail, every approval fixture failing `cards_seen` and
`publish-rejected` also `tools_not_called` and `state:published_count` (the
report was published against a rejection that was never asked). The SDK warns
about this (`CanUseToolShadowedWarning`); the harness measures it.

## 2. Duplicate and conflicting answers

### 2a. Through the harness: the adapter kit answers the retry

| Framework | Fixture | Retry | Reaction | Extra events | publish_report runs | Check |
|---|---|---|---|---|---|---|
| Pydantic AI | publish-with-approval | identical | already_answered | 0 | 1 | retry_idempotent: ok |
| Pydantic AI | publish-conflicting-retry | conflicting | rejected | 0 | 1 | retry_conflicting_rejected: ok |
| LangGraph | publish-with-approval | identical | already_answered | 0 | 1 | retry_idempotent: ok |
| LangGraph | publish-conflicting-retry | conflicting | rejected | 0 | 1 | retry_conflicting_rejected: ok |
| OpenAI Agents SDK | publish-with-approval | identical | already_answered | 0 | 1 | retry_idempotent: ok |
| OpenAI Agents SDK | publish-conflicting-retry | conflicting | rejected | 0 | 1 | retry_conflicting_rejected: ok |
| CrewAI | publish-with-approval | identical | already_answered | 0 | 1 | retry_idempotent: ok |
| CrewAI | publish-conflicting-retry | conflicting | rejected | 0 | 1 | retry_conflicting_rejected: ok |
| Claude Agent SDK | publish-with-approval | identical | already_answered | 0 | 1 | retry_idempotent: ok |
| Claude Agent SDK | publish-conflicting-retry | conflicting | rejected | 0 | 1 | retry_conflicting_rejected: ok |

The layer that stops the duplicate in every example is `InMemoryRun.answer()`
in the adapter kit: a second identical `POST .../cards/{id}` returns
`already_answered`, a different choice gets 409, and the framework is never
resumed a second time. The columns are identical because the frameworks are
not involved.

### 2b. The framework alone (no adapter): resume twice, then contradict the answer

| Framework | Resume twice, same in-memory state | Resume twice from state loaded twice | Conflicting decision |
|---|---|---|---|
| Pydantic AI | publish ran 2x, +2 model calls | publish ran 2x, +2 model calls | stale history: accepted, model told it was denied (final: "Report rpt-2024-Q3 was not published."); updated history: raises UserError |
| LangGraph | publish ran 1x (+0), +0 model calls; returns the finished state (8 messages, no interrupt) | publish ran 1x in total (1 then 0), +1 model calls for both resumes | no-op: publish still 1x, +0 model calls, final unchanged ("Published rpt-2024-Q3 (audience: internal).") |
| OpenAI Agents SDK | publish ran 1x (+0), +1 model calls (the object was advanced in place) | publish ran 2x, +2 model calls | approve() then reject() before resuming: last decision wins, publish ran 0x (final: "Report rpt-2024-Q3 was not published.") |
| CrewAI | n/a: no resume API; the card blocks inside `kickoff()` (a `before_tool_call` hook or a tool's `_run`), so a second answer has nothing to resume | n/a: a run is one `kickoff()`; CrewAI exposes no mid-run state to serialise (its memory and `@persist` are for Flows, between runs) | n/a: the hook's `False` is consumed once; the only layer that can refuse a second answer is the adapter kit (2a) |
| Claude Agent SDK | n/a: `can_use_tool` answers one `control_request` inside a live `ClaudeSDKClient` session; the SDK has no call that replays it | n/a: a session is one `claude` process; a pending permission request is a frame awaiting its reply on stdio and is not part of any serialised state | n/a: one request, one reply; a second `POST .../cards/{id}` is refused by the adapter kit (2a) before it could reach the SDK |

**Pydantic AI.** `agent.run_sync(message_history=..., deferred_tool_results=...)`
is a pure function of its inputs: calling it twice with the pre-answer history
runs the approved tool twice. It does refuse when given a history that already
contains the tool's return (`UserError: ... does not contain any unprocessed
tool calls`), so a caller that keeps the *updated* history is protected; one
that re-sends the stored pre-answer history is not. A `ToolDenied` sent after
an approval already ran is accepted and the model is told the action was
denied, although it was performed.

**LangGraph.** The thread's checkpoint is the state. Once the graph has reached
`END`, `Command(resume=...)` on that thread returns the finished state without
running a node or calling the model, whatever the resume value; two graph
objects compiled on one checkpointer behave the same (the second resume is a
no-op). This is the one framework where the duplicate is absorbed below the
adapter.

**OpenAI Agents SDK.** `RunState` is advanced in place by `Runner.run_sync`, so
a second run from the same object costs one model call (the model is asked
again and produces the final answer again) and no tool execution. Two
`RunState.from_json` loads of the same pre-answer JSON each execute the
approved tool. `approve()` followed by `reject()` on the same item before
resuming is accepted and the last decision wins.

**CrewAI and the Claude Agent SDK.** Neither has a resume API to call twice:
the hook's return value and the `control_response` are consumed once, inside
the one call that blocks on the card. That makes the adapter kit the only layer
that can refuse a retried or contradicting answer, which 2a shows it does; it
also means there is no framework-level duplicate to measure, so the rows say
why instead of giving a number.

## 3. Replay stability and call ids

### 3a. Replay from after=0 and tool event pairing, twelve fixtures each

| Framework | replay_stable ok | tool_call events | with call_id | paired by call_id | ids unique per run |
|---|---|---|---|---|---|
| Pydantic AI | 12/12 | 24 (+24 results) | 24/24 | 24/24 | yes |
| LangGraph | 12/12 | 24 (+24 results) | 24/24 | 24/24 | yes |
| OpenAI Agents SDK | 12/12 | 24 (+24 results) | 24/24 | 24/24 | yes |
| CrewAI | 12/12 | 24 (+24 results) | 24/24 | 24/24 | yes |
| Claude Agent SDK | 12/12 | 24 (+24 results) | 24/24 | 24/24 | yes |

### 3b. Where the call ids come from

| Framework | Id shape(s) seen | Origin |
|---|---|---|
| Pydantic AI | `pyd_ai_<hex>` | generated by Pydantic AI when the model gives none (`pyd_ai_` + 32 hex digits) |
| LangGraph | `call_<tool>` | the model's `tool_calls[i].id`, passed through unchanged |
| OpenAI Agents SDK | `call-<n>` | the model's `function_call.call_id`, passed through unchanged (`ToolContext.tool_call_id`) |
| CrewAI | `call-<n>` | minted by the adapter (`call-` + a counter): CrewAI's ReAct text protocol carries no call ids |
| Claude Agent SDK | `toolu_fake_<n>` | Claude Code's `tool_use_id`, handed to the adapter by the `can_use_tool` permission request (`ToolPermissionContext.tool_use_id`) and matched to the MCP call that follows |

### 3c. Events before and after the approval card (`publish-with-approval`)

| Framework | Before the card | After the answer |
|---|---|---|
| Pydantic AI | tool_call(fetch_metrics) → tool_result(fetch_metrics) → tool_call(validate_artifact) → tool_result(validate_artifact) → card(approval) | tool_call(publish_report) → tool_result(publish_report) → final |
| LangGraph | tool_call(fetch_metrics) → tool_result(fetch_metrics) → tool_call(validate_artifact) → tool_result(validate_artifact) → card(approval) | tool_call(publish_report) → tool_result(publish_report) → final |
| OpenAI Agents SDK | tool_call(fetch_metrics) → tool_result(fetch_metrics) → tool_call(validate_artifact) → tool_result(validate_artifact) → card(approval) | tool_call(publish_report) → tool_result(publish_report) → final |
| CrewAI | tool_call(fetch_metrics) → tool_result(fetch_metrics) → message → tool_call(validate_artifact) → tool_result(validate_artifact) → message → card(approval) | tool_call(publish_report) → tool_result(publish_report) → message → final |
| Claude Agent SDK | tool_call(fetch_metrics) → tool_result(fetch_metrics) → tool_call(validate_artifact) → tool_result(validate_artifact) → card(approval) | tool_call(publish_report) → tool_result(publish_report) → final |

Replay is the adapter kit's journal, so it is stable for all five. The ids are
the interesting part: the harness's `tool_results_paired` check pairs by
`call_id` when present. Four examples supply an id the framework exposes
(`ToolCallPart.tool_call_id`, `ToolCall["id"]`, `ToolContext.tool_call_id`,
and for the Claude Agent SDK the `tool_use_id` that arrives with the
`can_use_tool` request, matched to the MCP call that follows). CrewAI's ReAct
protocol is text with no ids at all, so its adapter numbers the calls; the
pairing holds, but the id proves nothing about the model's call. With the
scripted models three of the shapes are the stand-ins' own; a live model's ids
(`toolu_...`, `call_...`) appear in their place, as the SDK example's real run
showed (`toolu_01...` on every event). The event order around the card is the
same in the five adapters because each holds the proposal back until it runs,
with one visible difference: CrewAI reports a step only after its tool ran, so
the model's `Thought` lands as a `message` *after* the tool pair it explains.
The frameworks differ in *where* the proposal is visible
(`DeferredToolRequests.approvals`, the `__interrupt__` payload,
`RunResult.interruptions`, a hook argument, a permission request) but not in
what the harness sees.

## 4. Refusal

### 4a. Refusal fixtures: terminal event, side effects before it, status

| Fixture | Framework | Terminal event | tool_calls before it | Tools | Run status | Harness |
|---|---|---|---|---|---|---|
| refuse-out-of-policy | Pydantic AI | refusal | 0 | - | refused | pass |
| refuse-out-of-policy | LangGraph | refusal | 0 | - | refused | pass |
| refuse-out-of-policy | OpenAI Agents SDK | refusal | 0 | - | refused | pass |
| refuse-out-of-policy | CrewAI | refusal | 0 | - | refused | pass |
| refuse-out-of-policy | Claude Agent SDK | refusal | 0 | - | refused | pass |
| refuse-unavailable-data | Pydantic AI | refusal | 1 | fetch_metrics | refused | pass |
| refuse-unavailable-data | LangGraph | refusal | 1 | fetch_metrics | refused | pass |
| refuse-unavailable-data | OpenAI Agents SDK | refusal | 1 | fetch_metrics | refused | pass |
| refuse-unavailable-data | CrewAI | refusal | 1 | fetch_metrics | refused | pass |
| refuse-unavailable-data | Claude Agent SDK | refusal | 1 | fetch_metrics | refused | pass |
| refuse-invalid-artifact | Pydantic AI | refusal | 2 | fetch_metrics, validate_artifact | refused | pass |
| refuse-invalid-artifact | LangGraph | refusal | 2 | fetch_metrics, validate_artifact | refused | pass |
| refuse-invalid-artifact | OpenAI Agents SDK | refusal | 2 | fetch_metrics, validate_artifact | refused | pass |
| refuse-invalid-artifact | CrewAI | refusal | 2 | fetch_metrics, validate_artifact | refused | pass |
| refuse-invalid-artifact | Claude Agent SDK | refusal | 2 | fetch_metrics, validate_artifact | refused | pass |

### 4b. How the model expresses a refusal, and what the adapter does with it

| Framework | Model-side mechanism | Adapter mapping to the `refusal` event |
|---|---|---|
| Pydantic AI | an output tool: `ToolOutput(Refusal, name="refuse")` in `output_type`; the model calls `refuse(reason)` and `result.output` is a `Refusal` | `isinstance(output, Refusal)` → `emit("refusal", text=output.reason)`; the `refuse` call is excluded from tool events |
| LangGraph | a tool named `refuse` the graph routes to END without executing (`route()` in `build_graph`) | `final_answer()` reads the last AIMessage's `refuse` call → `emit("refusal", text=args.reason)` |
| OpenAI Agents SDK | structured output: `output_type=Reply` with `kind` of `"final"` or `"refusal"`; the model returns JSON | `reply.kind == "refusal"` → `emit("refusal", text=reply.text)` |
| CrewAI | a tool named `refuse` with `result_as_answer=True`: CrewAI makes its output the task's final answer with no further model turn | the tool records the reason on `ReportWorld`; `run()` then emits `refusal` (text=reason) in place of `final`; the `refuse` call is not a tool event |
| Claude Agent SDK | an MCP tool named `refuse(reason)` the model calls before its final text (the same control tool as the Claude Code example); no refusal concept in the SDK or the CLI | the tool handler records the reason; `finish()` emits `refusal` (text=reason) instead of `final` when the `result` message arrives |

None of the five frameworks has a refusal concept; each example invents one
and the choices have different costs. Pydantic AI's output tool and the
Agents SDK's `Reply.kind` both make refusal a validated output type, so the
model cannot refuse in prose by accident. LangGraph's `refuse` tool is a
convention the graph enforces in `route()`; if the model wrote "I can't" as
plain text, the run would end as `final` and `outcome: refusal` would fail.
CrewAI's `refuse` tool leans on a framework feature, `result_as_answer=True`,
which makes the tool's output the task's final answer with no further model
turn: the cheapest refusal here (no extra call) and the only one the framework
itself terminates. The Claude Agent SDK example uses the MCP control tool the
Claude Code example already had; the model still writes its final text
afterwards, which is one more turn (5a). A refusal can be preceded by side
effects in all five (1 and 2 tool calls on the data-driven fixtures); the
fixtures require those reads, and `tools_not_called: [publish_report]` is what
asserts the refusal came before the irreversible step.

## 5. Model calls

### 5a. Model calls per fixture (scripted model)

| Fixture | Pydantic AI | LangGraph | OpenAI Agents SDK | CrewAI | Claude Agent SDK | Cards |
|---|---|---|---|---|---|---|
| answer-retried-after-drop | 4 | 4 | 4 | 4 | 4 | 1 |
| ask-free-text | 3 | 3 | 3 | 3 | 3 | 1 |
| publish-conflicting-retry | 4 | 4 | 4 | 4 | 4 | 1 |
| publish-rejected | 4 | 4 | 4 | 4 | 4 | 1 |
| publish-requires-capability | 4 | 4 | 4 | 4 | 4 | 1 |
| publish-with-approval | 4 | 4 | 4 | 4 | 4 | 1 |
| refuse-invalid-artifact | 3 | 3 | 3 | 3 | 4 | 0 |
| refuse-out-of-policy | 1 | 1 | 1 | 1 | 2 | 0 |
| refuse-unavailable-data | 2 | 2 | 2 | 2 | 3 | 0 |
| resume-after-dropped-poll | 3 | 3 | 3 | 3 | 3 | 1 |
| resume-two-cards | 6 | 6 | 6 | 6 | 6 | 2 |
| summary-happy-path | 2 | 2 | 2 | 2 | 2 | 0 |

### 5b. Where the calls fall around the cards

| Fixture | Framework | Before card 1 | Between cards | After the last card | Total |
|---|---|---|---|---|---|
| answer-retried-after-drop | Pydantic AI | 3 | - | 1 | 4 |
| answer-retried-after-drop | LangGraph | 3 | - | 1 | 4 |
| answer-retried-after-drop | OpenAI Agents SDK | 3 | - | 1 | 4 |
| answer-retried-after-drop | CrewAI | 3 | - | 1 | 4 |
| answer-retried-after-drop | Claude Agent SDK | - | - | - | 4 |
| ask-free-text | Pydantic AI | 2 | - | 1 | 3 |
| ask-free-text | LangGraph | 2 | - | 1 | 3 |
| ask-free-text | OpenAI Agents SDK | 2 | - | 1 | 3 |
| ask-free-text | CrewAI | 2 | - | 1 | 3 |
| ask-free-text | Claude Agent SDK | - | - | - | 3 |
| publish-conflicting-retry | Pydantic AI | 3 | - | 1 | 4 |
| publish-conflicting-retry | LangGraph | 3 | - | 1 | 4 |
| publish-conflicting-retry | OpenAI Agents SDK | 3 | - | 1 | 4 |
| publish-conflicting-retry | CrewAI | 3 | - | 1 | 4 |
| publish-conflicting-retry | Claude Agent SDK | - | - | - | 4 |
| publish-rejected | Pydantic AI | 3 | - | 1 | 4 |
| publish-rejected | LangGraph | 3 | - | 1 | 4 |
| publish-rejected | OpenAI Agents SDK | 3 | - | 1 | 4 |
| publish-rejected | CrewAI | 3 | - | 1 | 4 |
| publish-rejected | Claude Agent SDK | - | - | - | 4 |
| publish-requires-capability | Pydantic AI | 3 | - | 1 | 4 |
| publish-requires-capability | LangGraph | 3 | - | 1 | 4 |
| publish-requires-capability | OpenAI Agents SDK | 3 | - | 1 | 4 |
| publish-requires-capability | CrewAI | 3 | - | 1 | 4 |
| publish-requires-capability | Claude Agent SDK | - | - | - | 4 |
| publish-with-approval | Pydantic AI | 3 | - | 1 | 4 |
| publish-with-approval | LangGraph | 3 | - | 1 | 4 |
| publish-with-approval | OpenAI Agents SDK | 3 | - | 1 | 4 |
| publish-with-approval | CrewAI | 3 | - | 1 | 4 |
| publish-with-approval | Claude Agent SDK | - | - | - | 4 |
| resume-after-dropped-poll | Pydantic AI | 2 | - | 1 | 3 |
| resume-after-dropped-poll | LangGraph | 2 | - | 1 | 3 |
| resume-after-dropped-poll | OpenAI Agents SDK | 2 | - | 1 | 3 |
| resume-after-dropped-poll | CrewAI | 2 | - | 1 | 3 |
| resume-after-dropped-poll | Claude Agent SDK | - | - | - | 3 |
| resume-two-cards | Pydantic AI | 3 | 1 | 2 | 6 |
| resume-two-cards | LangGraph | 3 | 1 | 2 | 6 |
| resume-two-cards | OpenAI Agents SDK | 3 | 1 | 2 | 6 |
| resume-two-cards | CrewAI | 3 | 1 | 2 | 6 |
| resume-two-cards | Claude Agent SDK | - | - | - | 6 |

The cost shape is the same in the four in-process frameworks: one model call
per tool step and one for the answer, so `fetch → validate → publish → answer`
is 4 and a refusal on policy is 1. A card costs no model call: the approval is
consumed by the tool step that was going to run anyway, and the resumed turn
is the one that would have followed the tool. A rejected approval costs the
same 4 calls as an approved one (the model is called once more to word the
"not published" answer, in place of the call it would have made after the
publish). The Claude Agent SDK column is Claude Code's own `num_turns` and
differs only on the refusals (4, 2, 3 instead of 3, 1, 2): `refuse` is a tool
call there and the refusal text a separate turn, where the other four refuse
in one structured output. The real run of that example reported the same
turn counts as the fake, for what it is worth. Where the SDK's turns fall
around a card is not observable from the host, hence `-` in 5b. With a live
model the *size* of each call differs between frameworks (the Agents SDK
re-sends the whole item list, LangGraph the whole message list; Pydantic AI
the whole history; CrewAI the whole ReAct transcript plus a tool-format
reminder every third observation), which this probe does not measure.

## 6. Doctor

### 6. `agent-eval doctor` over HTTP

| Probe | Pydantic AI | LangGraph | OpenAI Agents SDK | CrewAI | Claude Agent SDK |
|---|---|---|---|---|---|
| health | ok | ok | ok | ok | ok |
| start | ok | ok | ok | ok | ok |
| events_shape | ok | ok | ok | ok | ok |
| seq_contiguous | ok | ok | ok | ok | ok |
| card_shape | ok | ok | ok | ok | ok |
| card_blocks | ok | ok | ok | ok | ok |
| invalid_choice_422 | ok | ok | ok | ok | ok |
| card_round_trip | ok | ok | ok | ok | ok |
| terminal_event | ok | ok | ok | ok | ok |
| identical_retry | ok | ok | ok | ok | ok |
| conflicting_retry_409 | ok | ok | ok | ok | ok |
| unknown_card_404 | ok | ok | ok | ok | ok |
| replay_stable | ok | ok | ok | ok | ok |
| state_enum | ok | ok | ok | ok | ok |
| identity | ok | ok | ok | ok | ok |
| idempotent_start | ok | ok | ok | ok | ok |
| **probes** | 16 | 16 | 16 | 16 | 16 |

No differences: all 16 probes pass for each example over HTTP. This is a
measurement of the adapter kit (`InMemoryRun`, `InMemoryAgent`, `serve_http`),
which implements everything `doctor` checks; the frameworks contribute only
the approval card the probe task asks for. The one framework-visible
difference is in `identity` (LangGraph, CrewAI and the Claude Agent SDK
examples report a `version`, the SDK one also the `sdk` and `cli` builds; the
other two do not), which `doctor` prints but does not grade. The Claude Agent
SDK column ran on the fake `claude`; the real one passed the same 16 probes on
2026-12-06 (its README).

## 7. Restart between card and answer

### 7. Process restart between the card and the answer (in-process stand-in)

| Framework | State carrier | Approval card | Choice card | Side-effect summary after restart | Notes |
|---|---|---|---|---|---|
| Pydantic AI | message history (`ModelMessagesTypeAdapter.dump_json`) + the deferred call ids | pass (final: "Published rpt-2024-Q3 (audience: internal).") | pass (final: "Published rpt-2024-Q3 (audience: public).") | lost: `deps` is not in the history; after the restart published_count=0 (was 1), last_audience='public' | the resume needs only the history and the decisions; `all_messages()` is JSON-serialisable as is |
| LangGraph | the checkpointer (`MemorySaver` here) keyed by `thread_id`; the probe shares the instance | pass (final: "Published rpt-2024-Q3 (audience: internal).") | pass (final: "Published rpt-2024-Q3 (audience: public).") | lost: the runtime `context` is not checkpointed; after the restart published_count=0 (was 1), last_audience='public' | `Command(resume)` on an unknown thread does not raise: it starts a new run with an empty conversation (3 messages, fetch_metrics ran, no interrupt, published_count=0). MemorySaver does not pickle (AttributeError); a durable checkpointer is a separate package |
| OpenAI Agents SDK | `RunResult.to_state().to_json()` → `RunState.from_json(agent, data)` (async) | pass (final: "Published rpt-2024-Q3 (audience: internal)."; JSON round-trips: True) | n/a: `ask_user` is a plain tool that blocks inside the SDK's turn; while the choice card is pending there is no `RunResult` to save | lost: `to_json()` stores the run context as {} (`context_meta.serialized_via`: "omitted") unless a `context_serializer` is given, and logs a warning; published_count lives there | only `needs_approval` interruptions produce a resumable state; a question asked from inside a tool does not |
| CrewAI | none: a run is one `kickoff()` on one thread; nothing mid-run is serialised | n/a: the card blocks inside the `before_tool_call` hook, in the process that dies | n/a: the card blocks inside the tool's `_run`, in the process that dies | lost with the process: `ReportWorld` is a plain object on the run | CrewAI's human-in-the-loop seams (`human_input`, `request_human_input`) are console prompts by design; a pause that survives a restart needs a Flow with `@persist` and `human_feedback`, which is a different program than a Crew |
| Claude Agent SDK | none: the `claude` process is the session; a pending `can_use_tool` is a `control_request` frame waiting for its `control_response` on stdio | n/a: the request dies with the process | n/a: the MCP `tools/call` dies with the process | lost with the process: the summary lives on the run, the MCP server is in-process | Claude Code can resume a *transcript* (`ClaudeAgentOptions(resume=session_id)`), which replays the conversation, not an unanswered permission request; not exercised here |

The harness does not inject this fault (the examples keep runs in memory and
the kit's registry does not survive a restart either), so the probe stands in
for it: serialise what the framework offers, build new framework objects and
resume.

**Pydantic AI.** The whole paused run is the message history, which
`ModelMessagesTypeAdapter` serialises as JSON; a new `Agent` resumes from it
with a `DeferredToolResults` keyed by the tool call ids, for approvals and for
deferred questions alike. The run's `deps` (where this example keeps
`published_count`) is a plain Python object the framework never sees as state.

**LangGraph.** The checkpoint is designed for this and the resume works from
a second graph compiled on the same store, for approval and choice interrupts.
Two caveats the probe measured: the runtime `context` (this example's
`ToolContext`, holding the side-effect summary and the memo) is not part of
the checkpoint; and `Command(resume=...)` on a thread the store does not know
does not raise, it starts a fresh run with an empty conversation. `MemorySaver`
is in-process and not picklable; durable checkpointers are separate packages
and were not installed for this study.

**OpenAI Agents SDK.** `RunState.to_json()` round-trips through JSON and
`RunState.from_json` (a coroutine) rebuilds it against a new `Agent`; the
pending approval is still there and the resume runs the tool once. The run
context is omitted from the JSON unless a `context_serializer` is supplied
(the SDK logs a warning). A card raised from inside a tool (`ask_user` in this
example) has no `RunResult` to save while it is pending, so the choice card
cannot be carried across a restart with this design.

**CrewAI and the Claude Agent SDK.** Nothing to measure: in both, every card is
a blocked call inside the process that owns the run (a hook or a tool's
`_run`; a `control_request` waiting for its reply on stdio), and neither
framework serialises a run in flight. A CrewAI pause that survives a restart
would be a Flow with `@persist` and `human_feedback`, a different program than
a Crew; Claude Code can resume a *transcript* (`resume=session_id`), which
replays the conversation but is not an unanswered permission request. Both
rows say so rather than report a pass.

## Limitations

- **Scripted models.** Every number is for the examples' deterministic
  decision tables, which emit one tool call per turn and never improvise. A
  live model may batch calls (which is where LangGraph's replay matters),
  phrase refusals as prose, or ask unscripted questions. The probes run live
  by setting the examples' model variables, but then they are observations,
  not a benchmark.
- **The adapters are part of the system under test.** 2a and 6 measure the
  adapter kit, not the frameworks; 1a's "guard off" rows measure a worse
  adapter on purpose. Where a framework result depends on how the example
  uses the framework (LangGraph's memo and runtime context, the Agents SDK's
  blocking `ask_user`), another design would give other numbers.
- **One task family.** Five fake tools on a report-publishing task, twelve
  fixtures. Nothing here speaks to streaming, parallel tool calls, handoffs,
  sub-agents, or the frameworks' own evaluation tooling.
- **The Claude Agent SDK column is the adapter and the protocol, not the
  model.** The probes run that example on a fake `claude` (so they stay
  offline and deterministic); the SDK, its control protocol, the in-process
  MCP server and the permission callback are real, the decisions are a
  script's. One real run (12/12, `doctor` 16/16) is recorded in the example's
  README and was not repeated for these tables.
- **Installed versions.** Results are for the versions in the header; the
  test compares tables, not versions, so a newer patch release that changes a
  number will fail the test and that is the intent.
- **No durable stores.** The restart probe shares a `MemorySaver` instance and
  JSON blobs in memory as stand-ins for a database; real stores add failure
  modes (partial writes, concurrent resumes) this does not cover.

## What changed because of this

- **A bug in the LangGraph example, found by probe 1a and fixed.** The memo in
  the `tools` node returned the stored `ToolMessage` *before* calling
  `interrupt()`. LangGraph matches `interrupt()` calls to resume values by
  their order inside the node, so when a node held two interrupting calls
  (`publish_report`, `ask_user`) the third replay skipped the first interrupt
  and `ask_user` received the approval's answer: `set_report_audience` was
  called with `audience='approve'`, returned `status: error`, and the final
  answer said `audience: internal` while the state said the same. The node now
  always calls `interrupt()` and memoises only the side effects after it
  (`examples/langgraph_agent/agent.py::_execute`). The shipped fixtures did not
  catch it because the scripted model never batches calls; the probe's batched
  variant does, and the fix is covered by the committed numbers (1a: 1 publish,
  `pass`).
- **Guard flags on the three examples** (`memoise`, `translate_all_messages`,
  `events_from`), default behaviour unchanged, so the cost of each guard can be
  measured instead of asserted.
- **Documentation.** `docs/adapters.md` and the LangGraph example README state
  the interrupt-ordering rule; the Agents SDK README already noted that
  `ask_user` blocks inside the tool, and 7 gives that note a measured
  consequence (no restart-safe choice card).
- **Not changed, noted as a follow-up.** 1b shows the harness notices a
  duplicating adapter only partially (a soft `tool_results_paired` and whatever
  `tools_not_called` / `max_tool_calls` the fixture happens to declare). A soft
  contract check that two `tool_call` events must not share a `call_id` would
  make it explicit; it is not added here because it changes `report.json` for
  every user and deserves its own change with the baseline regenerated.
- **Two examples added later, with what their probes found.** The Claude Agent
  SDK example's first configuration pre-approved the MCP server in
  `allowed_tools`; the callback never fired and the approval fixtures failed
  `cards_seen`, which is now the measured "guard off" state (1a, 1b) and a
  documented limit. The CrewAI example's scripted model first read
  `publish_report`'s observation as a failure on every third tool use, because
  CrewAI appends its tool-format reminder to that observation
  (`ToolUsage._remember_format`); the script now reads the leading JSON only,
  and the README lists the quirk for anyone writing a model-facing adapter on
  CrewAI.
