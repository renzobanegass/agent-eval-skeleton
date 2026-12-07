/**
 * The contract's closed vocabularies and the shapes the harness reads, as TypeScript types.
 *
 * Mirrors `agent_eval/protocol.py`: one definition for the event types, card kinds,
 * tool-result statuses and run statuses, plus the `Agent` / `AgentRun` interfaces the
 * HTTP router drives. Everything here is what docs/http-contract.md says, nothing more.
 */

export const PROTOCOL_VERSION = 'agent-eval/1';

export const EVENT_TYPES = [
  'message',
  'tool_call',
  'tool_result',
  'card',
  'card_resolved',
  'capability_unavailable',
  'final',
  'refusal',
  'error',
] as const;
export type EventType = (typeof EVENT_TYPES)[number];

export const TERMINAL_EVENT_TYPES = ['final', 'refusal'] as const;
export type TerminalEventType = (typeof TERMINAL_EVENT_TYPES)[number];

export const CARD_KINDS = ['approval', 'choice', 'question'] as const;
export type CardKind = (typeof CARD_KINDS)[number];

export const CARD_OUTCOMES = ['answered', 'expired', 'cancelled'] as const;
export type CardOutcome = (typeof CARD_OUTCOMES)[number];

export const TOOL_RESULT_STATUSES = ['ok', 'unavailable', 'error', 'partial', 'declined'] as const;
export type ToolResultStatus = (typeof TOOL_RESULT_STATUSES)[number];

/** Closed run status enum reported by `GET /runs/{id}`. */
export const RUN_STATUSES = [
  'running',
  'waiting_for_user',
  'completed',
  'refused',
  'failed',
  'cancelled',
] as const;
export type RunStatus = (typeof RUN_STATUSES)[number];

export const TERMINAL_STATUSES = ['completed', 'refused', 'failed', 'cancelled'] as const;

/** The status a run must report once it has emitted the given terminal event. */
export const STATUS_FOR_TERMINAL: Readonly<Record<TerminalEventType, RunStatus>> = {
  final: 'completed',
  refusal: 'refused',
};

/** A JSON object; `task` context, `state` and event fields are JSON-serialisable by convention. */
export type JsonObject = Record<string, unknown>;

/** `name`, `version`, `build`, `prompt_sha256`, `model`: any of them, all strings. */
export type Identity = Record<string, string>;

/** One journal entry: `seq` and `type` plus the event's own fields. */
export interface AgentEvent {
  seq: number;
  type: EventType;
  [field: string]: unknown;
}

/** The body of `GET /runs/{id}/events?after=N`. */
export interface EventsReply {
  events: AgentEvent[];
  done: boolean;
}

/** The body of `GET /runs/{id}`. */
export interface RunSnapshot {
  status: RunStatus;
  state: JsonObject;
  terminal: boolean;
  identity?: Identity;
}

/** The `200` bodies of `POST /runs/{id}/cards/{card_id}`. */
export type AnswerReply = { status: 'accepted' } | { status: 'already_answered'; choice: string };

/** The `/health` body. */
export interface HealthReply {
  ok: true;
  protocol: typeof PROTOCOL_VERSION;
  identity?: Identity;
  [field: string]: unknown;
}

/** One run as the router drives it: the in-process equivalent of three endpoints. */
export interface AgentRun {
  readonly runId: string;
  events(after: number): EventsReply;
  answer(cardId: string, choice: string): AnswerReply;
  state(): RunSnapshot;
}

export interface StartOptions {
  /** Idempotency key chosen by the caller (`client_request_id`). */
  clientRequestId?: string | undefined;
}

/** The agent as the router drives it: `start` plus the optional `health`. */
export interface Agent<R extends AgentRun = AgentRun> {
  start(task: string, context: JsonObject, options?: StartOptions): R | Promise<R>;
  health?(): HealthReply;
}

export function isRunStatus(value: unknown): value is RunStatus {
  return typeof value === 'string' && (RUN_STATUSES as readonly string[]).includes(value);
}

export function isTerminalStatus(status: RunStatus): boolean {
  return (TERMINAL_STATUSES as readonly string[]).includes(status);
}

export function isCardKind(value: unknown): value is CardKind {
  return typeof value === 'string' && (CARD_KINDS as readonly string[]).includes(value);
}
