"""Pure ASGI security middleware (C-09, C-12, C-15, C-18).

Pure ASGI (not BaseHTTPMiddleware) so streamed responses and SSE pass through message by message,
never buffered. `install_security_middleware` adds them in the one correct order; use it rather than
adding them one by one. Outermost first:

    RequestId -> SecurityHeaders -> ErrorGuard -> HostCheck -> MCPAuth -> BodyLimit -> ContentType -> app

RequestId is outermost so every answer, even a rejected Host, carries the ID; SecurityHeaders wraps
every answer, including the middleware's own errors; ErrorGuard turns an exception that escaped the
app into the generic 500 envelope inside the headers layer; HostCheck runs before anything is routed
(DNS rebinding); MCPAuth runs before any body is read, so unauthenticated clients cannot stream one.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import uuid
from collections.abc import Iterable
from typing import TYPE_CHECKING

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from nightshift.config import Settings
from nightshift.contracts import ErrorCode
from nightshift.security.errors import error_response, log_unhandled
from nightshift.security.logging import request_id_var

if TYPE_CHECKING:
    from fastapi import FastAPI

    from nightshift.security.context import SecurityContext

log = logging.getLogger("nightshift.security")

REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9-]{8,64}\Z")
BODY_TIMEOUT_S = 15.0  # for the whole request body; bodies are at most a few kilobytes
# base-uri stays 'self' for pages: Angular's router needs the <base href> in index.html.
HTML_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; "
    "connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
)
API_CSP = "default-src 'none'; base-uri 'none'; frame-ancestors 'none'"
PERMISSIONS_POLICY = (
    "accelerometer=(), camera=(), geolocation=(), gyroscope=(), magnetometer=(), microphone=(), payment=(), usb=()"
)
HSTS_VALUE = "max-age=63072000; includeSubDomains"
MCP_REALM = 'Bearer realm="nightshift-mcp"'
MCP_AUTH_FAILURES_PER_IP_MIN = 20


async def _send_error(
    scope: Scope,
    receive: Receive,
    send: Send,
    status: int,
    code: ErrorCode,
    message: str | None = None,
    headers: dict[str, str] | None = None,
) -> None:
    response = error_response(status, code, message, headers=headers)
    await response(scope, receive, send)


def _path_under(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(prefix.rstrip("/") + "/")


def client_ip_from_scope(scope: Scope, trust_proxy: bool) -> str:
    """The client's IP. X-Forwarded-For is used only behind a trusted proxy, and then only its last
    hop (the address the proxy itself saw), validated as an IP address. A proxy may add its own header
    line instead of extending the client's, so all lines are read as one list (RFC 9110, 5.3)."""
    if trust_proxy:
        last = ",".join(Headers(scope=scope).getlist("x-forwarded-for")).split(",")[-1].strip()
        try:
            return str(ipaddress.ip_address(last))
        except ValueError:
            pass
    client = scope.get("client")
    if client and isinstance(client[0], str):
        return client[0][:64]
    return "unknown"


def network_of(ip: str) -> str:
    """The rate-limit key for an address. One customer usually holds a whole IPv6 /64, so its addresses
    count as one; an IPv4 address written as IPv6 counts as the IPv4 address it is."""
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if isinstance(address, ipaddress.IPv4Address):
        return str(address)
    if address.ipv4_mapped is not None:
        return str(address.ipv4_mapped)
    return str(ipaddress.ip_network((int(address) >> 64 << 64, 64)))


