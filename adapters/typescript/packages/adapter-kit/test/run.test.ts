import { describe, expect, it } from 'vitest';
import {
  CardNotFound,
  CardNotPending,
  IdempotencyConflict,
  InMemoryAgent,
  InMemoryRun,
  InvalidChoice,
  defineRun,
  type JsonObject,
} from '../src/index.js';

/** Asks one approval card, then echoes the task; `context.mode` plants one misbehaviour. */
class EchoRun extends InMemoryRun {
  async run(): Promise<void> {
    const mode = this.context['mode'];
    if (mode === 'raise') {
      throw new Error('kaboom');
    }
    if (mode === 'no_terminal') {
      this.emit('message', { text: 'bye' });
      return;
    }
    this.emit('tool_call', { name: 'echo', args: { task: this.task }, call_id: 't1' });
    this.emit('tool_result', { name: 'echo', status: 'ok', output: this.task, call_id: 't1' });
    if (mode === 'question') {
      const name = await this.ask('question', 'Your name?');
      this.emit('final', { text: `Hello ${name}` });
      return;
    }
    if ((await this.ask('approval', 'Echo the task?', ['approve', 'reject'])) === 'approve') {
      this.publicState['echoed'] = true;
      this.emit('final', { text: this.task });
    } else {
      this.emit('refusal', { text: 'Nothing echoed.' });
    }
  }
}

function agent(): InMemoryAgent<EchoRun> {
  return new InMemoryAgent((task: string, context: JsonObject) => new EchoRun(task, context), {
    identity: { name: 'echo', version: '1' },
  });
}

async function waitFor(predicate: () => boolean, timeoutMs = 2000): Promise<void> {
  const end = Date.now() + timeoutMs;
  while (!predicate()) {
    if (Date.now() > end) {
      throw new Error('timed out');
    }
    await new Promise((resolve) => setTimeout(resolve, 2));
  }
}

async function cardOf(run: InMemoryRun): Promise<JsonObject> {
  await waitFor(() => run.events(0).events.some((e) => e.type === 'card'));
  return run.events(0).events.find((e) => e.type === 'card') as JsonObject;
}

