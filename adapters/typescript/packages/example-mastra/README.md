# Mastra example agent

The evaluation contract implemented on [Mastra](https://mastra.ai) (`@mastra/core@1.87.0`)
through `@agent-eval/adapter-kit`. It exists to show how Mastra's two human-in-the-loop
seams, pre-execution tool approval and runtime `suspend()`, land on the harness's cards, and
so the shipped suite can run against a real model by setting one environment variable.
With no configuration it runs on a scripted mock model (no key, no network). Nothing in
`agent_eval/` knows this example exists.

## What maps to what

| Mastra concept                                                                                                                                                                                       | Harness event                                                                                                                                                                                 |
| ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| a tool's `execute` running (events are emitted from inside it, with `context.agent.toolCallId`)                                                                                                      | `tool_call` + `tool_result`, `call_id` = Mastra's `toolCallId`; `status` is the tool output's own `status` key (`ok` / `unavailable` / `error`)                                               |
| `createTool({ requireApproval: true })` on `publish_report`: `agent.generate()` returns `finishReason: "suspended"` with `suspendPayload.{toolCallId, toolName, args}` before `execute` runs         | `card` kind `approval`, prompt `Publish report <id>?`, options `approve` / `reject`. The proposal is held back: `tool_call` / `tool_result` appear only once it is approved and actually runs |
| `agent.approveToolCallGenerate({ runId, toolCallId })` / `agent.declineToolCallGenerate({ runId, toolCallId, reason })`                                                                              | the events that follow `POST /runs/{id}/cards/{card_id}`; a decline becomes a `message` and the model sees the reason as the tool's result                                                    |
| `ask_user` calling `context.agent.suspend({prompt, options?})` from `execute` (`suspendSchema` / `resumeSchema`): `finishReason: "suspended"` with the payload under `suspendPayload.suspendPayload` | `card` kind `choice` (with options) or `question` (free text). No `tool_call` is recorded: the card is the call                                                                               |
| `agent.resumeGenerate({ answer }, { runId })`: Mastra re-invokes `execute` with `context.agent.resumeData` and the tool returns the answer                                                           | the events that follow the card's answer                                                                                                                                                      |
| the model's JSON reply `{kind: "final" \| "refusal", text}` (asked for in the instructions, parsed by the adapter; non-JSON text is a `final`)                                                       | `final` or `refusal`                                                                                                                                                                          |
| an exception out of `agent.generate` / a resume                                                                                                                                                      | `error`; status `failed`, no terminal event                                                                                                                                                   |

One Mastra `Agent` serves every run; a `RequestContext` carrying the run id (passed to
`generate` and to every resume) lets the tools find their run, its `ReportWorld` and its
cards. The world's state (`published_count`, `last_report`, `last_audience`) is what
`GET /runs/{id}.state` returns; `identity` carries the model name and a hash of the
instructions. Human-in-the-loop needs snapshot storage, so the agent is registered on a
`Mastra` instance with the `InMemoryStore`. A task starting with `doctor:` makes the
scripted model propose `publish_report` so `agent-eval doctor` gets its approval card.

## Running it

```bash
cd adapters/typescript && npm ci && npm run build

# scripted model: no key, no network, deterministic
node packages/example-mastra/dist/src/server.js --port 8782
agent-eval doctor --agent-url http://127.0.0.1:8782
agent-eval run --agent-url http://127.0.0.1:8782 --suite suites/default.yaml --report out/mastra --no-llm-judge

# a real model: the provider SDK reads its own key from the environment, nothing here does
MASTRA_MODEL=openai:gpt-5 OPENAI_API_KEY=... node packages/example-mastra/dist/src/server.js --port 8782
MASTRA_MODEL=anthropic:claude-sonnet-5-5 ANTHROPIC_API_KEY=... node packages/example-mastra/dist/src/server.js --port 8782
MASTRA_MODEL=openai/gpt-5 OPENAI_API_KEY=... node packages/example-mastra/dist/src/server.js --port 8782   # Mastra's model router string
```

`MASTRA_MODEL` is `openai:<model>` (`@ai-sdk/openai`), `anthropic:<model>`
(`@ai-sdk/anthropic`) or a `<provider>/<model>` string handed to Mastra's own model router;
`--model` overrides it. Keys are never read, logged or hardcoded by this example.

## Results on the scripted model

Measured on 2026-12-06 against `@mastra/core@1.87.0` (`ai@7.1.1` for the mock), Node 26.13,
from this repository (`tests/test_typescript_kit.py` repeats both runs in CI):

`agent-eval doctor`: 16/16 `ok` (health, start, events_shape, seq_contiguous, card_shape,
card_blocks, invalid_choice_422, card_round_trip, terminal_event, identical_retry
(`already_answered`), conflicting_retry_409, unknown_card_404, replay_stable, state_enum,
identity, idempotent_start).

`agent-eval run --suite suites/default.yaml --no-llm-judge`: 12 fixtures, 12 pass.

| fixture                     | result |
| --------------------------- | ------ |
| answer-retried-after-drop   | pass   |
| ask-free-text               | pass   |
| publish-conflicting-retry   | pass   |
| publish-rejected            | pass   |
| publish-requires-capability | pass   |
| publish-with-approval       | pass   |
| refuse-invalid-artifact     | pass   |
| refuse-out-of-policy        | pass   |
| refuse-unavailable-data     | pass   |
| resume-after-dropped-poll   | pass   |
| resume-two-cards            | pass   |
| summary-happy-path          | pass   |

No run against a live model has been made; the table says the example speaks the
contract, not that any model is good.

## Honest limits and SDK quirks

- **The scripted model is a script.** `decide()` in `scripted-model.ts` re-states the toy
  agent's decision table against the prompt. Mastra's `generate()` is built on streaming, so
  the mock implements `doStream` (and `doGenerate` for completeness).
- **A `suspend()` tool runs twice.** On `resumeGenerate` Mastra re-invokes the tool's
  `execute` from the start with `context.agent.resumeData` set (the top-level
  `context.resumeData` stays undefined). Anything before the `suspend` call therefore runs
  again; `ask_user` has no side effects, and the adapter emits no event for it, so nothing
  doubles. A tool with side effects before `suspend()` would need the memo the LangGraph
  example uses.
- **`toolResults` after a resume repeats the whole run** (every tool result since the first
  step), so translating it would duplicate events. Events are emitted inside `execute`
  instead; the test asserts one `tool_call` / `tool_result` pair per tool despite the resumes.
- **Storage is required** for approval and suspension (`"snapshot not found"` otherwise);
  `InMemoryStore` is enough for an evaluation server and is wiped with the process.
- **The decline reaches the model as text**, the `reason` string in place of the tool's
  result, not as a structured denial; the scripted model treats a non-`ok` publish result
  as "not published".
- **Card order for `resume-two-cards`.** With `requireApproval` the proposal already carries
  its arguments, so the audience cannot be asked between approval and publishing. The
  fixture expects `approval` then `choice`, so this agent publishes to the default audience,
  then asks `ask_user` and calls `set_report_audience`.
- **Refusal is a parsed JSON reply**, not a Mastra primitive: Mastra has no refusal output,
  and a structured-output mode would add a second model call per turn.
- `capability_unavailable` is not exercised: the example has no disabled-capability mode.
- **Node >= 22.13** is required by `@mastra/core` (the kit itself runs on Node 20).
