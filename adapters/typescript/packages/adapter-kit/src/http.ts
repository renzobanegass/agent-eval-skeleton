/**
 * `serveHttp`: the four endpoints (plus `/health`) over any `Agent`, on `node:http` only.
 *
 *     POST /runs                          -> agent.start(task, context)
 *     GET  /runs/{id}                     -> run.state()  (+ `terminal` and `identity` filled in)
 *     GET  /runs/{id}/events?after=N      -> run.events(after)
 *     POST /runs/{id}/cards/{card_id}     -> run.answer(card_id, choice)
 *     GET  /health                        -> agent.health() if it has one, else a constant
 *
 * Every error is one envelope `{"error": {"code", "message", "retryable"}}`: 400 malformed
 * request or JSON, 404 unknown route / run / card, 409 card not pending, 422 invalid choice
 * or a `client_request_id` reused with a different body, 500 the agent threw, 503
 * overloaded (the `overload()` test hook, with a `Retry-After` header). `client_request_id`
 * on `POST /runs` is honoured here, so the agent behind the router does not need to.
 */

import { createServer, type IncomingMessage, type Server, type ServerResponse } from 'node:http';
import type { AddressInfo } from 'node:net';
import { bodyDigest } from './agent.js';
import {
  AgentError,
  CardNotFound,
  CardNotPending,
  InvalidChoice,
  RunNotFound,
  describeError,
} from './errors.js';
import {
  type Agent,
  type AgentRun,
  type Identity,
  type JsonObject,
  PROTOCOL_VERSION,
  isTerminalStatus,
} from './protocol.js';

const RUN_PATH = /^\/runs\/([^/]+)$/;
const EVENTS_PATH = /^\/runs\/([^/]+)\/events$/;
const CARD_PATH = /^\/runs\/([^/]+)\/cards\/([^/]+)$/;

export interface ErrorEnvelope {
  error: { code: string; message: string; retryable: boolean };
}

/** The error body every failing response carries. */
export function envelope(code: string, message: string, retryable = false): ErrorEnvelope {
  return { error: { code, message, retryable } };
}

class BadRequest extends Error {}

interface Reply {
  status: number;
  body: unknown;
  headers?: Record<string, string>;
}

export interface ServeHttpOptions {
  /** Defaults to 127.0.0.1. */
  host?: string | undefined;
  /** Defaults to 8765; 0 picks a free port (read `.url`). */
  port?: number | undefined;
  /** Reported from `/health` and `GET /runs/{id}` when the agent does not report one itself. */
  identity?: Identity | undefined;
  /** Log one line per request to stderr (also `AGENT_EVAL_HTTP_LOG=1`). */
  log?: boolean | undefined;
}

/** The server `serveHttp` returns: the agent, the run registry, the test hooks, and `close()`. */
export class AgentHttpServer {
  readonly agent: Agent;
  readonly identity: Identity;
  readonly server: Server;
  readonly runs = new Map<string, AgentRun>();
  private readonly requestIds = new Map<string, { digest: string; runId: string }>();
  private readonly log: boolean;
  private overloadLeft = 0;
  private retryAfter = 0;

  constructor(agent: Agent, options: ServeHttpOptions = {}) {
    this.agent = agent;
    this.identity = { ...(options.identity ?? {}) };
    this.log = options.log ?? Boolean(process.env['AGENT_EVAL_HTTP_LOG']);
    this.server = createServer((req, res) => {
      void this.handle(req, res);
    });
  }

  /** Bind and start listening; resolves when the port is open. */
  listen(host = '127.0.0.1', port = 8765): Promise<this> {
    return new Promise((resolve, reject) => {
      this.server.once('error', reject);
      this.server.listen(port, host, () => {
        this.server.off('error', reject);
        resolve(this);
      });
    });
  }

  /** `http://host:port` once listening (useful with `port: 0`). */
  get url(): string {
    const address = this.server.address();
    if (address === null || typeof address === 'string') {
      throw new Error('server is not listening on a TCP port');
    }
    const { address: host, port, family } = address as AddressInfo;
    return `http://${family === 'IPv6' ? `[${host}]` : host}:${port}`;
  }

