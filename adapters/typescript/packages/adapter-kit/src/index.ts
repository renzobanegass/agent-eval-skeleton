/**
 * @agent-eval/adapter-kit: the agent side of the agent-eval HTTP contract for Node.
 *
 * - `InMemoryRun` / `defineRun` (run.ts): the journal with `emit` / `ask`, enforcing seq, one
 *   pending card, the answer semantics (accepted / already_answered / 409 / 422 / 404), the
 *   closed status enum and the terminal flag.
 * - `InMemoryAgent` (agent.ts): the run registry, `start` idempotent by `client_request_id`,
 *   `health`, identity.
 * - `serveHttp` / `AgentHttpServer` (http.ts): the router over any `Agent`, with the error
 *   envelope, `/health` and a `Retry-After` overload hook. `node:http` only.
 */

export { InMemoryAgent, bodyDigest } from './agent.js';
export type { InMemoryAgentOptions, RunFactory } from './agent.js';
export {
  AgentError,
  CardNotFound,
  CardNotPending,
  IdempotencyConflict,
  InvalidChoice,
  RunNotFound,
  describeError,
} from './errors.js';
export type { AgentErrorOptions } from './errors.js';
export { AgentHttpServer, envelope, serveHttp } from './http.js';
export type { ErrorEnvelope, ServeHttpOptions } from './http.js';
export {
  CARD_KINDS,
  CARD_OUTCOMES,
  EVENT_TYPES,
  PROTOCOL_VERSION,
  RUN_STATUSES,
  STATUS_FOR_TERMINAL,
  TERMINAL_EVENT_TYPES,
  TERMINAL_STATUSES,
  TOOL_RESULT_STATUSES,
  isCardKind,
  isRunStatus,
  isTerminalStatus,
} from './protocol.js';
export type {
  Agent,
  AgentEvent,
  AgentRun,
  AnswerReply,
  CardKind,
  CardOutcome,
  EventType,
  EventsReply,
  HealthReply,
  Identity,
  JsonObject,
  RunSnapshot,
  RunStatus,
  StartOptions,
  TerminalEventType,
  ToolResultStatus,
} from './protocol.js';
export { InMemoryRun, defineRun } from './run.js';
export type { InMemoryRunOptions } from './run.js';
