"""One error shape for every failure (C-16, T-15).

Every error leaves the API as `contracts.ErrorEnvelope` with a code from `contracts.ErrorCode`, a
message chosen here (never the exception's text), the request ID, and for validation errors a map
of field paths to short fixed messages. Input values are never echoed: not in messages, and field
path parts that do not look like plain names are replaced by "?". Unknown exceptions are logged as
type, message and location and answered with a generic 500.
"""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from nightshift.contracts import ApiError as ApiErrorBody
from nightshift.contracts import ErrorCode, ErrorEnvelope
from nightshift.security.logging import get_request_id

log = logging.getLogger("nightshift.errors")

DEFAULT_MESSAGES: dict[str, str] = {
    "validation_error": "The request is not valid.",
    "unauthenticated": "Sign in to continue.",
    "forbidden": "Your role does not allow this.",
    "csrf_failed": "The request could not be verified. Reload the page and try again.",
    "not_found": "Not found.",
    "busy": "Something else is running. Try again when it has finished.",
    "stale_proposal": "The proposal has changed. Review the current proposal.",
    "password_change_required": "Choose your own password first.",  # nosec B105 - a message, not a password
    "wrong_state": "That is not possible in the current state.",
    "rate_limited": "Too many requests. Try again later.",
    "payload_too_large": "The request body is too large.",
    "unsupported_media_type": "Send the request body as application/json.",
    "model_unavailable": "The model is not available right now.",
    "internal": "Something went wrong. Try again later.",
}

_STATUS_CODES: dict[int, ErrorCode] = {
    400: "validation_error",
    401: "unauthenticated",
    403: "forbidden",
    404: "not_found",
    405: "not_found",
    413: "payload_too_large",
    415: "unsupported_media_type",
    422: "validation_error",
    429: "rate_limited",
}
_STATUS_MESSAGES: dict[int, str] = {405: "This method is not allowed here."}

_FIELD_MESSAGES: dict[str, str] = {
    "missing": "Field required.",
    "extra_forbidden": "Unknown field.",
    "string_too_short": "Too short.",
    "string_too_long": "Too long.",
    "too_short": "Too few items.",
    "too_long": "Too many items.",
    "string_pattern_mismatch": "Invalid format.",
    "literal_error": "Not an allowed value.",
    "enum": "Not an allowed value.",
    "greater_than": "Too small.",
    "greater_than_equal": "Too small.",
    "less_than": "Too large.",
    "less_than_equal": "Too large.",
    "json_invalid": "Invalid JSON.",
    "json_type": "Must be a JSON object.",
    "model_type": "Must be an object.",
    "model_attributes_type": "Must be an object.",
    "dict_type": "Must be an object.",
    "string_type": "Must be a string.",
    "int_type": "Must be an integer.",
    "int_parsing": "Must be an integer.",
    "int_from_float": "Must be an integer.",
    "float_type": "Must be a number.",
    "float_parsing": "Must be a number.",
    "bool_type": "Must be true or false.",
    "bool_parsing": "Must be true or false.",
    "list_type": "Must be a list.",
}
_SAFE_PART = re.compile(r"^[A-Za-z0-9_-]{1,64}\Z")
MAX_FIELDS = 50


class ApiError(Exception):
    """Raise from routes and dependencies for an expected failure with a safe, specific message."""

    def __init__(
        self,
        status: int,
        code: ErrorCode,
        message: str | None = None,
        *,
        fields: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        self.status = status
        self.code: ErrorCode = code
        self.message = message or DEFAULT_MESSAGES[code]
        self.fields = dict(fields or {})
        self.headers = dict(headers or {})
        super().__init__(f"{status} {code}")


def current_request_id(request: Request | None = None) -> str:
    rid = get_request_id()
    if rid is None and request is not None:
        rid = getattr(request.state, "request_id", None)
    return rid or str(uuid.uuid4())


def error_response(
    status: int,
    code: ErrorCode,
    message: str | None = None,
    *,
    fields: Mapping[str, str] | None = None,
    headers: Mapping[str, str] | None = None,
    request_id: str | None = None,
) -> JSONResponse:
    envelope = ErrorEnvelope(
        error=ApiErrorBody(
            code=code,
            message=message or DEFAULT_MESSAGES[code],
            request_id=request_id or current_request_id(),
            fields=dict(fields or {}),
        )
    )
    return JSONResponse(envelope.model_dump(mode="json"), status_code=status, headers=dict(headers or {}))


def field_path(loc: Sequence[Any]) -> str:
    parts = [str(p) if isinstance(p, int) or _SAFE_PART.match(str(p)) else "?" for p in loc[:8]]
    return ".".join(parts) or "?"


def validation_fields(errors: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """Field path -> a fixed short message for each error. Never the input or pydantic's own text."""
    fields: dict[str, str] = {}
    for err in errors[:MAX_FIELDS]:
        path = field_path(err.get("loc", ()))
        kind = str(err.get("type", ""))
        if kind.endswith("_type") and kind not in _FIELD_MESSAGES:
            message = "Wrong type."
        else:
            message = _FIELD_MESSAGES.get(kind, "Invalid value.")
        fields.setdefault(path, message)
    return fields


def log_unhandled(exc: BaseException, *, method: str = "", path: str = "") -> None:
    """Log an unexpected exception: type, message and location (the formatter adds a traceback only
    in debug). Never the request body or headers."""
    log.error("unhandled exception", exc_info=exc, extra={"method": method[:16], "path": path[:200]})


async def _api_error_handler(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, ApiError):  # pragma: no cover - registered for ApiError only
        return await _unhandled_handler(request, exc)
    return error_response(exc.status, exc.code, exc.message, fields=exc.fields, headers=exc.headers)


async def _http_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, StarletteHTTPException):  # pragma: no cover - registered for HTTPException only
        return await _unhandled_handler(request, exc)
    status = exc.status_code
    code: ErrorCode = _STATUS_CODES.get(status, "internal" if status >= 500 else "validation_error")
    message = _STATUS_MESSAGES.get(status, DEFAULT_MESSAGES[code])
    safe_headers = {
        k: v for k, v in (exc.headers or {}).items() if k.lower() in ("allow", "www-authenticate", "retry-after")
    }
    return error_response(status, code, message, headers=safe_headers)


async def _validation_handler(request: Request, exc: Exception) -> JSONResponse:
    errors = exc.errors() if isinstance(exc, RequestValidationError) else []
    return error_response(422, "validation_error", fields=validation_fields(list(errors)))


async def _unhandled_handler(request: Request, exc: Exception) -> JSONResponse:
    log_unhandled(exc, method=request.method, path=request.url.path)
    return error_response(500, "internal")


def install_error_handlers(app: FastAPI) -> None:
    """Map every exception the app can raise to the error envelope."""
    app.add_exception_handler(ApiError, _api_error_handler)
    app.add_exception_handler(StarletteHTTPException, _http_exception_handler)
    app.add_exception_handler(RequestValidationError, _validation_handler)
    app.add_exception_handler(Exception, _unhandled_handler)