describe('InMemoryRun', () => {
  it('suspends on the card and resumes with the answer', async () => {
    const run = agent().start('say hi', {});
    const card = await cardOf(run);
    const { events, done } = run.events(0);
    expect(events.map((e) => e.seq)).toEqual([1, 2, 3]);
    expect(done).toBe(false);
    expect(card).toEqual({
      seq: 3,
      type: 'card',
      card_id: 'card-3',
      kind: 'approval',
      prompt: 'Echo the task?',
      options: ['approve', 'reject'],
    });
    expect(run.state()).toEqual({
      status: 'waiting_for_user',
      state: {},
      terminal: false,
      identity: { name: 'echo', version: '1' },
    });
    expect(run.answer('card-3', 'approve')).toEqual({ status: 'accepted' });
    await run.waitUntilDone();
    const tail = run.events(3);
    expect(tail.done).toBe(true);
    expect(tail.events.map((e) => e.type)).toEqual(['final']);
    expect(tail.events[0]?.['text']).toBe('say hi');
    expect(run.state().status).toBe('completed');
    expect(run.state().terminal).toBe(true);
    expect(run.state().state).toEqual({ echoed: true });
    expect(run.events(0)).toEqual(run.events(0)); // replay is stable
    const copy = run.events(0).events[0];
    if (copy) copy.seq = 99; // callers get copies, not the journal
    expect(run.events(0).events[0]?.seq).toBe(1);
  });

  it('answers with the 404 / 422 / accepted / already_answered / 409 semantics', async () => {
    const run = agent().start('x', {});
    await cardOf(run);
    expect(() => run.answer('nope', 'approve')).toThrow(CardNotFound);
    let invalid: unknown;
    try {
      run.answer('card-3', 'maybe');
    } catch (error) {
      invalid = error;
    }
    expect(invalid).toBeInstanceOf(InvalidChoice);
    expect((invalid as InvalidChoice).status).toBe(422);
    expect(run.state().status).toBe('waiting_for_user'); // still pending
    expect(run.answer('card-3', 'reject')).toEqual({ status: 'accepted' });
    await run.waitUntilDone();
    expect(run.answer('card-3', 'reject')).toEqual({
      status: 'already_answered',
      choice: 'reject',
    });
    let conflict: unknown;
    try {
      run.answer('card-3', 'approve');
    } catch (error) {
      conflict = error;
    }
    expect(conflict).toBeInstanceOf(CardNotPending);
    expect((conflict as CardNotPending).status).toBe(409);
    expect(run.events(0).events.map((e) => e.type)).toEqual([
      'tool_call',
      'tool_result',
      'card',
      'refusal',
    ]);
    expect(run.state().status).toBe('refused');
  });

  it('question cards take free text', async () => {
    const run = agent().start('x', { mode: 'question' });
    const card = await cardOf(run);
    expect(card['kind']).toBe('question');
    expect(card).not.toHaveProperty('options');
    expect(run.answer(String(card['card_id']), 'Ada')).toEqual({ status: 'accepted' });
    await run.waitUntilDone();
    expect(run.events(0).events.at(-1)?.['text']).toBe('Hello Ada');
  });

  it('turns a throwing or silent run() into an error event and status failed', async () => {
    const raising = agent().start('x', { mode: 'raise' });
    await raising.waitUntilDone();
    expect(raising.events(0).events).toEqual([{ seq: 1, type: 'error', message: 'Error: kaboom' }]);
    expect(raising.state()).toMatchObject({ status: 'failed', terminal: true });
    const silent = agent().start('x', { mode: 'no_terminal' });
    await silent.waitUntilDone();
    expect(silent.events(0).events.map((e) => e.type)).toEqual(['message', 'error']);
    expect(String(silent.events(0).events.at(-1)?.['message'])).toContain(
      'without a terminal event',
    );
  });

  it('validates card kinds, options, one card at a time and the status enum', () => {
    const run = new EchoRun('x', {});
    expect(() => run.postCard('signature' as never, 'Sign?', ['yes'])).toThrow(/kind/);
    expect(() => run.postCard('approval', 'Go?')).toThrow(/need at least one option/);
    expect(() => run.postCard('question', 'Name?', ['a'])).toThrow(/free text/);
    run.postCard('approval', 'Go?', ['yes']);
    expect(() => run.postCard('approval', 'Again?', ['yes'])).toThrow(/one card at a time/);
    expect(() => {
      run.status = 'sleeping' as never;
    }).toThrow(/status must be one of/);
    expect(() => run.launch()).not.toThrow();
    expect(() => run.launch()).toThrow(/already launched/);
  });

  it('exposes postCard / awaitAnswer as the two halves of ask', async () => {
    const run = new EchoRun('x', {});
    const cardId = run.postCard('choice', 'Pick', ['a', 'b']);
    const answer = run.awaitAnswer(cardId);
    expect(run.status).toBe('waiting_for_user');
    run.answer(cardId, 'b');
    await expect(answer).resolves.toBe('b');
    await expect(run.awaitAnswer(cardId)).resolves.toBe('b'); // answered: resolves at once
    await expect(run.awaitAnswer('card-404')).rejects.toBeInstanceOf(CardNotFound);
  });

  it('defineRun builds a run class from a function', async () => {
    const Run = defineRun(async (run) => {
      const verdict = await run.ask('approval', 'Go?', ['approve', 'reject']);
      run.emit(verdict === 'approve' ? 'final' : 'refusal', { text: run.task });
    });
    const run = new InMemoryAgent(
      (task: string, context: JsonObject) => new Run(task, context),
    ).start('hello', {});
    const card = await cardOf(run);
    run.answer(String(card['card_id']), 'approve');
    await run.waitUntilDone();
    expect(run.events(0).events.at(-1)).toMatchObject({ type: 'final', text: 'hello' });
    expect(run.state()).not.toHaveProperty('identity'); // none configured: field absent
  });
});

describe('InMemoryAgent', () => {
  it('makes start idempotent by clientRequestId', async () => {
    const a = agent();
    const first = a.start('t', { k: 1 }, { clientRequestId: 'req-1' });
    const second = a.start('t', { k: 1 }, { clientRequestId: 'req-1' });
    expect(second).toBe(first);
    expect(a.runs.size).toBe(1);
    let conflict: unknown;
    try {
      a.start('t (changed)', { k: 1 }, { clientRequestId: 'req-1' });
    } catch (error) {
      conflict = error;
    }
    expect(conflict).toBeInstanceOf(IdempotencyConflict);
    expect((conflict as IdempotencyConflict).status).toBe(422);
    expect(a.start('t', { k: 1 })).not.toBe(first); // no id: a new run every time
    expect(a.get(first.runId)).toBe(first);
    expect(a.get('nope')).toBeUndefined();
    expect(a.health()).toEqual({
      ok: true,
      protocol: 'agent-eval/1',
      identity: { name: 'echo', version: '1' },
    });
    for (const run of a.runs.values()) {
      const card = await cardOf(run);
      run.answer(String(card['card_id']), 'reject');
    }
  });
});
