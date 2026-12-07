/**
 * `InMemoryAgent`: the run registry, `start` (idempotent by `client_request_id`) and `health`.
 *
 * Wraps a `(task, context) => InMemoryRun` factory. A subclass constructor with the
 * signature `(task, context)` is one: `new InMemoryAgent((t, c) => new MyRun(t, c))`.
 */

import { createHash } from 'node:crypto';
import { IdempotencyConflict } from './errors.js';
import {
  type Agent,
  type HealthReply,
  type Identity,
  type JsonObject,
  type StartOptions,
  PROTOCOL_VERSION,
} from './protocol.js';
import type { InMemoryRun } from './run.js';

export type RunFactory<R extends InMemoryRun> = (task: string, context: JsonObject) => R;

export interface InMemoryAgentOptions {
  /** Copied onto every run; reported from `/health` and `GET /runs/{id}`. */
  identity?: Identity | undefined;
}

/** sha256 of the canonical JSON of `{task, context}` (keys sorted), to detect a reused id with a different body. */
export function bodyDigest(task: string, context: JsonObject): string {
  return createHash('sha256').update(canonicalJson({ task, context })).digest('hex');
}

function canonicalJson(value: unknown): string {
  if (Array.isArray(value)) {
    return `[${value.map(canonicalJson).join(',')}]`;
  }
  if (value !== null && typeof value === 'object') {
    const entries = Object.entries(value as Record<string, unknown>)
      .filter(([, v]) => v !== undefined)
      .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
      .map(([k, v]) => `${JSON.stringify(k)}:${canonicalJson(v)}`);
    return `{${entries.join(',')}}`;
  }
  return JSON.stringify(value) ?? 'null';
}

export class InMemoryAgent<R extends InMemoryRun = InMemoryRun> implements Agent<R> {
  readonly identity: Identity;
  readonly runs = new Map<string, R>();
  private readonly factory: RunFactory<R>;
  private readonly requests = new Map<string, { digest: string; runId: string }>();

  constructor(factory: RunFactory<R>, options: InMemoryAgentOptions = {}) {
    this.factory = factory;
    this.identity = { ...(options.identity ?? {}) };
  }

  /** Start a run (idempotent by `clientRequestId`) and launch it. */
  start(task: string, context: JsonObject, options: StartOptions = {}): R {
    const requestId = options.clientRequestId;
    const digest = bodyDigest(task, context);
    if (requestId !== undefined) {
      const known = this.requests.get(requestId);
      if (known !== undefined) {
        if (known.digest !== digest) {
          throw new IdempotencyConflict(
            `client_request_id '${requestId}' was already used with a different body`,
          );
        }
        const existing = this.runs.get(known.runId);
        if (existing !== undefined) {
          return existing;
        }
      }
    }
    const run = this.factory(task, context);
    run.identity = { ...this.identity };
    this.runs.set(run.runId, run);
    if (requestId !== undefined) {
      this.requests.set(requestId, { digest, runId: run.runId });
    }
    void run.launch();
    return run;
  }

  /** The run with this id, or undefined. */
  get(runId: string): R | undefined {
    return this.runs.get(runId);
  }

  /** The `/health` body: ok, protocol version and identity when set. */
  health(): HealthReply {
    const body: HealthReply = { ok: true, protocol: PROTOCOL_VERSION };
    if (Object.keys(this.identity).length > 0) {
      body.identity = { ...this.identity };
    }
    return body;
  }
}
