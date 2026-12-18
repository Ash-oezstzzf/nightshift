"""The error envelope for every failure, without internals (C-16; T-15)."""

from __future__ import annotations

import io
import json
import logging

import httpx
import pytest

from nightshift.security.errors import ApiError, error_response, field_path, validation_fields
from nightshift.security.logging import JsonFormatter

LEAKS = ("Traceback", "RuntimeError", "hunter2", "internal", "C:\\", "path.py", "10.0.0.5", ".py")


def assert_envelope(r: httpx.Response, status: int, code: str) -> dict[str, object]:
    assert r.status_code == status
    assert r.headers["content-type"].startswith("application/json")
    body = r.json()
    assert set(body) == {"error"}
    err = body["error"]
    assert set(err) == {"code", "message", "request_id", "fields"}
    assert err["code"] == code
    assert err["request_id"] == r.headers["x-request-id"]
    return dict(err)


async def test_c16_unknown_exception_is_generic_500(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.ERROR, logger="nightshift.errors"):
        r = await client.get("/api/v1/boom")
    err = assert_envelope(r, 500, "internal")
    assert err["message"] == "Something went wrong. Try again later."
    for leak in LEAKS:
        if leak != "internal":
            assert leak not in r.text
    # It is logged (type, message, location), with the request ID, and without a traceback.
    record = next(rec for rec in caplog.records if rec.name == "nightshift.errors")
    line = json.loads(JsonFormatter(debug=False).format(record))
    assert line["exception"]["type"] == "RuntimeError"
    assert "conftest.py" in line["exception"]["location"]
    assert "traceback" not in line
    assert line["path"] == "/api/v1/boom"


async def test_c16_api_error_keeps_code_and_safe_message(client: httpx.AsyncClient) -> None:
    err = assert_envelope(await client.get("/api/v1/busy"), 409, "busy")
    assert str(err["message"]).startswith("Something else is running")


async def test_c16_http_exception_detail_is_never_shown(client: httpx.AsyncClient) -> None:
    r = await client.get("/api/v1/teapot")
    assert_envelope(r, 418, "validation_error")
    assert "internal detail" not in r.text
    r = await client.get("/api/v1/unavailable")
    assert_envelope(r, 503, "internal")
    assert "10.0.0.5" not in r.text


async def test_c16_unknown_route_is_404_envelope(client: httpx.AsyncClient) -> None:
    err = assert_envelope(await client.get("/api/v1/does-not-exist"), 404, "not_found")
    assert err["message"] == "Not found."


async def test_c16_wrong_method_is_405_envelope(client: httpx.AsyncClient) -> None:
    r = await client.delete("/api/v1/viewer")
    assert_envelope(r, 405, "not_found")
    assert "allow" in r.headers


async def test_c16_validation_errors_name_fields_without_echoing_input(client: httpx.AsyncClient) -> None:
    secret_input = "SECRET-INPUT-VALUE-0123456789"
    r = await client.post("/api/v1/echo", json={"note": secret_input, "count": 99, "evil<script>": 1})
    err = assert_envelope(r, 422, "validation_error")
    fields = err["fields"]
    assert isinstance(fields, dict)
    assert fields["body.note"] == "Too long."
    assert fields["body.count"] == "Too large."
    assert fields["body.?"] == "Unknown field."
    assert secret_input not in r.text
    assert "<script>" not in r.text


async def test_c16_invalid_json_is_validation_error(client: httpx.AsyncClient) -> None:
    r = await client.post("/api/v1/echo", content=b'{"note": ', headers={"content-type": "application/json"})
    err = assert_envelope(r, 422, "validation_error")
    assert "Invalid JSON." in dict(err["fields"]).values()  # type: ignore[call-overload]


async def test_c16_strict_types(client: httpx.AsyncClient) -> None:
    r = await client.post("/api/v1/echo", json={"note": 5, "count": "3"})
    err = assert_envelope(r, 422, "validation_error")
    assert err["fields"] == {"body.note": "Must be a string.", "body.count": "Must be an integer."}


def test_c16_field_messages_fall_back_safely() -> None:
    fields = validation_fields(
        [
            {"loc": ("body", "a"), "type": "uuid_type", "msg": "secret", "input": "secret"},
            {"loc": ("body", "b"), "type": "value_error", "msg": "Value error, secret", "input": "secret"},
            {"loc": ("body", "a"), "type": "missing"},
            {"loc": (), "type": "missing"},
        ]
    )
    assert fields == {"body.a": "Wrong type.", "body.b": "Invalid value.", "?": "Field required."}
    assert field_path(("body", 0, "x y")) == "body.0.?"


def test_c16_api_error_defaults() -> None:
    exc = ApiError(429, "rate_limited", headers={"Retry-After": "5"})
    assert exc.message == "Too many requests. Try again later."
    assert exc.headers == {"Retry-After": "5"}
    r = error_response(400, "validation_error", request_id="req-1")
    assert json.loads(bytes(r.body))["error"]["request_id"] == "req-1"


def test_c16_request_id_generated_outside_requests() -> None:
    r = error_response(500, "internal")
    rid = json.loads(bytes(r.body))["error"]["request_id"]
    assert len(rid) == 36


def test_c17_debug_formatter_adds_traceback() -> None:
    try:
        raise ValueError("boom")
    except ValueError as exc:
        record = logging.LogRecord("t", logging.ERROR, __file__, 1, "failed", None, (type(exc), exc, exc.__traceback__))
    stream = io.StringIO()
    stream.write(JsonFormatter(debug=True).format(record))
    line = json.loads(stream.getvalue())
    assert "Traceback" in line["traceback"]


async def test_c16_fallback_handler_without_the_guard_middleware() -> None:
    """install_error_handlers alone (no middleware) still answers unknown exceptions with the envelope."""
    from fastapi import FastAPI

    from nightshift.security import install_error_handlers

    bare = FastAPI()
    install_error_handlers(bare)

    @bare.get("/boom")
    def boom() -> None:
        raise RuntimeError("hidden")

    transport = httpx.ASGITransport(app=bare, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="https://127.0.0.1") as c:
        r = await c.get("/boom")
    assert r.status_code == 500
    assert r.json()["error"]["code"] == "internal"
    assert "hidden" not in r.text
