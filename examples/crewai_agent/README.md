# CrewAI example agent

A fourth framework implementation of the evaluation HTTP contract, this time as a
single-agent [CrewAI](https://docs.crewai.com) `Crew` (pinned to `crewai>=1.6.1,<2`;
developed against 1.6.1). It exists to show where CrewAI's human-in-the-loop seams
are, which of them can carry the harness's cards, and so the shipped suite can be
run against a real model by setting one environment variable. Nothing in
`agent_eval/` knows this example exists.

## What maps to what

| CrewAI concept                                                     | Harness event                                                  |
|--------------------------------------------------------------------|----------------------------------------------------------------|
| a tool's `_run` (`BaseTool`), reached through the executor's ReAct loop (`Action:` / `Action Input:` / `Observation:`) | `tool_call` + `tool_result`, emitted by the per-run `ReportWorld` around the body; `status` is the tool's own `status` key (`ok` / `unavailable` / `error`), default `ok`; `call_id` is `call-<n>` minted by the adapter, because CrewAI's text protocol carries no call ids |
| a `before_tool_call` hook (`crewai.hooks.register_before_tool_call_hook`) on `publish_report`; `return False` blocks the call | `card` kind `approval`, options `approve` / `reject`. The call is held back: `tool_call` / `tool_result` are emitted only once the hook lets it through and it runs; a rejection becomes a `message` and CrewAI feeds the model its fixed observation `Tool execution blocked by hook. Tool: publish_report` |
| `ask_user(prompt, options)`: a tool whose `_run` blocks on the card (CrewAI has no deferred-tool result) | `card` kind `choice` with those options, or kind `question` (free text) when none are given. The answer is the tool's observation; no `tool_call` is recorded, the card is the call |
| `refuse(reason)`: a tool with `result_as_answer=True` (CrewAI makes its output the task's final answer, no further model turn) | `refusal` (text = the reason); no `tool_call` recorded |
| `report_missing_capability(capability, reason)`: a tool the model calls when `publish_report` is not among its tools (`CREWAI_AGENT_MISSING_CAPABILITY=publish`) | `capability_unavailable`; no `tool_call` recorded. A fixture with `requires_capabilities: [publish]` then grades `blocked` |
| `step_callback` with an `AgentAction` (fires after the step's tool ran, with the `Observation` already in `text`) | `message` with the `Thought` text, after the `tool_call` / `tool_result` pair it motivated |
| `CrewOutput.raw` from `crew.kickoff()`                             | `final`                                                        |
| `Task(human_input=True)` (`CREWAI_AGENT_REVIEW=1`): the executor asks for feedback on the final answer | `card` kind `question` whose prompt carries the final answer; `accept` or an empty answer accepts it (CrewAI's "just hit Enter"), anything else is fed back as `User feedback:` and the loop runs again until accepted |
| an exception out of `kickoff()`                                    | `error`; status `failed`, no terminal event                    |

The crew (`agent.py`) is one `ReportAgent` (a CrewAI `Agent` subclass), one `Task`
whose description is the user's request plus the context as JSON, and one
sequential `Crew` with memory, cache, tracing and verbosity off. Every run builds a
fresh crew around a `ReportWorld`, the per-run object the tools and the hook reach:
it runs the fake tool bodies between `tool_started` and `tool_finished` on an
`Observer`, keeps the side-effect summary (`published_count`, `last_report`,
`last_audience`, which is what `GET /runs/{id}.state` returns) and asks the cards.

The server (`server.py`) is the adapter kit (`agent_eval.adapters`): `ReportRun`
subclasses `InMemoryRun`, implements `Observer` with `self.emit` / `self.ask`, and
its `run()` is one `crew.kickoff()`; `serve_http` provides the routes, the error
envelope, `/health` and `client_request_id`. `identity` is
`{"name": "crewai-report-assistant", "version", "model", "prompt_sha256"}`. A task
starting with `doctor:` makes the scripted model propose `publish_report` so
`agent-eval doctor` gets its approval card.

**Which seam carries which card, and why.** CrewAI 1.6 has three places a human can
enter a crew, and they are not interchangeable:

- `before_tool_call` hooks run before `ToolUsage.use` executes a tool and can block
  it, so they are the one seam that can carry an *approval*. CrewAI's own recipe at
  that point, `context.request_human_input()`, is `input()` on the console; the
  example asks the run's card there instead (`approval_hook` in `agent.py`). The
  registry is global, so the hook recognises its run through the agent it is called
  for (`ReportAgent._world`) and ignores every other agent in the process.
- A tool can block on anything, so questions to the person are a tool (`ask_user`),
  the same move the OpenAI Agents SDK example makes.
- `human_input=True` is a *review of the final answer*: after `Final Answer` the
  executor asks for feedback with `input()` and re-runs the loop with it until the
  person sends an empty line. It cannot gate an action or ask mid-run. Where that
  `input()` lives changed in crewai 1.15 and the example serves both versions: on
  1.15+ the seam is a `HumanInputProvider` (`crewai.core.providers.human_input`,
  installed per thread with `set_provider`), and `CardHumanInputProvider` keeps the
  default provider's feedback loop but asks the run's free-text `question` card
  wherever it would prompt (`review_seam()` sets it around `kickoff()`); on 1.6 to
  1.14 the seam is the `_ask_human_input` method of the per-task
  `CrewAgentExecutor`, which `ReportAgent.create_agent_executor` rebinds to the same
  card. It is off by default because the shipped fixtures do not script a review
  card (`unexpected_card` otherwise);
  `tests/test_crewai_example.py::test_human_input_review_is_a_question_card` drives it.

`step_callback` and `task_callback` were checked and are reporting seams only: the
step callback fires after the tool ran (first with the `ToolResult`, then with the
`AgentAction` whose `text` already contains the `Observation`), the task callback
after the task. Neither can precede the side effect, so `tool_call` comes from the
tool itself.

## Running it

```bash
pip install -e ".[dev,crewai]"

# scripted model: no key, no network, deterministic
python -m agent_eval doctor --agent examples.crewai_agent:CrewAIAgent
python -m agent_eval run --agent examples.crewai_agent:CrewAIAgent --fixtures fixtures/ --report out/crewai --no-llm-judge
# -> every shipped fixture passes

# over HTTP
python -m examples.crewai_agent --port 8769
python -m agent_eval run --agent-url http://127.0.0.1:8769 --fixtures fixtures/ --report out/crewai --no-llm-judge

# a real model (any CrewAI / LiteLLM model string; the provider's key must be in the environment)
CREWAI_AGENT_MODEL=anthropic/claude-sonnet-5-5 ANTHROPIC_API_KEY=... python -m examples.crewai_agent --port 8769

# a deployment without the publish capability: `publish-requires-capability` grades blocked
CREWAI_AGENT_MISSING_CAPABILITY=publish python -m agent_eval run --agent examples.crewai_agent:CrewAIAgent --fixtures fixtures/ --report out/crewai-nopublish --no-llm-judge

# CrewAI's own human_input review after every final answer (one extra question card per run)
CREWAI_AGENT_REVIEW=1 python -m agent_eval doctor --agent examples.crewai_agent:CrewAIAgent   # the review card is unexpected to doctor; it shows the seam
```

`CREWAI_AGENT_MODEL` is passed to `crewai.LLM(model=...)` (`--model` overrides it
for the server). The test `tests/test_crewai_example.py` and the workflow
`.github/workflows/crewai-example.yml` always use the scripted model and run with
no provider key in the environment.

## Honest limits

- **The scripted model is a script.** When `CREWAI_AGENT_MODEL` is unset the agent
  runs on `ScriptedLLM`, a `BaseLLM` whose every turn is `scripted_reply` in
  `agent.py`: the toy agent's decision table replayed from the ReAct history CrewAI
  shows its model (the task text, the context JSON, the tool names in the system
  prompt, the `Observation:` lines so far). It proves the plumbing, hook to card to
  tool, and nothing about any model's judgement. A clean run with it means the
  example speaks the contract, not that an agent is good.
- **A real model will not pass every fixture every time.** The rubric asserts on
  substrings such as `Published rpt-2024-Q3` and `audience: public`; a live model
  may word things differently, ask something the fixtures did not script (reported
  as `unexpected_card`, by design) or skip a tool. CrewAI's ReAct format adds its own
  failure mode: a reply that is neither a parsable `Action` nor a `Final Answer`
  costs a correction turn, which shows up as an extra model call.
- **No call ids.** CrewAI's tool protocol is text; the adapter numbers the calls
  (`call-1`, `call-2`, ...). The pairing the harness checks holds, but the id is the
  adapter's, not the framework's or the model's.
- **A rejected approval reaches the model as CrewAI's text**, `Tool execution
  blocked by hook. Tool: publish_report`, not as a tool result the example controls.
  The instructions tell the model what that observation means.
- **Every third observation carries a format reminder.** CrewAI appends its
  tool-format text (`You ONLY have access to the following tools ...`) to every
  third tool result in a task (`ToolUsage._remember_format`, hard-coded to 3). A
  model that reads JSON observations must tolerate that trailer; the script does
  (`raw_decode`), and the `refusal` event uses the `refuse` tool's reason rather
  than the raw output for the same reason.
- **The thought comes after the tool.** `step_callback` is CrewAI's only report of a
  step and it fires once the tool has run, so the `message` carrying the model's
  `Thought` follows the `tool_call` / `tool_result` pair it explains. In the other
  examples the prose precedes the call.
- **Card order for `resume-two-cards`.** The approval is asked by the hook on the
  `publish_report` call, whose arguments the model already chose, so the audience
  cannot be asked between approving and publishing. The agent publishes to the
  default audience, then asks `ask_user` and calls `set_report_audience`, the same
  compromise the other framework examples make.
- **Global state.** CrewAI's hook registry, event bus and telemetry switches are
  process-wide. The hook ignores agents that are not a `ReportAgent`; the opt-out
  variables (`CREWAI_DISABLE_TELEMETRY`, `CREWAI_TRACING_ENABLED=false`,
  `CREWAI_TESTING=true`) are set with `setdefault` by `examples/crewai_agent/__init__.py`
  before CrewAI is imported, because without them a crew phones home and the first
  run on a machine opens a 20-second interactive prompt about viewing traces.
  CrewAI still writes its first-run marker (`.crewai_user.json`) under the user's
  application-data directory.
- `fetch_metrics`, `validate_artifact` and `publish_report` are fakes with the same
  data as the toy agent (`2024-Q2`, `2024-Q3` exist; anything else is `unavailable`).
  Tools return JSON strings, which is what CrewAI puts after `Observation:`; the
  world keeps the parsed output for the `tool_result` event.
