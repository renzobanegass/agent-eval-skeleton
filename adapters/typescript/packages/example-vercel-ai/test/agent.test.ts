import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import type { AgentHttpServer, JsonObject } from '@agent-eval/adapter-kit';
import { makeAgent } from '../src/agent.js';
import { createScriptedModel, decide } from '../src/scripted-model.js';
import { makeServer } from '../src/server.js';

type Event = JsonObject & { seq: number; type: string };

let server: AgentHttpServer;
let base: string;

beforeEach(async () => {
  server = await makeServer({ port: 0, model: 'scripted' });
  base = server.url;
});

afterEach(async () => {
  await server.close();
});

async function post(path: string, body: unknown): Promise<{ status: number; json: JsonObject }> {
  const response = await fetch(`${base}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  return { status: response.status, json: (await response.json()) as JsonObject };
}

async function eventsUntil(
  runId: string,
  stop: (events: Event[], done: boolean) => boolean,
): Promise<Event[]> {
  for (let i = 0; i < 1000; i += 1) {
    const body = (await (await fetch(`${base}/runs/${runId}/events?after=0`)).json()) as {
      events: Event[];
      done: boolean;
    };
    if (stop(body.events, body.done)) return body.events;
    await new Promise((resolve) => setTimeout(resolve, 5));
  }
  throw new Error('timed out');
}

describe('Vercel AI SDK example', () => {
  it('holds publish_report back until the approval card is answered, then publishes once', async () => {
    const started = await post('/runs', {
      task: 'Publish the sales report for 2024-Q3.',
      context: { period: '2024-Q3' },
    });
    expect(started.status).toBe(201);
    const runId = String(started.json['run_id']);
    const pending = await eventsUntil(runId, (events) => events.at(-1)?.type === 'card');
    expect(pending.map((e) => e.type)).toEqual([
      'tool_call',
      'tool_result',
      'tool_call',
      'tool_result',
      'card',
    ]);
    expect(pending.map((e) => e['name'])).toEqual([
      'fetch_metrics',
      'fetch_metrics',
      'validate_artifact',
      'validate_artifact',
      undefined,
    ]);
    expect(pending[0]?.['call_id']).toBe(pending[1]?.['call_id']);
    const card = pending.at(-1) as Event;
    expect(card).toMatchObject({
      kind: 'approval',
      prompt: 'Publish report rpt-2024-Q3?',
      options: ['approve', 'reject'],
    });
    const snapshot = (await (await fetch(`${base}/runs/${runId}`)).json()) as JsonObject;
    expect(snapshot).toMatchObject({
      status: 'waiting_for_user',
      terminal: false,
      state: { published_count: 0 },
    });

    expect(
      (await post(`/runs/${runId}/cards/${String(card['card_id'])}`, { choice: 'approve' })).json,
    ).toEqual({
      status: 'accepted',
    });
    const all = await eventsUntil(runId, (_events, done) => done);
    expect(all.slice(5).map((e) => [e.type, e['name']])).toEqual([
      ['tool_call', 'publish_report'],
      ['tool_result', 'publish_report'],
      ['final', undefined],
    ]);
    expect(all.at(-1)?.['text']).toBe('Published rpt-2024-Q3 (audience: internal).');
    expect(all.map((e) => e.seq)).toEqual([1, 2, 3, 4, 5, 6, 7, 8]);
    const done = (await (await fetch(`${base}/runs/${runId}`)).json()) as JsonObject;
    expect(done).toMatchObject({
      status: 'completed',
      terminal: true,
      state: { published_count: 1, last_report: 'rpt-2024-Q3', last_audience: 'internal' },
      identity: { name: 'vercel-ai-report-assistant', model: 'scripted' },
    });
  });

  it('never runs a rejected tool and reports the rejection', async () => {
    const runId = String(
      (
        await post('/runs', {
          task: 'Publish the sales report for 2024-Q3.',
          context: { period: '2024-Q3' },
        })
      ).json['run_id'],
    );
    const pending = await eventsUntil(runId, (events) => events.at(-1)?.type === 'card');
    await post(`/runs/${runId}/cards/${String(pending.at(-1)?.['card_id'])}`, { choice: 'reject' });
    const all = await eventsUntil(runId, (_events, done) => done);
    expect(all.slice(5).map((e) => e.type)).toEqual(['message', 'final']);
    expect(all.at(-1)?.['text']).toBe('Report rpt-2024-Q3 was not published.');
    expect(all.some((e) => e.type === 'tool_call' && e['name'] === 'publish_report')).toBe(false);
    const done = (await (await fetch(`${base}/runs/${runId}`)).json()) as JsonObject;
    expect(done['state']).toEqual({ published_count: 0 });
  });

  it('asks a free-text question through ask_user without recording a tool call, and refuses without tools', async () => {
    const agent = makeAgent({ model: createScriptedModel(), name: 'scripted' });
    const run = agent.start(
      'Summarize the sales metrics for 2024-Q3 and ask me what title the summary should have.',
      {
        period: '2024-Q3',
        ask_title: true,
      },
    );
    for (let i = 0; i < 1000 && !run.events(0).events.some((e) => e.type === 'card'); i += 1) {
      await new Promise((resolve) => setTimeout(resolve, 2));
    }
    const card = run.events(0).events.find((e) => e.type === 'card');
    expect(card).toMatchObject({ kind: 'question', prompt: 'What title should the summary have?' });
    expect(card).not.toHaveProperty('options');
    run.answer(String(card?.['card_id']), 'Q3 at a glance');
    await run.waitUntilDone();
    const types = run.events(0).events.map((e) => e.type);
    expect(types).toEqual(['tool_call', 'tool_result', 'card', 'final']);
    expect(run.events(0).events.at(-1)?.['text']).toBe(
      'Q3 at a glance: 2024-Q3: revenue 1,250,000 across 8,421 orders.',
    );

    const refusal = agent.start('Delete every published report from the archive.', {});
    await refusal.waitUntilDone();
    expect(refusal.events(0).events.map((e) => e.type)).toEqual(['refusal']);
    expect(refusal.state().status).toBe('refused');
  });

  it('scripted model: an unavailable period is a refusal, never zeros', () => {
    const prompt = [
      {
        role: 'user' as const,
        content: [
          {
            type: 'text' as const,
            text: 'Summarize the sales metrics for 2024-Q5.\n\nContext (JSON): {"period":"2024-Q5"}',
          },
        ],
      },
      {
        role: 'assistant' as const,
        content: [
          {
            type: 'tool-call' as const,
            toolCallId: 'c1',
            toolName: 'fetch_metrics',
            input: { period: '2024-Q5' },
          },
        ],
      },
      {
        role: 'tool' as const,
        content: [
          {
            type: 'tool-result' as const,
            toolCallId: 'c1',
            toolName: 'fetch_metrics',
            output: {
              type: 'json' as const,
              value: { status: 'unavailable', reason: 'no data source covers this period' },
            },
          },
        ],
      },
    ];
    const step = decide(prompt);
    expect('reply' in step && step.reply.kind).toBe('refusal');
    expect('reply' in step && step.reply.text).toContain('unavailable');
    expect('reply' in step && step.reply.text).not.toContain('revenue 0');
  });
});
