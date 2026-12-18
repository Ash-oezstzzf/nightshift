"""A small FastAPI app wired exactly as the real API must be: the security middleware, the error
handlers, the auth and audit routers under /api/v1, a few dummy routes per role, an HTML page, a
stream and a fake MCP mount. Requests go through httpx's ASGITransport to https://127.0.0.1."""

from __future__ import annotations

import io
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Annotated, Any

import httpx
import pytest
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.types import Receive, Scope, Send

from nightshift.config import Settings
from nightshift.security import (
    ApiError,
    SecurityContext,
    audit_router,
    auth_router,
    build_security,
    csrf_protect,
    install_error_handlers,
    install_security_middleware,
    rate_limit,
    require_role,
)
from nightshift.security.sessions import Session

PASSWORDS = {
    "vera": "viewer-password-123",
    "otto": "operator-password-123",
    "alma": "approver-password-123",
}
ROLES_BY_USER = {"vera": "viewer", "otto": "operator", "alma": "approver"}
BASE_URL = "https://127.0.0.1"
CLIENT_IP = "203.0.113.7"


class FakeClock:
    """Injected wall and monotonic clock: tests move time explicitly."""

    def __init__(self, start: float = 1_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class NoteBody(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    note: str = Field(max_length=20)
    count: int = Field(ge=1, le=5)


def make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "users_file": tmp_path / "users.json",
        "mcp_keys_file": tmp_path / "keys.json",
        "audit_log": tmp_path / "audit.jsonl",
        "max_body_bytes": 1024,
        "rate_login_per_ip": 10,
        "rate_mcp_per_key": 5,
    }
    values.update(overrides)
    return Settings(**values)


async def fake_mcp(scope: Scope, receive: Receive, send: Send) -> None:
    """Stands in for the MCP SDK app: echoes the authenticated key name."""
    body = f'{{"key": "{scope["state"].get("mcp_key")}"}}'.encode()
    await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]})
    await send({"type": "http.response.body", "body": body})


def build_app(ctx: SecurityContext) -> FastAPI:
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    app.state.security = ctx
    install_error_handlers(app)
    install_security_middleware(app, ctx)
    app.include_router(auth_router(), prefix="/api/v1")
    app.include_router(audit_router(), prefix="/api/v1")

    @app.get("/api/v1/viewer")
    def viewer_route(session: Annotated[Session, Depends(require_role("viewer"))]) -> dict[str, str]:
        return {"user": session.username}

    @app.post("/api/v1/operator", dependencies=[Depends(csrf_protect)])
    def operator_route(session: Annotated[Session, Depends(require_role("operator"))]) -> dict[str, str]:
        return {"user": session.username}

    @app.post("/api/v1/approver", dependencies=[Depends(csrf_protect)])
    def approver_route(session: Annotated[Session, Depends(require_role("approver"))]) -> dict[str, str]:
        return {"user": session.username}

    @app.post("/api/v1/echo")
    def echo(body: NoteBody) -> dict[str, Any]:
        return body.model_dump()

    @app.post("/api/v1/upload")
    async def upload(request: Request) -> dict[str, int]:
        return {"size": len(await request.body())}

    @app.get("/api/v1/limited", dependencies=[Depends(rate_limit("tiny", lambda s: 2, 60))])
    def limited() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/api/v1/limited-ip", dependencies=[Depends(rate_limit("tiny_ip", lambda s: 1, 60, per="ip"))])
    def limited_ip() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/api/v1/boom")
    def boom() -> None:
        raise RuntimeError(r"secret detail C:\internal\path.py password=hunter2")

    @app.get("/api/v1/busy")
    def busy() -> None:
        raise ApiError(409, "busy")

    @app.get("/api/v1/teapot")
    def teapot() -> None:
        raise HTTPException(status_code=418, detail="internal detail that must not leak")

    @app.get("/api/v1/unavailable")
    def unavailable() -> None:
        raise HTTPException(status_code=503, detail="db at 10.0.0.5 down")

    @app.get("/api/v1/stream")
    def stream() -> StreamingResponse:
        def chunks() -> Iterator[bytes]:
            yield b"data: one\n\n"
            yield b"data: two\n\n"

        return StreamingResponse(chunks(), media_type="text/event-stream")

    @app.get("/")
    def index() -> HTMLResponse:
        return HTMLResponse("<!doctype html><title>Nightshift</title>", headers={"Server": "leaky/1.0"})

    app.mount("/mcp", fake_mcp)
    return app


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def security(settings: Settings, clock: FakeClock) -> SecurityContext:
    ctx = build_security(settings, clock=clock, stderr=io.StringIO())
    for name, password in PASSWORDS.items():
        ctx.users.add(name, ROLES_BY_USER[name], password)
    return ctx


@pytest.fixture
def app(security: SecurityContext) -> FastAPI:
    return build_app(security)


def make_client(app: FastAPI, ip: str = CLIENT_IP) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False, client=(ip, 50000))
    return httpx.AsyncClient(transport=transport, base_url=BASE_URL)


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with make_client(app) as c:
        yield c


async def login(client: httpx.AsyncClient, username: str, password: str | None = None) -> dict[str, Any]:
    """Sign in and return the SessionInfo JSON; the cookie stays in the client's jar."""
    r = await client.post(
        "/api/v1/auth/login", json={"username": username, "password": password or PASSWORDS[username]}
    )
    assert r.status_code == 200, r.text
    data: dict[str, Any] = r.json()
    return data


def audit_actions(ctx: SecurityContext) -> list[str]:
    return [e.action for e in ctx.audit.tail(1000)]
