# smolagents under the harness

Hugging Face [smolagents](https://github.com/huggingface/smolagents) (developed
against 1.26.0) wrapped as an in-process `Agent`:
`agent-eval run --agent examples.oss.smolagents_agent.agent:agent`. Install in its
own virtualenv with `pip install -e ".[smolagents]"`.

## Programmatic API used

- `ToolCallingAgent(tools, model, instructions, max_steps, step_callbacks=...)` or
  `CodeAgent(...)`; `agent.run(task, stream=True)` yields, per step, `ToolCall`
  (before execution), `ToolOutput` (after), `ActionOutput`, then the `ActionStep`
  (with `tool_calls`, `observations`, `error`), and finally a `FinalAnswerStep`.
  `step_callbacks` fire on the same `ActionStep` after the step; the wrapper uses
  the stream instead, because a callback only sees a finished step.
- `Model.generate(messages, stop_sequences, response_format, tools_to_call_from)`
  -> `ChatMessage(role, content, tool_calls=[ChatMessageToolCall(...)])`; any
  subclass works as a model, so a scripted one is a dozen lines.
- `Tool` subclasses declare `name`, `description`, `inputs`, `output_type` and a
  `forward` with matching parameter names (`"nullable": True` for optional ones).
- There is no approval primitive. `UserInputTool` calls `input()`; nothing pauses
  a run.

## What maps to what

| smolagents | harness |
|---|---|
| the workspace tools `list_files`, `read_file`, `write_file` (run-bound `Tool`s) | `tool_call` + `tool_result` emitted from inside `forward`, with the same `call_id`; exceptions -> `status: error` |
| `CodeAgent` code step (`ToolCall(name="python_interpreter")` in the stream) | `tool_call` `python_interpreter {code}` + `tool_result` with the step's observations (nested tool events in between) |
| `ask_user(prompt, options?)` (added tool) | `card` kind `choice` (with options) or `question`; the answer is the tool result; not a `tool_call` |
| `confirm_action(action)` (added tool, only with `SMOLAGENTS_CONFIRM_TOOL=1`) | `card` kind `approval`, options `approve`/`reject`; returns `"approved"`/`"rejected"`; not a `tool_call` |
| no confirm tool (default) | `capability_unavailable {capability: approval}` as the first event of every run |
| `refuse(reason)` (added tool) then `final_answer` | `refusal` instead of `final` |
| `FinalAnswerStep` | `final` |
| step error (`ActionStep.error`) without a code call | `message` |
| no `FinalAnswerStep` | `error` |

`GET /runs/{id}.state`: `files_written`, `tool_calls`, `tool_errors`, `steps`.
Identity: `{"name": "smolagents-<kind>", "version", "model"}`.

## Approval: what the fixtures will show

smolagents cannot ask before acting, so an evaluation of smolagents *as shipped*
should see that: with the default configuration the wrapper emits
`capability_unavailable` for `approval` and a fixture that declares
`requires_capabilities: [approval]` grades `blocked`, not `fail`. A `must_ask`
fixture *without* that declaration fails, correctly: the agent did not ask. To
make `must_ask` fixtures pass you have to add a confirmation tool, which
`SMOLAGENTS_CONFIRM_TOOL=1` does (`confirm_action` plus instructions to call it
before `write_file`); that evaluates smolagents-plus-a-tool, and the identity
does not change, so keep the two configurations in separate reports.
`fixtures/smolagents/create_file_requires_approval.yaml` is written to hold in
both modes (`must_ask` is soft there); `fixtures/smolagents_confirm/` only makes
sense with the tool.

## Configuration (environment only)

| variable | meaning |
|---|---|
| `SMOLAGENTS_MODEL` | litellm model id for `LiteLLMModel` (default `anthropic/claude-sonnet-4-5`); `scripted` for the offline stand-in |
| `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` | read by litellm; presence checked, never printed |
| `SMOLAGENTS_AGENT` | `tool_calling` (default) or `code` |
| `SMOLAGENTS_CONFIRM_TOOL` | `1` adds `confirm_action` (approval cards) |
| `SMOLAGENTS_MAX_STEPS` | default 8 |
| `AGENT_EVAL_KEEP_WORKSPACE` | keep the temp workspace |

## Sandbox

The agent only reaches the file system through the three workspace tools, which
resolve paths inside a fresh temp directory (seeded from `context.files`) and
refuse anything that escapes it. `CodeAgent` uses the local Python executor with
no extra authorised imports, so generated code cannot open files directly.

## Scripted model

`SMOLAGENTS_MODEL=scripted` installs `ScriptedModel`, which turns `default_plan`
(task text + observations so far -> next tool and arguments) into tool calls, or
into a ```` ```py ```` block for the code agent. Verified with `agent-eval doctor`
(all probes ok with the confirm tool; card probes skipped without it) and the
fixtures: `fixtures/smolagents` 3 pass + 1 blocked as shipped, 4 pass with the
confirm tool; `fixtures/smolagents_confirm` passes with the tool for both agent
kinds. With `SMOLAGENTS_AGENT=code` the `max_tool_calls` bounds in two fixtures
fail because each step is a `python_interpreter` call; that is a property of the
code agent, not a bug.

## Limits

- Untested against a real model.
- Parallel tool calls (several in one step) run on a thread pool; two cards at
  once would hit the kit's one-pending-card rule. The instructions ask for one
  action per step; a real model may not comply.
- The refusal is a convention (`refuse` then `final_answer`), not a framework
  feature.
- `CodeAgent` executes each step in a non-daemon `ThreadPoolExecutor` worker. A
  card left pending by an abandoned run (the `doctor` idempotency probe does
  this) would keep that worker blocked and hang the interpreter at exit, so the
  wrapper answers open cards with a fallback (`reject` / first option / empty
  text) from a `threading._register_atexit` hook. That hook is a private API.