class RequestIdMiddleware:
    """Keeps a valid incoming X-Request-ID, otherwise makes a UUID; puts it on the response, in
    `scope["state"]["request_id"]` and in a contextvar the JSON logs and the audit log read."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        incoming = Headers(scope=scope).get("x-request-id", "")
        rid = incoming if REQUEST_ID_RE.match(incoming) else str(uuid.uuid4())
        scope.setdefault("state", {})["request_id"] = rid

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                message.setdefault("headers", [])
                MutableHeaders(scope=message)["X-Request-ID"] = rid
            await send(message)

        token = request_id_var.set(rid)
        try:
            await self.app(scope, receive, send_with_id)
        finally:
            request_id_var.reset(token)


class SecurityHeadersMiddleware:
    """Section 15 item 11 on every HTTP response: the HTML CSP for HTML, the API CSP for everything
    else, and the fixed hardening headers. Removes any Server header."""

    def __init__(self, app: ASGIApp, *, settings: Settings) -> None:
        self.app = app
        self.hsts = settings.hsts

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope.get("path", "")
        no_store = _path_under(path, "/api") or _path_under(path, "/mcp")

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                message.setdefault("headers", [])
                headers = MutableHeaders(scope=message)
                content_type = headers.get("content-type", "").lower()
                headers["Content-Security-Policy"] = HTML_CSP if content_type.startswith("text/html") else API_CSP
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Referrer-Policy"] = "no-referrer"
                headers["Permissions-Policy"] = PERMISSIONS_POLICY
                headers["Cross-Origin-Opener-Policy"] = "same-origin"
                headers["Cross-Origin-Embedder-Policy"] = "require-corp"  # the web app loads only its own files
                headers["Cross-Origin-Resource-Policy"] = "same-origin"
                headers["X-Frame-Options"] = "DENY"
                if no_store or message["status"] >= 400:
                    headers["Cache-Control"] = "no-store"
                if self.hsts:
                    headers["Strict-Transport-Security"] = HSTS_VALUE
                if "server" in headers:
                    del headers["server"]
            await send(message)

        await self.app(scope, receive, send_with_headers)


class ErrorGuardMiddleware:
    """Last line for exceptions that escaped the app's handlers: log type, message and location and
    answer the generic 500 envelope. If the response had already started (a stream), the connection
    is closed instead. The exception is not re-raised, so the server never prints a traceback."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def tracking_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, tracking_send)
        except Exception as exc:  # noqa: BLE001 - this is the catch-all that keeps internals out of responses
            log_unhandled(exc, method=str(scope.get("method", "")), path=str(scope.get("path", "")))
            if not started:
                await _send_error(scope, receive, send, 500, "internal")


def host_without_port(raw: str) -> str | None:
    """Lower-case host from a Host header, without the port; None when malformed."""
    host = raw.strip().lower()
    if not host:
        return None
    if host.startswith("["):
        end = host.find("]")
        if end == -1:
            return None
        rest = host[end + 1 :]
        if rest and not (rest.startswith(":") and rest[1:].isdigit()):
            return None
        return host[: end + 1]
    if host.count(":") > 1:
        return None
    name, _, port = host.partition(":")
    if _ and not port.isdigit():
        return None
    return name or None


class HostCheckMiddleware:
    """400 for a Host header (without its port) not in the allow-list (C-18, DNS rebinding, T-06)."""

    def __init__(self, app: ASGIApp, *, allowed_hosts: Iterable[str]) -> None:
        self.app = app
        self.allowed = frozenset(h.strip().lower() for h in allowed_hosts)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        values = [v for k, v in scope.get("headers", []) if k.lower() == b"host"]
        host = host_without_port(values[0].decode("latin-1")) if len(values) == 1 else None
        if host is not None and host in self.allowed:
            await self.app(scope, receive, send)
            return
        log.warning(
            "request with a host that is not allowed",
            extra={"host": values[0][:100].decode("latin-1") if values else ""},
        )
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        await _send_error(scope, receive, send, 400, "validation_error", "Invalid Host header.")


class PayloadTooLargeError(Exception):
    """Raised into the app from `receive` when the streamed body passes the limit."""


class SlowBodyError(Exception):
    """Raised into the app from `receive` when the body does not arrive in time."""


class BodyLimitMiddleware:
    """413 `payload_too_large` for bodies over `max_bytes`, by Content-Length up front or by counting
    the streamed bytes (chunked bodies have no Content-Length), and 408 for a body that has not arrived
    after `timeout_s`. Whatever the app answers once a limit is passed is replaced by that error. A
    request with both Content-Length and Transfer-Encoding is refused and its connection closed: a proxy
    that measures the body the other way could be made to smuggle a second request."""

    def __init__(self, app: ASGIApp, *, max_bytes: int, timeout_s: float = BODY_TIMEOUT_S) -> None:
        if max_bytes < 1:
            raise ValueError("max_bytes must be positive")
        self.app = app
        self.max_bytes = max_bytes
        self.timeout_s = timeout_s

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        length = headers.get("content-length")
        if length is not None:
            if "transfer-encoding" in headers:
                message = "Send Content-Length or Transfer-Encoding, not both."
                await _send_error(scope, receive, send, 400, "validation_error", message, {"Connection": "close"})
                return
            if not (length.isascii() and length.isdigit()) or len(length) > 18:
                await _send_error(scope, receive, send, 400, "validation_error", "Invalid Content-Length header.")
                return
            if int(length) > self.max_bytes:
                await _send_error(scope, receive, send, 413, "payload_too_large")
                return

        received = 0
        exceeded = False
        late = False
        complete = False
        started = False
        clock = asyncio.get_running_loop().time
        deadline = clock() + self.timeout_s

        async def counting_receive() -> Message:
            nonlocal received, exceeded, late, complete
            if complete:  # only the disconnect is left; a stream may wait for it for a long time
                return await receive()
            try:
                async with asyncio.timeout_at(deadline):
                    message = await receive()
            except TimeoutError:
                late = True
                raise SlowBodyError from None
            complete = not message.get("more_body", False)
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    exceeded = True
                    raise PayloadTooLargeError
            return message

        async def guarded_send(message: Message) -> None:
            nonlocal started
            if exceeded or late:
                return
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counting_receive, guarded_send)
        except Exception:
            if not (exceeded or late):
                raise
        if exceeded and not started:
            await _send_error(scope, receive, send, 413, "payload_too_large")
        elif late and not started:
            message = "The request body took too long to arrive."
            await _send_error(scope, receive, send, 408, "validation_error", message, {"Connection": "close"})


