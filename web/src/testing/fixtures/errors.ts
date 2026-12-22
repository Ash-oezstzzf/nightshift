import type { ErrorCode, ErrorEnvelope } from '../../app/core/api-types';

/** The HTTP status and safe message each error code comes with. */
export const ERRORS: Readonly<Record<ErrorCode, { status: number; message: string }>> = {
  validation_error: { status: 422, message: 'The request is not valid.' },
  unauthenticated: { status: 401, message: 'Sign in to continue.' },
  forbidden: { status: 403, message: 'Your role does not allow this.' },
  csrf_failed: {
    status: 403,
    message: 'The request could not be verified. Reload the page and try again.',
  },
  not_found: { status: 404, message: 'Not found.' },
  busy: { status: 409, message: 'Something else is running. Try again when it has finished.' },
  stale_proposal: {
    status: 409,
    message: 'The proposal has changed. Review the current proposal.',
  },
  password_change_required: { status: 403, message: 'Choose your own password first.' },
  wrong_state: { status: 409, message: 'That is not possible in the current state.' },
  rate_limited: { status: 429, message: 'Too many requests. Try again later.' },
  payload_too_large: { status: 413, message: 'The request body is too large.' },
  unsupported_media_type: { status: 415, message: 'Send the request body as application/json.' },
  model_unavailable: { status: 503, message: 'The model is not available right now.' },
  internal: { status: 500, message: 'Something went wrong. Try again later.' },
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