  get port(): number {
    const address = this.server.address();
    if (address === null || typeof address === 'string') {
      throw new Error('server is not listening on a TCP port');
    }
    return (address as AddressInfo).port;
  }

  /** Stop accepting connections and close the open ones. */
  close(): Promise<void> {
    return new Promise((resolve, reject) => {
      this.server.closeAllConnections?.();
      this.server.close((error) => (error ? reject(error) : resolve()));
    });
  }

  /** Test hook: answer the next `requests` requests with 503 and `Retry-After: <seconds>`. */
  overload(requests: number, retryAfterSeconds = 0.1): void {
    this.overloadLeft = requests;
    this.retryAfter = retryAfterSeconds;
  }

  private takeOverload(): number | undefined {
    if (this.overloadLeft <= 0) {
      return undefined;
    }
    this.overloadLeft -= 1;
    return this.retryAfter;
  }

  // -- dispatch -----------------------------------------------------------------------

  private async handle(req: IncomingMessage, res: ServerResponse): Promise<void> {
    const method = req.method ?? 'GET';
    const url = new URL(req.url ?? '/', 'http://localhost');
    let reply: Reply;
    const retryAfter = this.takeOverload();
    if (retryAfter !== undefined) {
      reply = {
        status: 503,
        body: envelope('overloaded', 'try again shortly', true),
        headers: { 'Retry-After': String(retryAfter) },
      };
    } else {
      try {
        reply = await this.route(method, url.pathname, url.searchParams, req);
      } catch (error) {
        reply = this.replyForError(error);
      }
    }
    if (this.log) {
      process.stderr.write(`${method} ${url.pathname}${url.search} -> ${reply.status}\n`);
    }
    this.send(res, reply);
  }

  private replyForError(error: unknown): Reply {
    if (error instanceof BadRequest) {
      return { status: 400, body: envelope('bad_request', error.message) };
    }
    if (
      error instanceof CardNotFound ||
      error instanceof CardNotPending ||
      error instanceof InvalidChoice
    ) {
      return { status: error.status ?? 500, body: envelope(error.code, error.message) };
    }
    if (error instanceof AgentError) {
      return {
        status: error.status ?? 500,
        body: envelope(error.code, error.message, error.retryable),
      };
    }
    return { status: 500, body: envelope('agent_exception', describeError(error)) };
  }

  private async route(
    method: string,
    path: string,
    query: URLSearchParams,
    req: IncomingMessage,
  ): Promise<Reply> {
    let match: RegExpExecArray | null;
    if (method === 'GET' && path === '/health') {
      return this.health();
    }
    if (method === 'POST' && path === '/runs') {
      return this.start(await readJsonBody(req));
    }
    if (method === 'GET' && (match = RUN_PATH.exec(path)) !== null) {
      return { status: 200, body: this.snapshot(this.run(decodeURIComponent(match[1] ?? ''))) };
    }
    if (method === 'GET' && (match = EVENTS_PATH.exec(path)) !== null) {
      return this.events(this.run(decodeURIComponent(match[1] ?? '')), query);
    }
    if (method === 'POST' && (match = CARD_PATH.exec(path)) !== null) {
      const run = this.run(decodeURIComponent(match[1] ?? ''));
      return this.answer(run, decodeURIComponent(match[2] ?? ''), await readJsonBody(req));
    }
    return { status: 404, body: envelope('no_such_route', `${method} ${path}`) };
  }

  // -- endpoints ----------------------------------------------------------------------

  private health(): Reply {
    const body: JsonObject =
      typeof this.agent.health === 'function'
        ? { ...this.agent.health() }
        : { ok: true, protocol: PROTOCOL_VERSION };
    if (Object.keys(this.identity).length > 0 && !body['identity']) {
      body['identity'] = { ...this.identity };
    }
    return { status: 200, body };
  }