def _is_json(content_type: str) -> bool:
    media, _, params = content_type.partition(";")
    if media.strip().lower() != "application/json":
        return False
    for param in params.split(";"):
        name, _, value = param.partition("=")
        if name.strip().lower() == "charset" and value.strip().strip('"').lower() not in ("utf-8", "utf8"):
            return False
    return True


class ContentTypeMiddleware:
    """415 `unsupported_media_type` for a request under /api that has a body which is not
    `application/json` (UTF-8). /mcp is not under /api: the MCP SDK checks its own content types."""

    def __init__(self, app: ASGIApp, *, prefix: str = "/api") -> None:
        self.app = app
        self.prefix = prefix

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and _path_under(scope.get("path", ""), self.prefix):
            headers = Headers(scope=scope)
            has_body = headers.get("content-length", "0") != "0" or "transfer-encoding" in headers
            if has_body and not _is_json(headers.get("content-type", "")):
                await _send_error(scope, receive, send, 415, "unsupported_media_type")
                return
        await self.app(scope, receive, send)


class MCPAuthMiddleware:
    """Bearer-key authentication for the MCP mount (C-09, T-04).

    A missing or wrong key gets 401 with `WWW-Authenticate: Bearer realm="nightshift-mcp"` and an
    `mcp.auth_failed` audit entry that records at most the first 8 characters of what was sent.
    Failures are limited per client IP (which also bounds audit volume); valid keys are limited per
    key (`settings.rate_mcp_per_key` per minute). The key name is put in `scope["state"]["mcp_key"]`.
    """

    def __init__(self, app: ASGIApp, *, security: SecurityContext, prefix: str = "/mcp") -> None:
        self.app = app
        self.security = security
        self.prefix = prefix

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not _path_under(scope.get("path", ""), self.prefix):
            await self.app(scope, receive, send)
            return
        ctx = self.security
        ip = client_ip_from_scope(scope, ctx.settings.trust_proxy)
        scheme, _, token = Headers(scope=scope).get("authorization", "").partition(" ")
        token = token.strip()
        name = ctx.keys.verify(token) if scheme.lower() == "bearer" and token else None
        if name is None:
            network = network_of(ip)
            allowed, retry = ctx.limiter.hit("mcp_auth_fail_ip", network, MCP_AUTH_FAILURES_PER_IP_MIN, 60)
            if not allowed:
                ctx.note_rate_limited(
                    "mcp_auth_fail_ip", network, actor="anonymous", role="none", client_ip=ip, window_s=60
                )
                await _send_error(scope, receive, send, 429, "rate_limited", headers={"Retry-After": str(retry)})
                return
            ctx.record(
                "mcp.auth_failed",
                actor="anonymous",
                role="none",
                outcome="failure",
                target=self.prefix,
                details={"reason": "invalid" if token else "missing", "presented_prefix": token[:8] or None},
                client_ip=ip,
            )
            challenge = MCP_REALM + (', error="invalid_token"' if token else "")
            await _send_error(
                scope,
                receive,
                send,
                401,
                "unauthenticated",
                "A valid MCP key is required.",
                {"WWW-Authenticate": challenge},
            )
            return
        allowed, retry = ctx.limiter.hit("mcp_key", name, ctx.settings.rate_mcp_per_key, 60)
        if not allowed:
            ctx.note_rate_limited("mcp_key", name, actor=name, role="mcp", client_ip=ip, window_s=60)
            await _send_error(scope, receive, send, 429, "rate_limited", headers={"Retry-After": str(retry)})
            return
        scope.setdefault("state", {})["mcp_key"] = name
        await self.app(scope, receive, send)


def install_security_middleware(app: FastAPI, security: SecurityContext) -> None:
    """Add every security middleware in the documented order (innermost first, as Starlette wraps)."""
    settings = security.settings
    app.add_middleware(ContentTypeMiddleware)
    app.add_middleware(BodyLimitMiddleware, max_bytes=settings.max_body_bytes)
    app.add_middleware(MCPAuthMiddleware, security=security)
    app.add_middleware(HostCheckMiddleware, allowed_hosts=settings.allowed_hosts)
    app.add_middleware(ErrorGuardMiddleware)
    app.add_middleware(SecurityHeadersMiddleware, settings=settings)
    app.add_middleware(RequestIdMiddleware)
