# @agent-eval/adapter-kit

The agent side of the [agent-eval HTTP contract](../../../../docs/http-contract.md) for
Node: an in-memory run with `emit` / `ask`, an agent registry with `client_request_id`
idempotency, and a `node:http` router for the four endpoints plus `/health`. Zero runtime
dependencies, TypeScript strict, Node >= 20. It is the Python `agent_eval.adapters` kit
with the same guarantees, one async task per run instead of one thread.

Not published to npm yet: use it from this workspace (`npm ci && npm run build` in
`adapters/typescript/`, then `import ... from '@agent-eval/adapter-kit'` inside a workspace
package), or copy `src/` (five files) into your project.

## In 30 lines

```ts
import { InMemoryAgent, InMemoryRun, serveHttp } from '@agent-eval/adapter-kit';

class MyRun extends InMemoryRun {
  async run(): Promise<void> {
    const messages = [{ role: 'user', content: this.task }];
    for (let step = 0; step < 12; step += 1) {
      const reply = await callModel(messages); // your model call
      if (reply.toolCalls.length === 0) {
        this.emit('final', { text: reply.text });
        return;
      }
      for (const call of reply.toolCalls) {
        if (call.name === 'publish_report') {
          const answer = await this.ask('approval', `Publish ${call.args.report_id}?`, [
            'approve',
            'reject',
          ]);
          if (answer !== 'approve') {
            this.emit('final', { text: 'Not published.' });
            return;
          }
        }
        this.emit('tool_call', { name: call.name, args: call.args, call_id: call.id });
        const { status, output } = await runTool(call); // 'ok' | 'unavailable' | 'error', payload
        this.emit('tool_result', { name: call.name, status, output, call_id: call.id });
        this.publicState['tool_calls'] = Number(this.publicState['tool_calls'] ?? 0) + 1;
        messages.push(toolMessage(call, output));
      }
    }
    this.emit('error', { message: 'no answer after 12 steps' });
  }
}

const agent = new InMemoryAgent((task, context) => new MyRun(task, context), {
  identity: { name: 'my-agent', version: '1.0' },
});
const server = await serveHttp(agent, { host: '127.0.0.1', port: 8765 });
console.log(server.url);
```

Then, from the repository root with the Python package installed:

```bash
agent-eval doctor --agent-url http://127.0.0.1:8765
agent-eval run --agent-url http://127.0.0.1:8765 --fixtures fixtures/ --report out/my-agent
```

## What the kit enforces

So a subclass cannot get these wrong (each is a `doctor` probe or a contract check):

- `seq` contiguous from 1; `events(after)` returns copies, never the journal, so replay
  from `after=0` is byte-for-byte what the poller saw.
- One pending card at a time (`ask` while a card is pending throws); `approval` / `choice`
  cards must carry options, `question` cards none.
- `answer()` semantics: pending + valid -> `{status: "accepted"}`; identical re-send ->
  `{status: "already_answered", choice}`; a different answer -> `CardNotPending` (409);
  a choice outside the options -> `InvalidChoice` (422), the card stays pending; unknown
  card -> `CardNotFound` (404).
- Closed status enum: `running` -> `waiting_for_user` while a card is pending ->
  `completed` / `refused` / `failed` from the terminal event; `terminal` derived from it;
  `identity` passed through from the agent.
- A `run()` that throws or rejects becomes an `error` event; one that returns without a
  terminal event gets an `error` event too, so the harness never waits on a run that
  silently stopped.
- `start()` idempotent by `client_request_id`: same id and body -> the same run; same id,
  different body -> 422 (`IdempotencyConflict`). The HTTP router enforces this on its own
  too, so any `Agent` behind it gets it.
- The HTTP error envelope `{"error": {"code", "message", "retryable"}}` on every 4xx/5xx,
  `/health` with `protocol: "agent-eval/1"`, and a `Retry-After` 503 test hook.

## API

### `InMemoryRun` (abstract)

`new MyRun(task: string, context: JsonObject, options?: { runId? })`. Implement
`run(): Promise<void> | void`.

