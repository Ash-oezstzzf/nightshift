"""Structured JSON logs, redaction and caps (C-17; T-16)."""

from __future__ import annotations

import io
import json
import logging
from collections.abc import Iterator
from dataclasses import replace

import pytest

from nightshift.config import Settings
from nightshift.security.logging import (
    MAX_STRING,
    REDACTED,
    configure_logging,
    exception_summary,
    redact,
    request_id_var,
)


@pytest.fixture
def captured() -> Iterator[io.StringIO]:
    root = logging.getLogger()
    saved_handlers, saved_level = list(root.handlers), root.level
    stream = io.StringIO()
    configure_logging(Settings(log_level="DEBUG"), stream=stream)
    try:
        yield stream
    finally:
        for h in list(root.handlers):
            root.removeHandler(h)
        for h in saved_handlers:
            root.addHandler(h)
        root.setLevel(saved_level)


def lines(stream: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(line) for line in stream.getvalue().splitlines() if line]


def test_c17_one_json_object_per_line_with_request_id(captured: io.StringIO) -> None:
    token = request_id_var.set("req-12345678")
    try:
        logging.getLogger("nightshift.test").info("hello %s", "world", extra={"tick": 5})
    finally:
        request_id_var.reset(token)
    [line] = lines(captured)
    assert line["message"] == "hello world"
    assert line["level"] == "INFO"
    assert line["logger"] == "nightshift.test"
    assert line["request_id"] == "req-12345678"
    assert line["tick"] == 5
    assert str(line["time"]).endswith("+00:00")


def test_c17_redacts_secret_keys_at_any_depth(captured: io.StringIO) -> None:
    logging.getLogger("t").warning(
        "event",
        extra={
            "password": "hunter2-hunter2",
            "user": "vera",
            "request": {
                "headers": {"Authorization": "Bearer nsk_abc", "Cookie": "__Host-ns_session=xyz", "accept": "json"},
                "items": [{"csrf_token": "tok-value-1"}, {"api_key": "k-value-2"}, {"SessionId": "s-value-3"}],
                "nested": {"deeper": {"client_secret": "s3", "passwd": "p"}},
            },
        },
    )
    raw = captured.getvalue()
    for secret in ("hunter2", "nsk_abc", "xyz", "tok-value-1", "k-value-2", "s-value-3", "s3"):
        assert secret not in raw
    [line] = lines(captured)
    assert line["password"] == REDACTED
    assert line["user"] == "vera"
    request = line["request"]
    assert isinstance(request, dict)
    assert request["headers"] == {"Authorization": REDACTED, "Cookie": REDACTED, "accept": "json"}
    assert request["items"] == [{"csrf_token": REDACTED}, {"api_key": REDACTED}, {"SessionId": REDACTED}]
    assert request["nested"] == {"deeper": {"client_secret": REDACTED, "passwd": REDACTED}}


def test_c17_strings_are_capped(captured: io.StringIO) -> None:
    logging.getLogger("t").info("x" * 5000, extra={"field": "y" * 5000})
    [line] = lines(captured)
    assert len(str(line["message"])) <= MAX_STRING + 20
    assert len(str(line["field"])) <= MAX_STRING + 20
    assert str(line["field"]).endswith("[truncated]")


def test_c17_newlines_cannot_forge_log_lines(captured: io.StringIO) -> None:
    logging.getLogger("t").info('ok\n{"level": "CRITICAL", "message": "forged"}\u2028more', extra={"v": "a\r\nb"})
    raw = captured.getvalue()
    assert raw.count("\n") == 1
    assert "\u2028" not in raw
    [line] = lines(captured)
    assert line["level"] == "INFO"


def test_c17_exceptions_as_type_message_location(captured: io.StringIO) -> None:
    try:
        raise KeyError("missing-thing")
    except KeyError:
        logging.getLogger("t").exception("failed")
    [line] = lines(captured)
    exc = line["exception"]
    assert isinstance(exc, dict)
    assert exc["type"] == "KeyError"
    assert "missing-thing" in str(exc["message"])
    assert "test_logging.py" in str(exc["location"])
    assert "traceback" not in line


def test_c17_traceback_only_in_debug_development() -> None:
    root = logging.getLogger()
    saved = list(root.handlers)
    stream = io.StringIO()
    configure_logging(replace(Settings(), env="development", debug=True), stream=stream)
    try:
        try:
            raise ValueError("boom")
        except ValueError:
            logging.getLogger("t").exception("failed")
    finally:
        for h in list(root.handlers):
            root.removeHandler(h)
        for h in saved:
            root.addHandler(h)
    [line] = lines(stream)
    assert "Traceback" in str(line["traceback"])


def test_c17_uvicorn_loggers_propagate_to_json(captured: io.StringIO) -> None:
    logging.getLogger("uvicorn.error").error("server says hi")
    [line] = lines(captured)
    assert line["logger"] == "uvicorn.error"


def test_redact_handles_many_shapes() -> None:
    deep: dict[str, object] = {}
    cursor = deep
    for _ in range(20):
        nxt: dict[str, object] = {}
        cursor["d"] = nxt
        cursor = nxt
    out = redact(
        {
            "big": list(range(150)),
            "set": {1},
            "bytes": b"abc",
            "nan": float("nan"),
            "inf": float("inf"),
            "ok": 1.5,
            "obj": object(),
            "deep": deep,
            **{f"k{i}": i for i in range(120)},
        }
    )
    assert isinstance(out, dict)
    assert out["big"][-1] == "[truncated]"
    assert out["set"] == [1]
    assert out["bytes"] == "[3 bytes]"
    assert out["nan"] == "nan"
    assert out["inf"] == "inf"
    assert out["ok"] == 1.5
    assert out["obj"].startswith("<object")
    assert "[too deep]" in json.dumps(out["deep"])
    assert out["..."] == "[truncated]"


def test_exception_summary_without_traceback() -> None:
    assert exception_summary(ValueError("x")) == {"type": "ValueError", "message": "x", "location": ""}
