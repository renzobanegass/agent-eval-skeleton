/**
 * `node dist/src/server.js --port 8781`: the Vercel AI SDK example behind the four endpoints.
 *
 * Model selection is by environment only (`VERCEL_AI_MODEL`, see `modelFromEnv`); with it unset
 * the scripted model answers, so `agent-eval doctor` and the shipped suite run offline.
 */

import { serveHttp, type AgentHttpServer } from '@agent-eval/adapter-kit';
import { makeAgent, modelFromEnv } from './agent.js';

export interface ServerOptions {
  host?: string | undefined;
  port?: number | undefined;
  /** Overrides `VERCEL_AI_MODEL`; `'scripted'` or unset is the scripted model. */
  model?: string | undefined;
}

export async function makeServer(options: ServerOptions = {}): Promise<AgentHttpServer> {
  const choice = await modelFromEnv(options.model ?? process.env['VERCEL_AI_MODEL']);
  return serveHttp(makeAgent(choice), {
    host: options.host ?? '127.0.0.1',
    port: options.port ?? 8781,
  });
}

function argValue(flag: string): string | undefined {
  const index = process.argv.indexOf(flag);
  return index >= 0 ? process.argv[index + 1] : undefined;
}

async function main(): Promise<void> {
  const server = await makeServer({
    host: argValue('--host'),
    port: Number.parseInt(argValue('--port') ?? process.env['PORT'] ?? '8781', 10),
    model: argValue('--model'),
  });
  process.stdout.write(`agent-eval Vercel AI example listening on ${server.url}\n`);
  const stop = (): void => {
    void server.close().finally(() => process.exit(0));
  };
  process.on('SIGINT', stop);
  process.on('SIGTERM', stop);
}

if (
  process.argv[1] !== undefined &&
  import.meta.url === new URL(`file://${process.argv[1]}`).href
) {
  main().catch((error: unknown) => {
    process.stderr.write(`${String(error)}\n`);
    process.exit(1);
  });
}