  private async start(body: JsonObject): Promise<Reply> {
    const task = body['task'];
    const context = body['context'] ?? {};
    const requestId = body['client_request_id'];
    if (typeof task !== 'string') {
      throw new BadRequest("body needs a string 'task'");
    }
    if (!isPlainObject(context)) {
      throw new BadRequest("'context' must be a JSON object");
    }
    if (requestId !== undefined && requestId !== null && typeof requestId !== 'string') {
      throw new BadRequest("'client_request_id' must be a string");
    }
    const digest = bodyDigest(task, context);
    if (typeof requestId === 'string') {
      const known = this.requestIds.get(requestId);
      if (known !== undefined) {
        if (known.digest !== digest) {
          return {
            status: 422,
            body: envelope(
              'client_request_id_conflict',
              `client_request_id '${requestId}' was already used with a different body`,
            ),
          };
        }
        return { status: 200, body: { run_id: known.runId } };
      }
    }
    const run = await this.agent.start(task, context);
    this.runs.set(run.runId, run);
    if (typeof requestId === 'string') {
      this.requestIds.set(requestId, { digest, runId: run.runId });
    }
    return { status: 201, body: { run_id: run.runId } };
  }

  private snapshot(run: AgentRun): JsonObject {
    const body: JsonObject = { ...run.state() };
    if (body['terminal'] === undefined) {
      const status = body['status'];
      body['terminal'] = typeof status === 'string' && isTerminalStatus(status as never);
    }
    if (Object.keys(this.identity).length > 0 && !body['identity']) {
      body['identity'] = { ...this.identity };
    }
    return body;
  }

  private events(run: AgentRun, query: URLSearchParams): Reply {
    const raw = query.get('after') ?? '0';
    if (!/^-?\d+$/.test(raw)) {
      throw new BadRequest("'after' must be an integer");
    }
    return { status: 200, body: run.events(Number.parseInt(raw, 10)) };
  }

  private answer(run: AgentRun, cardId: string, body: JsonObject): Reply {
    const choice = body['choice'];
    if (typeof choice !== 'string') {
      throw new BadRequest("body needs a string 'choice'");
    }
    return { status: 200, body: run.answer(cardId, choice) };
  }

  // -- plumbing -----------------------------------------------------------------------

  private run(runId: string): AgentRun {
    const run = this.runs.get(runId);
    if (run === undefined) {
      throw new RunNotFound(`unknown run '${runId}'`);
    }
    return run;
  }

  private send(res: ServerResponse, reply: Reply): void {
    const payload = Buffer.from(JSON.stringify(reply.body ?? {}), 'utf8');
    res.writeHead(reply.status, {
      'Content-Type': 'application/json',
      'Content-Length': String(payload.byteLength),
      ...(reply.headers ?? {}),
    });
    res.end(payload);
  }
}

function isPlainObject(value: unknown): value is JsonObject {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

async function readJsonBody(req: IncomingMessage): Promise<JsonObject> {
  const chunks: Buffer[] = [];
  for await (const chunk of req) {
    chunks.push(typeof chunk === 'string' ? Buffer.from(chunk) : (chunk as Buffer));
  }
  const raw = Buffer.concat(chunks).toString('utf8');
  if (raw.trim() === '') {
    return {};
  }
  let body: unknown;
  try {
    body = JSON.parse(raw);
  } catch (error) {
    throw new BadRequest(`body is not valid JSON: ${(error as Error).message}`);
  }
  if (!isPlainObject(body)) {
    throw new BadRequest('body must be a JSON object');
  }
  return body;
}

/**
 * Serve `agent` (or the agent `agentFactory()` returns) on the four endpoints; resolves once
 * listening. `await server.close()` stops it.
 */
export async function serveHttp(
  agentOrFactory: Agent | (() => Agent),
  options: ServeHttpOptions = {},
): Promise<AgentHttpServer> {
  const agent = typeof agentOrFactory === 'function' ? agentOrFactory() : agentOrFactory;
  const server = new AgentHttpServer(agent, options);
  await server.listen(options.host ?? '127.0.0.1', options.port ?? 8765);
  return server;
}
