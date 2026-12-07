/**
 * `InMemoryRun`: one run's journal, cards and status, with the contract enforced.
 *
 * Driving model: one async task per run. `InMemoryAgent.start()` creates the run and
 * calls `run.launch()`, which runs `run.run()` without awaiting it. Inside `run()` the
 * subclass writes plain sequential code: `this.emit(type, fields)` appends an event to
 * the journal and `await this.ask(kind, prompt, options)` emits a card and suspends until
 * the harness answers it, resolving to the chosen option (or the free text of a
 * `question` card). Where the Python kit blocks a thread, this kit parks a promise; the
 * HTTP handler keeps serving polls meanwhile because nothing blocks the event loop.
 *
 * What the base class enforces so a subclass cannot get it wrong:
 *
 * - `seq` contiguous from 1; `events(after)` returns copies, never the journal.
 * - One pending card at a time (`ask` while a card is pending throws); `approval` /
 *   `choice` cards must carry options, `question` cards none.
 * - `answer()` semantics: pending + valid -> `accepted`; identical re-send ->
 *   `already_answered` echoing the original; different answer -> `CardNotPending`
 *   (409); choice outside the options -> `InvalidChoice` (422), card stays pending;
 *   unknown card -> `CardNotFound` (404).
 * - Closed status enum: `running` -> `waiting_for_user` while a card is pending ->
 *   `completed` / `refused` / `failed` from the terminal event; `terminal` derived from
 *   it; `identity` passed through from the agent.
 * - A `run()` that throws (or rejects) becomes an `error` event; one that returns
 *   without a terminal event gets an `error` event too, so the harness never waits on a
 *   run that silently stopped.
 */

import { randomUUID } from 'node:crypto';
import { CardNotFound, CardNotPending, InvalidChoice, describeError } from './errors.js';
import {
  type AgentEvent,
  type AgentRun,
  type AnswerReply,
  type CardKind,
  type EventType,
  type EventsReply,
  type Identity,
  type JsonObject,
  type RunSnapshot,
  type RunStatus,
  CARD_KINDS,
  RUN_STATUSES,
  STATUS_FOR_TERMINAL,
  isCardKind,
  isRunStatus,
  isTerminalStatus,
} from './protocol.js';

interface CardRecord {
  kind: CardKind;
  options: string[] | undefined;
  answer: string | undefined;
  waiters: Array<(choice: string) => void>;
}

export interface InMemoryRunOptions {
  /** Defaults to a random 12-character hex id. */
  runId?: string | undefined;
}

export abstract class InMemoryRun implements AgentRun {
  readonly runId: string;
  readonly task: string;
  readonly context: JsonObject;
  /** What `GET /runs/{id}` returns as `state`: the public side-effect summary. */
  publicState: JsonObject = {};
  /** Set by `InMemoryAgent`; appears in `state()` when non-empty. */
  identity: Identity = {};

  private readonly journal: AgentEvent[] = [];
  private currentStatus: RunStatus = 'running';
  private readonly cards = new Map<string, CardRecord>();
  private pendingCard: string | undefined;
  private finished: Promise<void> | undefined;

  constructor(task: string, context: JsonObject, options: InMemoryRunOptions = {}) {
    this.runId = options.runId ?? randomUUID().replace(/-/g, '').slice(0, 12);
    this.task = task;
    this.context = context;
  }

  // -- for the subclass -------------------------------------------------------------

  /** The agent's work. Emit events, ask cards, end with exactly one `final` / `refusal`. */
  abstract run(): Promise<void> | void;

  /** Append an event and return its `seq`. Terminal events (and `error`) set the status. */
  emit(type: EventType, fields: JsonObject = {}): number {
    const seq = this.journal.length + 1;
    this.journal.push({ ...fields, seq, type });
    if (type === 'final' || type === 'refusal') {
      this.currentStatus = STATUS_FOR_TERMINAL[type];
    } else if (type === 'error') {
      this.currentStatus = 'failed';
    }
    return seq;
  }

  /** Emit a card and suspend until the harness answers it; resolves to the answer. */
  ask(kind: CardKind, prompt: string, options?: readonly string[]): Promise<string> {
    return this.awaitAnswer(this.postCard(kind, prompt, options));
  }

  /** The first half of `ask`: emit the card, mark the run waiting, return the card id. */
  postCard(kind: CardKind, prompt: string, options?: readonly string[]): string {
    if (!isCardKind(kind)) {
      throw new TypeError(`card kind must be one of ${CARD_KINDS.join(', ')}, got ${String(kind)}`);
    }
    if (kind === 'question' && options !== undefined && options.length > 0) {
      throw new TypeError('question cards take free text; do not pass options');
    }
    if (kind !== 'question' && (options === undefined || options.length === 0)) {
      throw new TypeError(`${kind} cards need at least one option`);
    }
    if (this.pendingCard !== undefined) {
      throw new Error(`card ${this.pendingCard} is still pending; one card at a time`);
    }
    const cardId = `card-${this.journal.length + 1}`;
    const fields: JsonObject = { card_id: cardId, kind, prompt };
    const stored = options !== undefined ? [...options] : undefined;
    if (stored !== undefined) {
      fields['options'] = stored;
    }
    this.cards.set(cardId, { kind, options: stored, answer: undefined, waiters: [] });
    this.pendingCard = cardId;
    this.currentStatus = 'waiting_for_user';
    this.emit('card', fields);
    return cardId;
  }

