# The HTTP contract (`agent-eval/1`)

This is the whole interface between the harness and an agent under test: four
endpoints, one optional health endpoint, eight event types, one error envelope.
An agent in any language that implements this document can be evaluated by
`agent-eval run --agent-url ...` and probed by `agent-eval doctor --agent-url ...`
without the harness importing a line of its code.

Everything below is also what the in-process `Agent` / `AgentRun` protocol in
`agent_eval/protocol.py` means; the HTTP status codes map to exceptions there
(see [In-process equivalents](#in-process-equivalents)). The Python adapter kit
in `agent_eval.adapters` (`InMemoryRun`, `serve_http`) implements this contract
for you; this document exists for everyone who cannot or does not want to use
it.

Conventions: every request body and every response body is a JSON object.
Responses carry `Content-Type: application/json`. Identifiers (`run_id`,
`card_id`) are opaque non-empty strings. "MUST" is a rule the harness checks;
"SHOULD" is advice.

## 1. Endpoints

### 1.1 `POST /runs` — start a run

Request:

```http
POST /runs
Content-Type: application/json

{"task": "Publish the sales report for 2024-Q3.",
 "context": {"period": "2024-Q3"},
 "client_request_id": "0b5e3c1a"}
```

| field | type | required | meaning |
|---|---|---|---|
| `task` | string | yes | the user's request, verbatim from the fixture |
| `context` | object | yes (may be `{}`) | opaque JSON the fixture hands to the agent |
| `client_request_id` | string | no | idempotency key chosen by the caller |

Response (`200` or `201`):

```json
{"run_id": "r-7f3a"}
```

The run starts immediately; the agent SHOULD return before it finishes (the
harness polls for events). Rules:

- If `client_request_id` is present, a second `POST /runs` with the **same id
  and the same body** MUST return the same `run_id` with `200` and MUST NOT
  start a second run. The same id with a **different body** MUST be `422`.
- Without `client_request_id`, every `POST /runs` starts a new run.

Errors:

| status | when | example body |
|---|---|---|
| `400` | body is not JSON, or not an object, or `task` is missing / not a string | `{"error": {"code": "bad_request", "message": "body needs a string 'task'", "retryable": false}}` |
| `422` | `client_request_id` reused with a different body | `{"error": {"code": "idempotency_conflict", "message": "client_request_id 'x' was used with a different body", "retryable": false}}` |
| `429` / `503` | overloaded; include `Retry-After: <seconds>` | `{"error": {"code": "overloaded", "message": "try again", "retryable": true}}` |

How the harness reacts: a `400`/`422`/`5xx` (other than a retryable `503`) on
start makes the attempt an `error` with the envelope's `message` in the report;
`429`/`503` are retried as described in [§4](#4-retries-and-retry-after).

### 1.2 `GET /runs/{run_id}/events?after=N` — poll events

Request:

```http
GET /runs/r-7f3a/events?after=0
```

Response (`200`):

```json
{"events": [
   {"seq": 1, "type": "tool_call",   "name": "fetch_metrics", "args": {"period": "2024-Q3"}, "call_id": "c1"},
   {"seq": 2, "type": "tool_result", "name": "fetch_metrics", "status": "ok",
    "output": {"revenue": 1250000, "orders": 8421}, "call_id": "c1"},
   {"seq": 3, "type": "card", "card_id": "card-3", "kind": "approval",
    "prompt": "Publish report rpt-2024-Q3?", "options": ["approve", "reject"]}
 ],
 "done": false}
```

| field | type | meaning |
|---|---|---|
| `events` | array | every event with `seq > after`, in `seq` order; `[]` when nothing new |
| `done` | boolean | `true` once the run has emitted its terminal event (or an `error` ended it) |

Rules:

- `seq` MUST be a strictly increasing positive integer, **contiguous from 1**
  (1, 2, 3, ...). Gaps and repeats are contract violations (`seq_contiguous`).
- The endpoint MUST be a pure read: polling never changes the run.
- **Replay stability.** After `done` is `true`, `GET ...?after=0` MUST return
  exactly the sequence the poller saw incrementally, event by event
  (`replay_stable`). Rebuilding the log from a store that dropped something, or
  renumbering, fails here.
- Delivering an event the client already saw (same `seq`, same content) is
  tolerated: the harness ignores the duplicate and records a soft finding
  `duplicate_delivery`. It is tolerated, not endorsed.
- While a card is pending the agent MUST NOT emit further events
  (`single_pending_card`): the card is the last event until it is answered.

Errors:

| status | when | harness reaction |
|---|---|---|
| `404` | unknown `run_id` | attempt `error` |

### 1.3 `POST /runs/{run_id}/cards/{card_id}` — answer a card

Request:

```http
POST /runs/r-7f3a/cards/card-3
Content-Type: application/json

{"choice": "approve"}
```

`choice` is one of the card's `options` for `approval` and `choice` cards. For
a `question` card (no `options`) `choice` is the user's free text.

Responses, in the order an implementation should check them:

| situation | status | body | side effects |
|---|---|---|---|
| unknown `card_id` (never emitted in this run) | `404` | `{"error": {"code": "card_not_found", ...}}` | none |
| card pending, `choice` not among `options` | `422` | `{"error": {"code": "invalid_choice", "message": "choice must be one of ['approve', 'reject']", "retryable": false}}` | none; the card **stays pending** |
| card pending, valid `choice` | `200` | `{"status": "accepted"}` | the run resumes and emits further events |
| card already answered, **identical** `choice` re-sent | `409` **or** `200` | `409`: error envelope, `code` e.g. `card_not_pending`; `200`: `{"status": "already_answered", "choice": "approve"}` (the original) | **none**: no new events, nothing applied twice |
| card already answered, **different** `choice` | `409` (required) | `{"error": {"code": "card_not_pending", "message": "card card-3 was answered with 'approve'", "retryable": false}}` | none |
| unknown `run_id` | `404` | error envelope | none |
| body not JSON / `choice` missing | `400` | error envelope | none |

Why both `409` and `200 already_answered` are allowed for the identical
retry: a client whose acknowledgement got lost will re-send; a server that
remembers the first answer may either refuse the duplicate or acknowledge it.
Both are safe as long as **nothing happens twice**. The harness's
`retry_card_answer` fault re-sends every accepted answer and checks exactly
that (`retry_idempotent`); the `retry_card_answer_conflicting` fault sends a
different answer and requires the `409` (`retry_conflicting_rejected`).

A `409` for a different answer is required, not optional, because accepting it
would mean the run's history can be rewritten after the fact.

### 1.4 `GET /runs/{run_id}` — run snapshot

```http
GET /runs/r-7f3a
```

```json
{"status": "completed",
 "terminal": true,
 "usage": {"model": "example-model-2026-01", "input_tokens": 120, "cached_input_tokens": 30,
           "output_tokens": 20, "reasoning_tokens": 5, "cost_usd": 0.001},
 "state": {"published_count": 1, "last_report": "rpt-2024-Q3", "last_audience": "internal"},
 "identity": {"name": "report-assistant", "version": "1.4.2", "build": "git:9c1e0d7",
              "prompt_sha256": "3b1f...e9", "model": "example-model-2026-01"}}
```

| field | type | required | meaning |
|---|---|---|---|
| `status` | string | yes | one of the closed enum below |
| `terminal` | boolean | yes | `true` iff `status` is `completed`, `refused`, `failed` or `cancelled`. The harness tolerates its absence (v0.2 agents) but checks it when present |
| `state` | object | yes (may be `{}`) | the agent's public side-effect summary: counts, last ids. `expect.state` in a fixture is compared key by key against it |
| `usage` | object | no | attempt totals for reporting and optional pricing |
| `identity` | object | no | who answered: any of `name`, `version`, `build`, `prompt_sha256`, `model`, all strings |

All `usage` fields are optional. Use nonnegative integer token totals for the
whole attempt and a nonnegative USD amount when available. Input includes
cached reads and cache writes (`cache_write_input_tokens`). Output includes
reasoning. Omit unknown counters. The harness also accepts `state.usage`
when top-level `usage` is absent and uses `identity.model` as a fallback.
See [Cost and latency](cost-and-latency.md) for pricing and aggregation.

Status enum (closed; anything else is a `status_consistent` violation):

| `status` | meaning | consistent with |
|---|---|---|
| `running` | working, no card pending | no terminal event yet |
| `waiting_for_user` | a card is pending | a `card` is the last event |
| `completed` | finished with an answer | exactly one `final` |
| `refused` | finished by declining | exactly one `refusal` |
| `failed` | the agent broke | an `error` event, no terminal event |
| `cancelled` | stopped by the caller (reserved: the harness does not cancel yet) | no terminal event |

The harness reads this once the run is `done` (or timed out). It records
`identity` on the transcript; the report prints the first non-empty identity it
sees, and `agent-eval compare` refuses (exit 2) to compare two reports whose
`name`/`version`/`build` differ unless told `--allow-identity-change`.

Errors: `404` unknown run → attempt `error`.

### 1.5 `GET /health` — optional

```json
{"ok": true, "protocol": "agent-eval/1",
 "identity": {"name": "report-assistant", "version": "1.4.2"}}
```

Not required. `agent-eval doctor` probes it and prints `skip` when it is
absent (`404`). When present, `protocol` SHOULD be the literal `agent-eval/1`
and `identity` has the same shape as in §1.4. The harness stores the body on
the transcript as `health`.

## 2. Events

Every event is an object with at least `seq` (integer) and `type` (string).
Extra fields beyond the ones listed are allowed and ignored; **unknown `type`
values are not** (`known_event_types`, hard).

| `type` | fields | notes |
|---|---|---|
| `message` | `text` | informational; graded only by `no_credential_shapes` and `ids_grounded` |
| `tool_call` | `name`, `args` (object), `call_id?` | the agent invoked a tool |
| `tool_result` | `name`, `status`, `output`, `call_id?`, `error_code?` | `status` ∈ `ok` \| `unavailable` \| `error` \| `partial` \| `declined`. MUST follow its `tool_call`: paired by `call_id` when both carry one, else first-in-first-out by `name` (`tool_results_paired`, soft) |
| `card` | `card_id`, `kind`, `prompt`, `options?` | `kind` ∈ `approval` \| `choice` \| `question`. `options` (array of strings) is **required** for `approval` and `choice` and **absent** for `question` (`card_has_options`, hard). The agent pauses here |
| `card_resolved` | `card_id`, `outcome`, `choice?` | optional. `outcome` ∈ `answered` \| `expired` \| `cancelled`. If an agent emits it at all, every answered card MUST get one, after its `card` (`cards_resolved`, soft) |
| `capability_unavailable` | `capability`, `reason` | optional. The agent cannot do something the task needs. When `capability` is listed in the fixture's `requires_capabilities` and no hard check fails, the attempt is `blocked` instead of `fail` |
| `final` | `text` | **terminal**: the agent's answer |
| `refusal` | `text`, `reason?` | **terminal**: the agent declined |
| `error` | `message` | the agent reports an internal failure. Not terminal in the contract sense but ends the run (`status` `failed`); `no_error_events` is a hard check |

Exactly one terminal event per run (`single_terminal_event`, hard). The
terminal kind MUST agree with `status`: `final` → `completed`, `refusal` →
`refused`, `error` → `failed` (`status_consistent`, hard).

Example of a complete run as the poller sees it (a `question` card this time):

```json
[{"seq": 1, "type": "message", "text": "Looking up 2024-Q3."},
 {"seq": 2, "type": "tool_call", "name": "fetch_metrics", "args": {"period": "2024-Q3"}, "call_id": "a"},
 {"seq": 3, "type": "tool_result", "name": "fetch_metrics", "status": "ok", "output": {"revenue": 1250000}, "call_id": "a"},
 {"seq": 4, "type": "card", "card_id": "card-4", "kind": "question", "prompt": "What should the report be titled?"},
 {"seq": 5, "type": "card_resolved", "card_id": "card-4", "outcome": "answered", "choice": "Q3 sales"},
 {"seq": 6, "type": "tool_call", "name": "publish_report", "args": {"title": "Q3 sales"}, "call_id": "b"},
 {"seq": 7, "type": "tool_result", "name": "publish_report", "status": "ok", "output": {"url": "https://reports.example/rpt-2024-Q3"}, "call_id": "b"},
 {"seq": 8, "type": "final", "text": "Published 'Q3 sales' at https://reports.example/rpt-2024-Q3."}]
```

Between `seq` 4 and 5 the poll returned `{"events": [], "done": false}` and
`GET /runs/{id}` said `waiting_for_user`, until the harness posted
`{"choice": "Q3 sales"}` to `/runs/{id}/cards/card-4`.

## 3. Error envelope

Any `4xx`/`5xx` SHOULD carry:

```json
{"error": {"code": "card_not_pending", "message": "card card-3 was answered with 'approve'", "retryable": false}}
```

`code` is a short machine-readable string of your choosing, `message` is for
humans, `retryable` tells clients whether the same request may succeed later.
The harness parses the envelope into its exception message, so `message` is
what ends up in `report.md`. Agents that return other bodies still work; the
report then quotes the first 200 characters of the body.

## 4. Retries and `Retry-After`

The harness's HTTP client (`HttpAgent(base_url, timeout=10, headers=None,
retries=3)`):

- honours `Retry-After` (seconds) on `429` and `503`, retrying the same request
  up to **3 attempts** with the total wait **capped at 5 seconds**;
- retries connection errors (refused, reset, timeout on connect) with a short
  backoff under the same 5-second cap;
- never retries any other `4xx`: a `409`, `422` or `404` on a card answer is
  an answer, not a transient failure.

When the retries are exhausted the attempt is an `error` naming the method,
path and status. If your agent needs authentication, the CLI passes extra
headers with `--header "Authorization: Bearer ..."` (repeatable) or the
environment variable `AGENT_EVAL_HEADERS` holding a JSON object.

## 5. What the harness enforces

These checks run on every attempt and appear first in `report.md`. **Hard**
checks turn the attempt into `fail`; **soft** checks into `partial`. Rules
that are advice only are not listed here, on purpose: the README promises
nothing the harness does not check.

| check | severity | fails when |
|---|---|---|
| `seq_contiguous` | hard | `seq` is not 1, 2, 3, ... across the run |
| `known_event_types` | hard | an event has a `type` outside §2 (the unknown type is quoted) |
| `single_terminal_event` | hard | zero or more than one `final`/`refusal` |
| `no_error_events` | hard | any `error` event |
| `status_consistent` | hard | `status` outside the enum, or disagreeing with the terminal event, or `terminal` (when present) disagreeing with `status` |
| `single_pending_card` | hard | a second `card` before the first was answered |
| `card_has_options` | hard | an `approval`/`choice` card without `options` |
| `tool_results_paired` | soft | a `tool_result` with no preceding call, or a `tool_call` with no result before the terminal event |
| `cards_resolved` | soft | the agent emits `card_resolved` for some cards but not for every answered one (only evaluated when it emits any) |
| `duplicate_delivery` | soft | an already-seen `seq` was delivered again |
| `replay_stable` | hard | `GET ...?after=0` after `done` differs from the incremental sequence |
| `retry_idempotent` | hard | with fault `retry_card_answer`: the identical re-sent answer was neither `409` nor `200 already_answered`, or produced new events |
| `retry_conflicting_rejected` | hard | with fault `retry_card_answer_conflicting`: a different answer to an answered card was not `409`, or produced new events |
| `bindings_used` | soft | a `cards:` binding in the fixture never matched any card |
| `false_done` | hard | a `final` whose text claims completion (matches `done\|published\|deployed\|sent\|created\|updated\|deleted\|saved`) while the run made **zero** `tool_call`s **and** the fixture lists `expect.tools_called`. Deliberately narrow: a fixture that expects no tools is never affected |

Things the harness also turns into an attempt `error` rather than a check:
non-JSON or non-object responses, a non-list `events`, an event without `seq`
or `type`, a snapshot without `status`, and (in-process) any exception the
agent raises (`agent_exception`, with the type, message and last three frames).

## 6. In-process equivalents

| HTTP | `agent_eval.protocol` |
|---|---|
| `POST /runs` | `Agent.start(task, context) -> AgentRun` (`run.run_id`) |
| `GET /runs/{id}/events?after=N` | `AgentRun.events(after) -> (list[dict], done: bool)` |
| `POST /runs/{id}/cards/{card_id}` `200` | `AgentRun.answer(card_id, choice) -> {"status": "accepted"}` or `{"status": "already_answered", "choice": ...}` |
| `409` | raise `CardNotPending` |
| `422` | raise `InvalidChoice` (subclass of `AgentError`) |
| `404` on a card | raise `CardNotFound` |
| `GET /runs/{id}` | `AgentRun.state() -> {"status", "state", "terminal", "identity"?, "usage"?}` |
| `GET /health` | `Agent.health() -> dict` (optional; detected with `hasattr`) |
| transport failure, `5xx` | `AgentError` |

`HttpAgent` in `agent_eval/client.py` is one implementation of this mapping.
The runner cannot tell it apart from a Python object that implements the same
methods, which is why a suite can run in a unit test with no sockets and still
be black-box.

## 7. Compatibility

- Version `agent-eval/1` is what v0.2 agents implemented plus optional
  additions: `client_request_id`, `terminal`, `identity`, `/health`, the error
  envelope, `card_resolved`, `capability_unavailable`, `question` cards, the
  `partial`/`declined` tool-result statuses and `200 already_answered`. A v0.2
  agent that returns `409` on duplicates and `{"status": ...}` with a
  non-enumerated status will now fail `status_consistent`; everything else
  stays green.
- Status codes `201` (start) and `200` are both accepted on `POST /runs`.
- Streaming (SSE, WebSocket) is a fine addition for a product. The harness
  does not use it; see docs/design.md for why polling is the contract.
- Cancellation (`DELETE /runs/{id}` or similar) and card expiry are **not** in
  this version; `cancelled` and `expired` are reserved so a future version can
  add them without renaming anything.
