"""Middleware units: the error guard, Host parsing, client IP and the install order."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from starlette.types import Message, Receive, Scope, Send

from nightshift.config import Settings
from nightshift.security.logging import get_request_id
from nightshift.security.middleware import (
    BodyLimitMiddleware,
    ContentTypeMiddleware,
    ErrorGuardMiddleware,
    HostCheckMiddleware,
    MCPAuthMiddleware,
    RequestIdMiddleware,
    SecurityHeadersMiddleware,
    client_ip_from_scope,
    host_without_port,
)


async def _crash_before_start(scope: Scope, receive: Receive, send: Send) -> None:
    raise RuntimeError("secret internals")


async def _crash_mid_stream(scope: Scope, receive: Receive, send: Send) -> None:
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"partial", "more_body": True})
    raise RuntimeError("secret internals")


def _client(app: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://127.0.0.1")


async def test_c16_error_guard_answers_500_envelope() -> None:
    async with _client(RequestIdMiddleware(ErrorGuardMiddleware(_crash_before_start))) as c:
        r = await c.get("/api/v1/x")
    assert r.status_code == 500
    assert r.json()["error"]["code"] == "internal"
    assert r.json()["error"]["request_id"] == r.headers["x-request-id"]
    assert "secret" not in r.text


async def test_c16_error_guard_does_not_reraise_after_stream_started() -> None:
    """Mid-stream the response cannot change: the guard logs and returns, the server closes the connection."""
    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "http.request", "body": b""}

    async def send(message: Message) -> None:
        sent.append(message)

    await ErrorGuardMiddleware(_crash_mid_stream)(
        {"type": "http", "path": "/s", "method": "GET", "headers": []}, receive, send
    )
    assert [m["type"] for m in sent] == ["http.response.start", "http.response.body"]
    assert sent[-1]["more_body"] is True


async def test_non_http_scopes_pass_through() -> None:
    seen: list[str] = []

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        seen.append(scope["type"])

    settings = Settings()
    wrapped = RequestIdMiddleware(
        SecurityHeadersMiddleware(
            ErrorGuardMiddleware(
                HostCheckMiddleware(BodyLimitMiddleware(ContentTypeMiddleware(app), max_bytes=10), allowed_hosts=["x"])
            ),
            settings=settings,
        )
    )

    async def receive() -> Message:
        return {"type": "lifespan.startup"}

    async def send(message: Message) -> None:
        return None

    await wrapped({"type": "lifespan"}, receive, send)
    assert seen == ["lifespan"]


async def test_c18_websocket_with_foreign_host_is_closed() -> None:
    sent: list[Message] = []

    async def app(scope: Scope, receive: Receive, send: Send) -> None:  # pragma: no cover - must not run
        raise AssertionError("reached the app")

    async def receive() -> Message:
        return {"type": "websocket.connect"}

    async def send(message: Message) -> None:
        sent.append(message)

    guard = HostCheckMiddleware(app, allowed_hosts=["127.0.0.1"])
    await guard({"type": "websocket", "headers": [(b"host", b"evil.example")], "path": "/ws"}, receive, send)
    assert sent == [{"type": "websocket.close", "code": 1008}]


async def test_c18_two_host_headers_are_refused() -> None:
    sent: list[Message] = []

    async def app(scope: Scope, receive: Receive, send: Send) -> None:  # pragma: no cover - must not run
        raise AssertionError("reached the app")

    async def receive() -> Message:
        return {"type": "http.request", "body": b""}

    async def send(message: Message) -> None:
        sent.append(message)

    guard = HostCheckMiddleware(app, allowed_hosts=["127.0.0.1"])
    scope = {"type": "http", "method": "GET", "path": "/", "headers": [(b"host", b"127.0.0.1"), (b"host", b"evil")]}
    await guard(scope, receive, send)
    assert sent[0]["status"] == 400


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("127.0.0.1", "127.0.0.1"),
        ("127.0.0.1:8000", "127.0.0.1"),
        ("LocalHost", "localhost"),
        ("[::1]:8000", "[::1]"),
        ("[::1]", "[::1]"),
        ("[::1]x", None),
        ("[::1", None),
        ("::1", None),
        ("host:", None),
        ("host:12a", None),
        ("", None),
        (":80", None),
    ],
)
def test_c18_host_without_port(raw: str, expected: str | None) -> None:
    assert host_without_port(raw) == expected


def test_client_ip_from_scope() -> None:
    scope: dict[str, Any] = {
        "type": "http",
        "headers": [(b"x-forwarded-for", b"10.0.0.1, 2001:db8::1")],
        "client": None,
    }
    assert client_ip_from_scope(scope, trust_proxy=False) == "unknown"
    assert client_ip_from_scope(scope, trust_proxy=True) == "2001:db8::1"
    scope["client"] = ("192.0.2.1", 5)
    assert client_ip_from_scope(scope, trust_proxy=False) == "192.0.2.1"


def test_body_limit_must_be_positive() -> None:
    with pytest.raises(ValueError, match="positive"):
        BodyLimitMiddleware(_crash_before_start, max_bytes=0)


async def test_body_limit_reraises_unrelated_errors() -> None:
    wrapped = BodyLimitMiddleware(_crash_before_start, max_bytes=100)
    async with _client(ErrorGuardMiddleware(wrapped)) as c:
        r = await c.get("/x")
    assert r.status_code == 500


async def test_c17_request_id_contextvar_is_set_during_request_and_reset_after() -> None:
    seen: list[str | None] = []

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        seen.append(get_request_id())
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async with _client(RequestIdMiddleware(app)) as c:
        r = await c.get("/", headers={"X-Request-ID": "fixed-request-id"})
    assert seen == ["fixed-request-id"]
    assert r.headers["x-request-id"] == "fixed-request-id"
    assert get_request_id() is None


def test_install_order(app: FastAPI) -> None:
    """Outermost first, as SPEC section 15 and the module docstring describe."""
    order: list[object] = [m.cls for m in app.user_middleware]
    assert order == [
        RequestIdMiddleware,
        SecurityHeadersMiddleware,
        ErrorGuardMiddleware,
        HostCheckMiddleware,
        MCPAuthMiddleware,
        BodyLimitMiddleware,
        ContentTypeMiddleware,
    ]
