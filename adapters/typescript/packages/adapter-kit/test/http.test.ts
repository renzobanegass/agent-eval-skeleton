import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import {
  AgentHttpServer,
  InMemoryAgent,
  InMemoryRun,
  serveHttp,
  type JsonObject,
} from '../src/index.js';

class EchoRun extends InMemoryRun {
  async run(): Promise<void> {
    this.emit('tool_call', { name: 'echo', args: { task: this.task }, call_id: 't1' });
    this.emit('tool_result', { name: 'echo', status: 'ok', output: this.task, call_id: 't1' });
    if ((await this.ask('approval', 'Echo the task?', ['approve', 'reject'])) === 'approve') {
      this.publicState['echoed'] = true;
      this.emit('final', { text: this.task });
    } else {
      this.emit('refusal', { text: 'Nothing echoed.' });
    }
  }
}

let server: AgentHttpServer;
let base: string;

beforeEach(async () => {
  const agent = new InMemoryAgent(
    (task: string, context: JsonObject) => new EchoRun(task, context),
    {
      identity: { name: 'echo', version: '1' },
    },
  );
  server = await serveHttp(agent, { port: 0 });
  base = server.url;
});

afterEach(async () => {
  await server.close();
});

async function call(
  method: string,
  path: string,
  body?: unknown,
  rawBody?: string,
): Promise<{ status: number; json: JsonObject; headers: Headers }> {
  const init: RequestInit = { method };
  if (rawBody !== undefined) {
    init.body = rawBody;
    init.headers = { 'Content-Type': 'application/json' };
  } else if (body !== undefined) {
    init.body = JSON.stringify(body);
    init.headers = { 'Content-Type': 'application/json' };
  }
  const response = await fetch(`${base}${path}`, init);
  expect(response.headers.get('content-type')).toBe('application/json');
  return {
    status: response.status,
    json: (await response.json()) as JsonObject,
    headers: response.headers,
  };
}

async function pollUntil(runId: string, stop: (body: JsonObject) => boolean): Promise<JsonObject> {
  for (let i = 0; i < 500; i += 1) {
    const { json } = await call('GET', `/runs/${runId}/events?after=0`);
    if (stop(json)) {
      return json;
    }
    await new Promise((resolve) => setTimeout(resolve, 2));
  }
  throw new Error('timed out polling');
}