  /** The second half of `ask`: resolve once `cardId` is answered, with the answer. */
  awaitAnswer(cardId: string): Promise<string> {
    const card = this.cards.get(cardId);
    if (card === undefined) {
      return Promise.reject(
        new CardNotFound(`card '${cardId}' was never emitted by run ${this.runId}`),
      );
    }
    if (card.answer !== undefined) {
      return Promise.resolve(card.answer);
    }
    return new Promise((resolve) => {
      card.waiters.push(resolve);
    });
  }

  /** The run status, one of RUN_STATUSES; assigning validates it. */
  get status(): RunStatus {
    return this.currentStatus;
  }

  set status(value: RunStatus) {
    if (!isRunStatus(value)) {
      throw new TypeError(`status must be one of ${RUN_STATUSES.join(', ')}, got ${String(value)}`);
    }
    this.currentStatus = value;
  }

  /** True once the status is terminal. */
  get done(): boolean {
    return isTerminalStatus(this.currentStatus);
  }

  /** The `seq` of the most recent event (0 before any). */
  get lastSeq(): number {
    return this.journal.length;
  }

  /**
   * Start `run()` as a detached task. Returns a promise that settles (never rejects)
   * when the run has ended, for tests and graceful shutdown; callers that only want to
   * fire the run can ignore it.
   */
  launch(): Promise<void> {
    if (this.finished !== undefined) {
      throw new Error('run already launched');
    }
    this.finished = this.guardedRun();
    return this.finished;
  }

  /** Resolves once the run has ended (a terminal event or an `error`). */
  async waitUntilDone(): Promise<void> {
    if (this.finished === undefined) {
      throw new Error('run was never launched');
    }
    await this.finished;
  }

  private async guardedRun(): Promise<void> {
    try {
      await this.run();
    } catch (error) {
      this.emit('error', { message: describeError(error) });
    } finally {
      if (!this.done) {
        this.emit('error', { message: 'run() returned without a terminal event' });
      }
    }
  }

  // -- AgentRun -----------------------------------------------------------------------

  /** Events with `seq > after` (copies) and whether the run is done. */
  events(after: number): EventsReply {
    return {
      events: this.journal.filter((event) => event.seq > after).map((event) => ({ ...event })),
      done: this.done,
    };
  }

  /** Answer a card with the contract's accepted / already_answered / 409 / 422 / 404 semantics. */
  answer(cardId: string, choice: string): AnswerReply {
    const card = this.cards.get(cardId);
    if (card === undefined) {
      throw new CardNotFound(`card '${cardId}' was never emitted by run ${this.runId}`);
    }
    if (card.answer !== undefined) {
      if (choice === card.answer) {
        return { status: 'already_answered', choice: card.answer };
      }
      throw new CardNotPending(`card '${cardId}' was already answered with '${card.answer}'`);
    }
    if (card.options !== undefined && !card.options.includes(choice)) {
      throw new InvalidChoice(`choice '${choice}' is not one of ${JSON.stringify(card.options)}`);
    }
    card.answer = choice;
    this.pendingCard = undefined;
    this.currentStatus = 'running';
    const waiters = card.waiters.splice(0);
    for (const resolve of waiters) {
      resolve(choice);
    }
    return { status: 'accepted' };
  }

  /** The run snapshot: status, public state, terminal flag and identity when set. */
  state(): RunSnapshot {
    const body: RunSnapshot = {
      status: this.currentStatus,
      state: { ...this.publicState },
      terminal: this.done,
    };
    if (Object.keys(this.identity).length > 0) {
      body.identity = { ...this.identity };
    }
    return body;
  }
}

/**
 * Build a run class from a plain function, for agents that do not want a subclass:
 *
 *     const EchoRun = defineRun(async (run) => {
 *       const verdict = await run.ask('approval', 'Echo the task?', ['approve', 'reject']);
 *       run.emit(verdict === 'approve' ? 'final' : 'refusal', { text: run.task });
 *     });
 */
export function defineRun(
  body: (run: InMemoryRun) => Promise<void> | void,
): new (task: string, context: JsonObject, options?: InMemoryRunOptions) => InMemoryRun {
  return class FunctionRun extends InMemoryRun {
    run(): Promise<void> | void {
      return body(this);
    }
  };
}
