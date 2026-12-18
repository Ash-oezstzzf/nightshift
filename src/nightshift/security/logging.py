"""Structured JSON logs with request IDs and redaction (C-17, T-16).

Every record becomes one JSON object on one line: time, level, logger, message, request_id and any
`extra` fields. Values under keys that look like secrets (password, token, cookie, key, session, ...)
are replaced at any depth, strings are capped at 2000 characters, and the output is ASCII-only JSON,
so neither a newline nor a Unicode line separator in a value can forge a second log line. Exceptions
are summarised as type, message and location; a full traceback is added only with `settings.debug`,
which the configuration allows in development only.
"""

from __future__ import annotations

import contextvars
import json
import logging
import re
import sys
import traceback
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

from nightshift.config import Settings

REDACT_KEY_RE = re.compile(r"password|passwd|secret|token|cookie|authorization|csrf|key|session", re.IGNORECASE)
REDACTED = "[redacted]"
MAX_STRING = 2000
MAX_TRACEBACK = 16_000
MAX_DEPTH = 8
MAX_ITEMS = 100

request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("nightshift_request_id", default=None)


def get_request_id() -> str | None:
    """The current request's ID (set by RequestIdMiddleware), or None outside a request."""
    return request_id_var.get()


def cap(text: str, limit: int = MAX_STRING) -> str:
    return text if len(text) <= limit else text[:limit] + "...[truncated]"


def redact(value: Any, *, max_string: int = MAX_STRING, _depth: int = 0) -> Any:
    """A JSON-safe copy of `value` with secret-looking keys replaced and every string capped."""
    if _depth > MAX_DEPTH:
        return "[too deep]"
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for i, (k, v) in enumerate(value.items()):
            if i >= MAX_ITEMS:
                out["..."] = "[truncated]"
                break
            key = cap(str(k), 200)
            out[key] = REDACTED if REDACT_KEY_RE.search(key) else redact(v, max_string=max_string, _depth=_depth + 1)
        return out
    if isinstance(value, list | tuple | set | frozenset):
        items = [redact(v, max_string=max_string, _depth=_depth + 1) for v in list(value)[:MAX_ITEMS]]
        if len(value) > MAX_ITEMS:
            items.append("[truncated]")
        return items
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        return value if value == value and value not in (float("inf"), float("-inf")) else str(value)
    if isinstance(value, bytes | bytearray):
        return f"[{len(value)} bytes]"
    return cap(str(value), max_string)


def exception_summary(exc: BaseException) -> dict[str, str]:
    """Type, message and where it was raised (file name, line, function): enough to find it, no traceback."""
    frames = traceback.extract_tb(exc.__traceback__)
    location = ""
    if frames:
        last = frames[-1]
        location = f"{Path(last.filename).name}:{last.lineno} in {last.name}"
    return {"type": type(exc).__name__, "message": cap(str(exc), 500), "location": location}


_STANDARD_ATTRS = frozenset(vars(logging.LogRecord("x", logging.INFO, "x", 0, "", None, None))) | {
    "message",
    "asctime",
    "taskName",
}


class JsonFormatter(logging.Formatter):
    def __init__(self, *, debug: bool = False) -> None:
        super().__init__()
        self.debug = debug

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": cap(record.getMessage()),
            "request_id": get_request_id(),
        }
        extras = {k: v for k, v in vars(record).items() if k not in _STANDARD_ATTRS and not k.startswith("_")}
        for k, v in redact(extras).items():
            payload.setdefault(k, v)
        if record.exc_info and record.exc_info[1] is not None:
            exc = record.exc_info[1]
            payload["exception"] = exception_summary(exc)
            if self.debug:
                payload["traceback"] = cap("".join(traceback.format_exception(exc)), MAX_TRACEBACK)
        return json.dumps(payload, ensure_ascii=True, default=str)


def configure_logging(settings: Settings, stream: TextIO | None = None) -> logging.Handler:
    """Send every log record (ours, uvicorn's, libraries') through one JSON handler on stdout."""
    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(JsonFormatter(debug=settings.debug and settings.env == "development"))
    root = logging.getLogger()
    for old in list(root.handlers):
        root.removeHandler(old)
    root.addHandler(handler)
    root.setLevel(settings.log_level)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        lg = logging.getLogger(name)
        lg.handlers.clear()
        lg.propagate = True
    return handler
