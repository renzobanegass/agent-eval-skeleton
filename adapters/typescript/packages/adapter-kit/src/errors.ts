/**
 * The errors the contract maps to HTTP statuses: the in-process equivalents of 404 / 409 / 422.
 *
 * `serveHttp` turns each into the error envelope `{"error": {"code", "message", "retryable"}}`
 * with the matching status; in-process callers (tests, an in-process harness) catch the classes.
 */

export interface AgentErrorOptions {
  /** The HTTP status this error maps to; `undefined` means 500. */
  status?: number | undefined;
  /** The machine-readable `code` of the error envelope. */
  code?: string | undefined;
  retryable?: boolean | undefined;
}

/** Base class: the agent could not do what was asked, outside the contract's happy paths. */
export class AgentError extends Error {
  readonly status: number | undefined;
  readonly code: string;
  readonly retryable: boolean;

  constructor(message: string, options: AgentErrorOptions = {}) {
    super(message);
    this.name = new.target.name;
    this.status = options.status;
    this.code = options.code ?? 'agent_error';
    this.retryable = options.retryable ?? false;
  }
}

/** The card id was never emitted by this run (HTTP 404). */
export class CardNotFound extends AgentError {
  constructor(message: string) {
    super(message, { status: 404, code: 'card_not_found' });
  }
}

/** A *different* answer to a card that was already answered (HTTP 409). */
export class CardNotPending extends AgentError {
  constructor(message: string) {
    super(message, { status: 409, code: 'card_not_pending' });
  }
}

/** The choice is not among the card's options (HTTP 422). The card stays pending. */
export class InvalidChoice extends AgentError {
  constructor(message: string) {
    super(message, { status: 422, code: 'invalid_choice' });
  }
}

/** `client_request_id` reused with a different body (HTTP 422). */
export class IdempotencyConflict extends AgentError {
  constructor(message: string) {
    super(message, { status: 422, code: 'client_request_id_conflict' });
  }
}

/** Unknown run id (HTTP 404). */
export class RunNotFound extends AgentError {
  constructor(message: string) {
    super(message, { status: 404, code: 'run_not_found' });
  }
}

/** `${name}: ${message}` for any thrown value, the way the Python kit reports a raising `run()`. */
export function describeError(error: unknown): string {
  if (error instanceof Error) {
    return `${error.name}: ${error.message}`;
  }
  return `Error: ${String(error)}`;
}
