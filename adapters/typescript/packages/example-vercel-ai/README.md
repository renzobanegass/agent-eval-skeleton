# Vercel AI SDK example agent

The evaluation contract implemented on the [Vercel AI SDK](https://ai-sdk.dev) (`ai@7.1.1`,
`ToolLoopAgent`) through `@agent-eval/adapter-kit`. It exists to show how the SDK's
human-in-the-loop primitive, tool approval, lands on the harness's cards, and so the
shipped suite can run against a real model by setting one environment variable. With no
configuration it runs on a scripted mock model (no key, no network). Nothing in
`agent_eval/` knows this example exists.

## What maps to what

| AI SDK concept                                                                                                                                                                                                                                                          | Harness event                                                                                                                                                                                                                                          |
| ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| a tool the loop executed (`onToolExecutionStart` / `onToolExecutionEnd` callbacks of `agent.generate`)                                                                                                                                                                  | `tool_call` + `tool_result`, `call_id` = the SDK's `toolCallId`; `status` is the tool output's own `status` key (`ok` / `unavailable` / `error`), default `ok`; a tool that threw is `status: error`                                                   |
| `tool({ needsApproval: true })` on `publish_report`: `generate()` stops with a `tool-approval-request` part in `result.content`                                                                                                                                         | `card` kind `approval`, prompt `Publish report <id>?`, options `approve` / `reject`. The proposal is held back: `tool_call` / `tool_result` appear only once it is approved and actually runs; a rejection becomes a `message` and the tool never runs |
| resume: a `{role: "tool", content: [{type: "tool-approval-response", approvalId, approved}]}` message appended to the history and a new `generate()`; the SDK executes the approved tool first (or feeds the model an `execution-denied` result) and continues the loop | the events that follow `POST /runs/{id}/cards/{card_id}`                                                                                                                                                                                               |
| `ask_user(prompt, options?)`: a plain tool whose `execute` awaits `run.ask(...)`                                                                                                                                                                                        | `card` kind `choice` (with options) or `question` (free text); the answer is the tool's return value. No `tool_call` is recorded: the card is the call                                                                                                 |
| `Output.object({kind: "final" \| "refusal", text})` as the structured final answer                                                                                                                                                                                      | `final` or `refusal`                                                                                                                                                                                                                                   |
| an exception out of `agent.generate`                                                                                                                                                                                                                                    | `error`; status `failed`, no terminal event                                                                                                                                                                                                            |

`ReportRun` subclasses `InMemoryRun`; its `run()` loops `agent.generate()` over an explicit
message history, answering approval requests with cards between calls. State
(`published_count`, `last_report`, `last_audience`) lives in the run's `ReportWorld` and is
what `GET /runs/{id}.state` returns; `identity` carries the model name and a hash of the
instructions. A task starting with `doctor:` makes the scripted model propose
`publish_report` so `agent-eval doctor` gets its approval card.

## Running it

```bash
cd adapters/typescript && npm ci && npm run build

# scripted model: no key, no network, deterministic
node packages/example-vercel-ai/dist/src/server.js --port 8781
agent-eval doctor --agent-url http://127.0.0.1:8781
agent-eval run --agent-url http://127.0.0.1:8781 --suite suites/default.yaml --report out/vercel-ai --no-llm-judge

# a real model: the provider SDK reads its own key from the environment, nothing here does
VERCEL_AI_MODEL=openai:gpt-5 OPENAI_API_KEY=... node packages/example-vercel-ai/dist/src/server.js --port 8781
VERCEL_AI_MODEL=anthropic:claude-sonnet-5-5 ANTHROPIC_API_KEY=... node packages/example-vercel-ai/dist/src/server.js --port 8781
```

`VERCEL_AI_MODEL` is `openai:<model>` (`@ai-sdk/openai`) or `anthropic:<model>`
(`@ai-sdk/anthropic`); `--model` overrides it. Keys are never read, logged or hardcoded by
this example: the provider packages pick up `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` themselves.

## Results on the scripted model

Measured on 2026-12-06 against `ai@7.1.1`, Node 26.13, from this repository
(`tests/test_typescript_kit.py` repeats both runs in CI):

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
  agent's decision table against the prompt (task text, context JSON, tool results seen).
  It proves the plumbing, approval request to card to approval response to the next model
  turn, and nothing about any model's judgement.
- **`result.response.messages` only holds the last step** (ai 7.1.1). Carrying it forward
  alone drops the earlier steps and the model re-runs their tools. The run appends
  `result.steps.flatMap(s => s.response.messages)` instead.
- **An approved tool's result is not in any step's messages.** After a
  `tool-approval-response`, the SDK runs the tool at the start of the next `generate()` and
  reports its result in `result.content` only; a further `generate()` then fails with
  `AI_MissingToolResultsError`. The run re-inserts those results as a `tool` message before
  the new steps. One approval per run never hits this; the loop handles several.
- **`result.output` rejects** (`AI_NoOutputGeneratedError`) when the call stopped on an
  approval request; the run reads it only when no approval is pending.
- **Card order for `resume-two-cards`.** With `needsApproval` the proposal already carries
  its arguments, so the audience cannot be asked between approval and publishing. The
  fixture expects `approval` then `choice`, so this agent publishes to the default audience,
  then asks `ask_user` and calls `set_report_audience` (a tool the toy agent does not have).
- **Several approval requests in one step** are asked one card at a time, each `ask`
  returning before the next card is emitted, so the kit's one-pending-card rule holds.
- `capability_unavailable` is not exercised: the example has no disabled-capability mode.
- **Node >= 22** is required by `ai@7` (the kit itself runs on Node 20).