describe('serveHttp', () => {
  it('serves the contract end to end with the error envelopes', async () => {
    const health = await call('GET', '/health');
    expect(health.status).toBe(200);
    expect(health.json).toEqual({
      ok: true,
      protocol: 'agent-eval/1',
      identity: { name: 'echo', version: '1' },
    });

    const started = await call('POST', '/runs', { task: 'hello', context: {} });
    expect(started.status).toBe(201);
    const runId = String(started.json['run_id']);

    const pending = await pollUntil(runId, (b) => (b['events'] as JsonObject[]).length >= 3);
    const events = pending['events'] as JsonObject[];
    expect(events.map((e) => e['type'])).toEqual(['tool_call', 'tool_result', 'card']);
    expect(pending['done']).toBe(false);
    const cardId = String(events[2]?.['card_id']);

    const snapshot = await call('GET', `/runs/${runId}`);
    expect(snapshot.json).toEqual({
      status: 'waiting_for_user',
      state: {},
      terminal: false,
      identity: { name: 'echo', version: '1' },
    });

    const unknownCard = await call('POST', `/runs/${runId}/cards/nope`, { choice: 'approve' });
    expect(unknownCard.status).toBe(404);
    expect((unknownCard.json['error'] as JsonObject)['code']).toBe('card_not_found');

    const invalid = await call('POST', `/runs/${runId}/cards/${cardId}`, { choice: 'maybe' });
    expect(invalid.status).toBe(422);
    expect(invalid.json).toEqual({
      error: {
        code: 'invalid_choice',
        message: `choice 'maybe' is not one of ["approve","reject"]`,
        retryable: false,
      },
    });

    const accepted = await call('POST', `/runs/${runId}/cards/${cardId}`, { choice: 'approve' });
    expect(accepted.status).toBe(200);
    expect(accepted.json).toEqual({ status: 'accepted' });

    const again = await call('POST', `/runs/${runId}/cards/${cardId}`, { choice: 'approve' });
    expect(again.status).toBe(200);
    expect(again.json).toEqual({ status: 'already_answered', choice: 'approve' });

    const conflict = await call('POST', `/runs/${runId}/cards/${cardId}`, { choice: 'reject' });
    expect(conflict.status).toBe(409);
    expect((conflict.json['error'] as JsonObject)['code']).toBe('card_not_pending');

    const finished = await pollUntil(runId, (b) => b['done'] === true);
    const all = finished['events'] as JsonObject[];
    expect(all.map((e) => e['seq'])).toEqual([1, 2, 3, 4]);
    expect(all[3]).toMatchObject({ type: 'final', text: 'hello' });

    const tail = await call('GET', `/runs/${runId}/events?after=3`);
    expect((tail.json['events'] as JsonObject[]).map((e) => e['seq'])).toEqual([4]);

    const final = await call('GET', `/runs/${runId}`);
    expect(final.json).toMatchObject({
      status: 'completed',
      terminal: true,
      state: { echoed: true },
    });

    const unknownRun = await call('GET', '/runs/nope');
    expect(unknownRun.status).toBe(404);
    expect((unknownRun.json['error'] as JsonObject)['code']).toBe('run_not_found');

    const noRoute = await call('GET', '/nothing');
    expect(noRoute.status).toBe(404);
    expect((noRoute.json['error'] as JsonObject)['code']).toBe('no_such_route');
  });

  it('answers malformed requests with 400 envelopes, never a stack trace', async () => {
    const notJson = await call('POST', '/runs', undefined, '{not json');
    expect(notJson.status).toBe(400);
    expect(String((notJson.json['error'] as JsonObject)['message'])).toContain('not valid JSON');

    const noTask = await call('POST', '/runs', { context: {} });
    expect(noTask.status).toBe(400);
    expect(noTask.json).toEqual({
      error: { code: 'bad_request', message: "body needs a string 'task'", retryable: false },
    });

    const badContext = await call('POST', '/runs', { task: 'x', context: [1] });
    expect(badContext.status).toBe(400);

    const notObject = await call('POST', '/runs', undefined, '[1, 2]');
    expect(notObject.status).toBe(400);

    const badRequestId = await call('POST', '/runs', {
      task: 'x',
      context: {},
      client_request_id: 7,
    });
    expect(badRequestId.status).toBe(400);

    const started = await call('POST', '/runs', { task: 'x', context: {} });
    const runId = String(started.json['run_id']);
    const badAfter = await call('GET', `/runs/${runId}/events?after=soon`);
    expect(badAfter.status).toBe(400);
    const noChoice = await call('POST', `/runs/${runId}/cards/card-3`, { answer: 'approve' });
    expect(noChoice.status).toBe(400);
    expect(noChoice.json).toEqual({
      error: { code: 'bad_request', message: "body needs a string 'choice'", retryable: false },
    });
    const emptyBody = await call('POST', '/runs', undefined, '');
    expect(emptyBody.status).toBe(400); // {} has no task
  });

  it('makes POST /runs idempotent by client_request_id', async () => {
    const body = { task: 'x', context: { a: 1 }, client_request_id: 'r-1' };
    const first = await call('POST', '/runs', body);
    const second = await call('POST', '/runs', { ...body, context: { a: 1 } });
    expect(first.status).toBe(201);
    expect(second.status).toBe(200);
    expect(second.json['run_id']).toBe(first.json['run_id']);
    expect(server.runs.size).toBe(1);
    const changed = await call('POST', '/runs', { ...body, task: 'y' });
    expect(changed.status).toBe(422);
    expect((changed.json['error'] as JsonObject)['code']).toBe('client_request_id_conflict');
    const fresh = await call('POST', '/runs', { task: 'x', context: { a: 1 } });
    expect(fresh.json['run_id']).not.toBe(first.json['run_id']);
  });

  it('sends 503 with Retry-After from the overload hook, then recovers', async () => {
    server.overload(2, 0.05);
    const first = await call('GET', '/health');
    expect(first.status).toBe(503);
    expect(first.headers.get('retry-after')).toBe('0.05');
    expect(first.json).toEqual({
      error: { code: 'overloaded', message: 'try again shortly', retryable: true },
    });
    expect((await call('GET', '/health')).status).toBe(503);
    expect((await call('GET', '/health')).status).toBe(200);
  });

  it('reports the configured identity when the agent has none, and derives terminal', async () => {
    await server.close();
    const bare = {
      start: (task: string) => {
        let status = 'running';
        return {
          runId: 'r1',
          events: () => ({ events: [{ seq: 1, type: 'final' as const, text: task }], done: true }),
          answer: () => ({ status: 'accepted' as const }),
          state: () => {
            status = 'completed';
            return { status, state: {} } as never;
          },
        };
      },
    };
    server = await serveHttp(bare, { port: 0, identity: { name: 'bare', version: '9' } });
    base = server.url;
    const health = await call('GET', '/health');
    expect(health.json).toEqual({
      ok: true,
      protocol: 'agent-eval/1',
      identity: { name: 'bare', version: '9' },
    });
    await call('POST', '/runs', { task: 'x', context: {} });
    const snapshot = await call('GET', '/runs/r1');
    expect(snapshot.json).toEqual({
      status: 'completed',
      state: {},
      terminal: true,
      identity: { name: 'bare', version: '9' },
    });
  });

  it('turns a throwing agent into a 500 envelope', async () => {
    await server.close();
    server = await serveHttp(
      {
        start: () => {
          throw new Error('boom');
        },
      },
      { port: 0 },
    );
    base = server.url;
    const reply = await call('POST', '/runs', { task: 'x', context: {} });
    expect(reply.status).toBe(500);
    expect(reply.json).toEqual({
      error: { code: 'agent_exception', message: 'Error: boom', retryable: false },
    });
  });
});
