import type { ErrorCode, ErrorEnvelope, Role } from './api-types';

/**
 * `offline`: the server could not be reached. `bad_recording`: a replay file that can't be read.
 * `unknown`: an answer that is not the API's error envelope. Every other code comes from the API.
 */
export type ProblemCode = ErrorCode | 'offline' | 'bad_recording' | 'unknown';

export interface ApiProblemInit {
  status: number;
  code: ProblemCode;
  message: string;
  requestId?: string | null;
  fields?: Readonly<Record<string, string>>;
  retryAfterS?: number | null;
}

/** Every failed API call rejects with one of these, never with a raw HTTP error. */
export class ApiProblem extends Error {
  readonly status: number;
  readonly code: ProblemCode;
  readonly requestId: string | null;
  readonly fields: Readonly<Record<string, string>>;
  /** Seconds to wait, from `Retry-After` on a 429 or 503. */
  readonly retryAfterS: number | null;

  constructor(init: ApiProblemInit) {
    super(init.message);
    this.name = 'ApiProblem';
    this.status = init.status;
    this.code = init.code;
    this.requestId = init.requestId ?? null;
    this.fields = init.fields ?? {};
    this.retryAfterS = init.retryAfterS ?? null;
  }
}

const CODES: ReadonlySet<string> = new Set<ErrorCode>([
  'validation_error',
  'unauthenticated',
  'forbidden',
  'csrf_failed',
  'not_found',
  'busy',
  'stale_proposal',
  'password_change_required',
  'wrong_state',
  'rate_limited',
  'payload_too_large',
  'unsupported_media_type',
  'model_unavailable',
  'internal',
]);

export function isErrorEnvelope(body: unknown): body is ErrorEnvelope {
  if (typeof body !== 'object' || body === null || !('error' in body)) return false;
  const error: unknown = body.error;
  return (
    typeof error === 'object' &&
    error !== null &&
    'code' in error &&
    typeof error.code === 'string' &&
    CODES.has(error.code) &&
    'message' in error &&
    typeof error.message === 'string'
  );
}

export interface ProblemText {
  /** What happened. */
  what: string;
  /** What the person can do about it. */
  action: string;
}

export function plural(n: number, one: string): string {
  return `${n} ${one}${n === 1 ? '' : 's'}`;
}

/** "30 seconds", and minutes for a long wait. */
export function waitTime(problem: ApiProblem): string {
  const seconds = problem.retryAfterS;
  if (!seconds) return 'a minute';
  return seconds > 90 ? plural(Math.ceil(seconds / 60), 'minute') : plural(seconds, 'second');
}

/** The words for a problem, in the design system's voice: what happened, then what to do. */
export function describeProblem(problem: ApiProblem): ProblemText {
  switch (problem.code) {
    case 'offline':
      return {
        what: "Can't reach the Nightshift server.",
        action: 'Check that it is running, then try again.',
      };
    case 'busy':
      return { what: 'An investigation is already running.', action: 'Wait for it to finish.' };
    case 'model_unavailable':
      return {
        what: "The model isn't available.",
        action: 'Start Ollama and run "ollama pull qwen3:4b", then try again.',
      };
    case 'rate_limited':
      return {
        what: 'Too many requests in a short time.',
        action: `Wait ${waitTime(problem)}, then try again.`,
      };
    case 'stale_proposal':
      return {
        what: 'The proposed fix changed after you opened it.',
        action: 'Reload the incident and check the current proposal before you decide.',
      };
    case 'wrong_state':
      return { what: problem.message, action: 'Reload to see the current state.' };
    case 'unauthenticated':
      return { what: 'Your session ended.', action: 'Sign in again.' };
    case 'csrf_failed':
      return { what: "Your session couldn't be confirmed.", action: 'Sign in again.' };
    case 'password_change_required':
      return { what: 'Your password is temporary.', action: 'Choose your own password first.' };
    case 'forbidden':
      return {
        what: "Your role can't do this.",
        action: 'Ask someone with a higher role.',
      };
    case 'bad_recording':
      return {
        what: "This recorded run can't be read.",
        action: 'Pick another run from the list.',
      };
    case 'not_found':
      return { what: problem.message, action: 'Go back and pick another one.' };
    case 'validation_error':
      return { what: problem.message, action: 'Check the values and try again.' };
    case 'payload_too_large':
    case 'unsupported_media_type':
      return { what: problem.message, action: 'Shorten the text and try again.' };
    default:
      return {
        what: 'Something went wrong on the server.',
        action: 'Try again. If it keeps happening, quote the request ID.',
      };
  }
}

/** "Your role (viewer) can't approve fixes. Ask someone with the approver role." */
export function forbiddenText(role: Role, what: string, needed: Role): string {
  return `Your role (${role}) can't ${what}. Ask someone with the ${needed} role.`;
}
