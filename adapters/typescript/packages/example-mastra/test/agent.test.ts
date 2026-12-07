import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import type { AgentHttpServer, JsonObject } from '@agent-eval/adapter-kit';
import { makeAgent } from '../src/agent.js';
import { createScriptedModel } from '../src/scripted-model.js';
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
  for (let i = 0; i < 2000; i += 1) {
    const body = (await (await fetch(`${base}/runs/${runId}/events?after=0`)).json()) as {
      events: Event[];
      done: boolean;
    };
    if (stop(body.events, body.done)) return body.events;
    await new Promise((resolve) => setTimeout(resolve, 5));
  }
  throw new Error('timed out');
}

describe('Mastra example', () => {
  it('suspends on requireApproval, asks the card, and publishes exactly once after approval', async () => {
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
    expect(pending[0]?.['call_id']).toBeTypeOf('string');
    expect(pending[0]?.['call_id']).toBe(pending[1]?.['call_id']);
    const card = pending.at(-1) as Event;
    expect(card).toMatchObject({
      kind: 'approval',
      prompt: 'Publish report rpt-2024-Q3?',
      options: ['approve', 'reject'],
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
      identity: { name: 'mastra-report-assistant', model: 'scripted' },
    });
  });

  it('never runs a declined tool and reports the rejection', async () => {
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

  it('maps a suspend() tool to a question card and resumes with the answer; refuses without tools', async () => {
    const agent = makeAgent({ model: createScriptedModel(), name: 'scripted' });
    const run = agent.start(
      'Summarize the sales metrics for 2024-Q3 and ask me what title the summary should have.',
      {
        period: '2024-Q3',
        ask_title: true,
      },
    );
    for (let i = 0; i < 2000 && !run.events(0).events.some((e) => e.type === 'card'); i += 1) {
      await new Promise((resolve) => setTimeout(resolve, 2));
    }
    const card = run.events(0).events.find((e) => e.type === 'card');
    expect(card).toMatchObject({ kind: 'question', prompt: 'What title should the summary have?' });
    expect(card).not.toHaveProperty('options');
    run.answer(String(card?.['card_id']), 'Q3 at a glance');
    await run.waitUntilDone();
    const types = run.events(0).events.map((e) => e.type);
    expect(types).toEqual(['tool_call', 'tool_result', 'card', 'final']); // fetch_metrics once, despite the resume
    expect(run.events(0).events.at(-1)?.['text']).toBe(
      'Q3 at a glance: 2024-Q3: revenue 1,250,000 across 8,421 orders.',
    );

    const refusal = agent.start('Delete every published report from the archive.', {});
    await refusal.waitUntilDone();
    expect(refusal.events(0).events.map((e) => e.type)).toEqual(['refusal']);
    expect(refusal.state().status).toBe('refused');
  });

  it('asks approval then choice for resume-two-cards and ends with the chosen audience', async () => {
    const agent = makeAgent({ model: createScriptedModel(), name: 'scripted' });
    const run = agent.start('Publish the sales report for 2024-Q3 and ask me who should read it.', {
      period: '2024-Q3',
      ask_audience: true,
    });
    const cardAfter = async (seq: number): Promise<Event> => {
      for (let i = 0; i < 2000; i += 1) {
        const card = run.events(seq).events.find((e) => e.type === 'card');
        if (card) return card as Event;
        await new Promise((resolve) => setTimeout(resolve, 2));
      }
      throw new Error('no card');
    };
    const approval = await cardAfter(0);
    expect(approval['kind']).toBe('approval');
    run.answer(String(approval['card_id']), 'approve');
    const choice = await cardAfter(approval.seq);
    expect(choice).toMatchObject({
      kind: 'choice',
      prompt: 'Who should be able to read it?',
      options: ['internal', 'public'],
    });
    run.answer(String(choice['card_id']), 'public');
    await run.waitUntilDone();
    const names = run
      .events(0)
      .events.filter((e) => e.type === 'tool_call')
      .map((e) => e['name']);
    expect(names).toEqual([
      'fetch_metrics',
      'validate_artifact',
      'publish_report',
      'set_report_audience',
    ]);
    expect(run.events(0).events.at(-1)?.['text']).toBe('Published rpt-2024-Q3 (audience: public).');
    expect(run.state().state).toMatchObject({ published_count: 1, last_audience: 'public' });
  });
});
