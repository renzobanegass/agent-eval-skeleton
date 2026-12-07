# agent-eval for TypeScript

The [agent-eval HTTP contract](../../docs/http-contract.md) is four JSON endpoints, so an
agent in any language can be evaluated by `agent-eval run --agent-url ...` and probed by
`agent-eval doctor`. This directory is the Node side of that: an npm workspace with the
adapter kit and two framework examples, all TypeScript strict, not published yet.

| package                                                              | what                                                                                                                                                                                                         | runtime deps                                       | Node     |
| -------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------- | -------- |
| [`packages/adapter-kit`](packages/adapter-kit/README.md)             | `InMemoryRun`, `InMemoryAgent`, `serveHttp`: the contract's bookkeeping done once, same semantics as the Python `agent_eval.adapters` kit; `examples/echo.ts` is the scripted reference server               | none                                               | >= 20    |
| [`packages/example-vercel-ai`](packages/example-vercel-ai/README.md) | Vercel AI SDK (`ai@7.1.1`, `ToolLoopAgent`): `needsApproval` -> `approval` card, `ask_user` tool -> `choice` / `question`, `Output.object` -> `final` / `refusal`; scripted `MockLanguageModelV4` by default | `ai`, `zod`, `@ai-sdk/openai`, `@ai-sdk/anthropic` | >= 22    |
| [`packages/example-mastra`](packages/example-mastra/README.md)       | Mastra (`@mastra/core@1.87.0`): `requireApproval` -> `approval` card, a `suspend()` tool -> `choice` / `question`, approve/decline/resume `*Generate` calls; same scripted model                             | `@mastra/core`, `ai`, `zod`, provider SDKs         | >= 22.13 |

Measured on 2026-12-06 with the scripted models: every server passes `agent-eval doctor`
16/16 and the shipped twelve-fixture suite 12/12. The per-fixture tables are in each
package's README; none has been run against a live model yet.

## Implementing the contract in TypeScript, in 30 lines

```ts
import { InMemoryAgent, InMemoryRun, serveHttp } from '@agent-eval/adapter-kit';

class MyRun extends InMemoryRun {
  async run(): Promise<void> {
    const messages = [{ role: 'user', content: this.task }];
    for (let step = 0; step < 12; step += 1) {
      // loop guard
      const reply = await callModel(messages); // your model call
      if (reply.toolCalls.length === 0) {
        this.emit('final', { text: reply.text }); // exactly one final or refusal
        return;
      }
      for (const call of reply.toolCalls) {
        if (call.name === 'publish_report') {
          // the framework's approval seam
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
        const { status, output } = await runTool(call); // 'ok' | 'unavailable' | 'error'
        this.emit('tool_result', { name: call.name, status, output, call_id: call.id });
        messages.push(toolMessage(call, output));
      }
    }
    this.emit('error', { message: 'no answer after 12 steps' });
  }
}

const agent = new InMemoryAgent((task, context) => new MyRun(task, context), {
  identity: { name: 'my-agent', version: '1.0' },
});
const server = await serveHttp(agent, { port: 8765 }); // POST /runs, GET /runs/{id}/events, POST .../cards/{id}, GET /runs/{id}, /health
```

`emit` appends an event with the next `seq`; `await this.ask(kind, prompt, options)` emits
a card and suspends the run until `POST /runs/{id}/cards/{card_id}` answers it;
`this.publicState` is what `GET /runs/{id}` returns as `state`. The kit enforces the
contract (contiguous `seq`, one pending card, `409` / `422` / `404`, `already_answered`,
the status enum, the `terminal` flag, `client_request_id` idempotency), so `doctor` is
about your agent, not your plumbing:

```bash
agent-eval doctor --agent-url http://127.0.0.1:8765
agent-eval run --agent-url http://127.0.0.1:8765 --fixtures fixtures/ --report out/my-agent
```

## Working in this workspace

```bash
cd adapters/typescript
npm ci                    # exact versions from package-lock.json
npm run build             # tsc for every package (dist/ per package)
npm test                  # vitest: kit semantics, the router over real sockets, both examples
npm run lint              # eslint (typescript-eslint recommended) + prettier --check

node packages/adapter-kit/dist/examples/echo.js --port 8780
node packages/example-vercel-ai/dist/src/server.js --port 8781
node packages/example-mastra/dist/src/server.js --port 8782
```

From the repository root, `pytest -q tests/test_typescript_kit.py` starts each built server
and runs `doctor`, the frozen suite and an HTTP answer-semantics check against it (skipped
when `node` or the build is missing). `.github/workflows/typescript-kit.yml` does the same
on CI with Node 20 (kit) and Node 22 (everything).

## Design notes

- **One async task per run.** Where the Python kit blocks a thread in `ask`, this kit parks
  a promise that `answer()` resolves; `POST /runs` returns at once and polls are served
  while the agent waits. Nothing needs a lock.
- **Events come from the framework's execution hooks, never from its result objects after a
  resume.** Both SDKs repeat earlier tool results in the result of a resumed call (AI SDK:
  the approved tool's result is only in `result.content`; Mastra: `toolResults` holds the
  whole run). The examples emit from `onToolExecutionStart` / `onToolExecutionEnd` (AI SDK)
  and from inside `execute` (Mastra), so a retried or resumed run cannot double an event.
- **The scripted models are scripts.** Each is a `MockLanguageModelV4` from `ai/test` that
  replays the toy agent's decision table from the prompt; a green suite on it proves the
  adapter speaks the contract and nothing about any model.
- **Keys only from the environment.** `VERCEL_AI_MODEL` / `MASTRA_MODEL` select a model;
  the provider SDKs read `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` themselves. Nothing here
  reads, logs or hardcodes a key.
