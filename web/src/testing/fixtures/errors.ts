import type { ErrorCode, ErrorEnvelope } from '../../app/core/api-types';

/** The HTTP status and safe message each error code comes with. */
export const ERRORS: Readonly<Record<ErrorCode, { status: number; message: string }>> = {
  validation_error: { status: 422, message: 'Some values are not valid.' },
  unauthenticated: { status: 401, message: 'Sign in to continue.' },
  forbidden: { status: 403, message: 'Your role does not allow this.' },
  csrf_failed: {
    status: 403,
    message: 'The request could not be confirmed. Reload and try again.',
  },
  not_found: { status: 404, message: 'No incident with that ID.' },
  busy: { status: 409, message: 'An investigation is already running. Wait for it to finish.' },
  stale_proposal: {
    status: 409,
    message: 'The proposed fix has changed. Reload and check it again.',
  },
  wrong_state: { status: 409, message: "This incident isn't waiting for a decision." },
  rate_limited: { status: 429, message: 'Too many requests. Wait a moment and try again.' },
  payload_too_large: { status: 413, message: 'The request is too large.' },
  unsupported_media_type: { status: 415, message: 'Send the request as JSON.' },
  model_unavailable: { status: 503, message: 'The model is not available.' },
  internal: { status: 500, message: 'Something went wrong. Try again.' },
};

export const REQUEST_ID = '6f1c2a34-9d1b-4c55-8a0e-3f7be2d41c90';

export function errorEnvelope(
  code: ErrorCode,
  options: { message?: string; fields?: Record<string, string>; requestId?: string } = {},
): ErrorEnvelope {
  return {
    error: {
      code,
      message: options.message ?? ERRORS[code].message,
      request_id: options.requestId ?? REQUEST_ID,
      fields: options.fields ?? {},
    },
  };
}