| member                                                                                  | meaning                                                                                                                     |
| --------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------- |
| `emit(type, fields = {}) -> seq`                                                        | append an event; `final` / `refusal` set the status, `error` sets `failed`                                                  |
| `ask(kind, prompt, options?) -> Promise<string>`                                        | emit a `card`, mark the run `waiting_for_user`, resolve with the answer once the harness posts it                           |
| `postCard(kind, prompt, options?) -> cardId` / `awaitAnswer(cardId) -> Promise<string>` | the two halves of `ask`, for emitting the card in one callback and collecting the answer in another                         |
| `task`, `context`, `runId`                                                              | the request                                                                                                                 |
| `publicState: JsonObject`                                                               | what `GET /runs/{id}` returns as `state`; assign your own object or fill it as you go                                       |
| `identity: Identity`                                                                    | set by `InMemoryAgent`; appears in `state()` when non-empty                                                                 |
| `status` (get/set, validated), `done`, `lastSeq`                                        | bookkeeping                                                                                                                 |
| `launch() -> Promise<void>`                                                             | start `run()` as a detached task (called by `InMemoryAgent.start`); the promise settles when the run ends and never rejects |
| `waitUntilDone()`                                                                       | for tests and graceful shutdown                                                                                             |
| `events(after)`, `answer(cardId, choice)`, `state()`                                    | the `AgentRun` interface the router drives                                                                                  |

`defineRun(async (run) => { ... })` builds a run class from a function when a subclass is
more than you want.

### `InMemoryAgent`

`new InMemoryAgent((task, context) => new MyRun(task, context), { identity? })`.
`start(task, context, { clientRequestId? }) -> MyRun` (launches the run), `get(runId)`,
`health()`, `runs: Map`, `identity`.

### `serveHttp(agent | () => agent, { host?, port?, identity?, log? }) -> Promise<AgentHttpServer>`

Resolves once listening. `port: 0` picks a free port. The `AgentHttpServer` has `url`,
`port`, `server` (the `node:http` server), `runs`, `close()`, and `overload(n, retryAfterSeconds)`
(the next `n` requests answer 503 with `Retry-After`). `identity` is reported from
`/health` and `GET /runs/{id}` when the agent reports none. `AGENT_EVAL_HTTP_LOG=1` (or
`log: true`) prints one line per request to stderr.

Routes: `POST /runs` (201 new, 200 idempotent repeat, 400 bad body, 422 reused id with a
different body), `GET /runs/{id}` (404 unknown), `GET /runs/{id}/events?after=N` (400 bad
`after`), `POST /runs/{id}/cards/{card_id}` (200 accepted / already_answered, 404 unknown
card or run, 409 different answer, 422 invalid choice, 400 missing `choice`), `GET /health`.
Any other path is a 404 envelope; an agent that throws is a 500 envelope (`agent_exception`).

### Errors and protocol constants

`AgentError(message, { status?, code?, retryable? })`, `CardNotFound` (404), `CardNotPending`
(409), `InvalidChoice` (422), `IdempotencyConflict` (422), `RunNotFound` (404).
`EVENT_TYPES`, `CARD_KINDS`, `TOOL_RESULT_STATUSES`, `RUN_STATUSES`, `TERMINAL_STATUSES`,
`STATUS_FOR_TERMINAL`, `PROTOCOL_VERSION`, and the types `AgentEvent`, `RunSnapshot`,
`AnswerReply`, `EventsReply`, `Agent`, `AgentRun`, `Identity`, `JsonObject`.

## The echo example

`examples/echo.ts` (built to `dist/examples/echo.js`) is the kit's reference server: the
healthy path of the Python toy agent (`examples/toy_agent`) ported line for line, scripted,
no model. `node dist/examples/echo.js --port 8780` (also `PORT`, `--host`;
`ECHO_MISSING_CAPABILITY=publish` makes it emit `capability_unavailable`).

Measured on 2026-12-06 (Node 26.13; repeated in CI by `tests/test_typescript_kit.py` and
`.github/workflows/typescript-kit.yml`): `agent-eval doctor` 16/16 `ok`;
`agent-eval run --suite suites/default.yaml --no-llm-judge` 12/12 pass.

## Tests

`npx vitest run` from `adapters/typescript/` (the kit's tests are
`packages/adapter-kit/test/*.test.ts`: the run semantics in-process and the router over
real sockets with Node's `fetch`).
