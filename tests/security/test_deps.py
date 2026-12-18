"""Session, role and rate-limit dependencies (C-04, C-06; T-30)."""

from __future__ import annotations

from dataclasses import replace
from typing import Annotated

import httpx
import pytest
from fastapi import Depends, FastAPI

from nightshift.security import SecurityContext, install_error_handlers, require_role
from nightshift.security.deps import client_ip, get_security
from tests.security.conftest import FakeClock, audit_actions, login, make_client


@pytest.mark.parametrize(
    ("user", "viewer", "operator", "approver"),
    [
        ("vera", 200, 403, 403),
        ("otto", 200, 200, 403),
        ("alma", 200, 200, 200),
    ],
)
async def test_c06_roles_are_ordered(
    client: httpx.AsyncClient, user: str, viewer: int, operator: int, approver: int
) -> None:
    info = await login(client, user)
    headers = {"X-CSRF-Token": info["csrf_token"]}
    assert (await client.get("/api/v1/viewer")).status_code == viewer
    assert (await client.post("/api/v1/operator", headers=headers)).status_code == operator
    assert (await client.post("/api/v1/approver", headers=headers)).status_code == approver


@pytest.mark.parametrize("path", ["/api/v1/viewer", "/api/v1/auth/session", "/api/v1/audit"])
async def test_c06_no_session_is_401(client: httpx.AsyncClient, path: str) -> None:
    r = await client.get(path)
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "unauthenticated"


async def test_c06_garbage_cookie_is_401(client: httpx.AsyncClient) -> None:
    client.cookies.set("__Host-ns_session", "../../etc/passwd", domain="127.0.0.1")
    assert (await client.get("/api/v1/viewer")).status_code == 401


async def test_c06_denial_is_403_and_audited(client: httpx.AsyncClient, security: SecurityContext) -> None:
    info = await login(client, "vera")
    r = await client.post("/api/v1/approver", headers={"X-CSRF-Token": info["csrf_token"]})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "forbidden"
    entry = security.audit.tail(1)[0]
    assert entry.action == "authz.denied"
    assert entry.actor == "vera"
    assert entry.role == "viewer"
    assert entry.target == "/api/v1/approver"
    assert entry.details == {"method": "POST", "required_role": "approver"}


def test_c06_unknown_role_is_a_programming_error() -> None:
    with pytest.raises(ValueError, match="unknown role"):
        require_role("admin")  # type: ignore[arg-type]


async def test_c05_disabling_a_user_ends_their_sessions(client: httpx.AsyncClient, security: SecurityContext) -> None:
    await login(client, "otto")
    security.disable_user("otto")
    assert (await client.get("/api/v1/viewer")).status_code == 401


async def test_c05_password_change_ends_sessions(client: httpx.AsyncClient, security: SecurityContext) -> None:
    await login(client, "otto")
    security.set_user_password("otto", "a-brand-new-password")
    assert (await client.get("/api/v1/viewer")).status_code == 401
    await login(client, "otto", "a-brand-new-password")


async def test_c05_password_change_by_another_process_ends_sessions(
    client: httpx.AsyncClient, security: SecurityContext
) -> None:
    """The CLI changes the file; the API's store reloads it and the credential tag no longer matches."""
    from nightshift.security.users import UserStore

    await login(client, "otto")
    assert security.settings.users_file is not None
    UserStore(security.settings.users_file).set_password("otto", "changed-by-the-cli")
    assert (await client.get("/api/v1/viewer")).status_code == 401
    assert len(security.sessions) == 0


async def test_c04_per_user_rate_limit(client: httpx.AsyncClient, security: SecurityContext, clock: FakeClock) -> None:
    await login(client, "vera")
    assert (await client.get("/api/v1/limited")).status_code == 200
    assert (await client.get("/api/v1/limited")).status_code == 200
    r = await client.get("/api/v1/limited")
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "rate_limited"
    assert r.headers["retry-after"] == "60"
    await client.get("/api/v1/limited")
    assert audit_actions(security).count("rate_limited") == 1  # audited once per window
    clock.advance(60)
    assert (await client.get("/api/v1/limited")).status_code == 200


async def test_c04_per_ip_rate_limit(app: FastAPI) -> None:
    async with make_client(app, ip="192.0.2.10") as c:
        assert (await c.get("/api/v1/limited-ip")).status_code == 200
        assert (await c.get("/api/v1/limited-ip")).status_code == 429
    async with make_client(app, ip="192.0.2.11") as c:
        assert (await c.get("/api/v1/limited-ip")).status_code == 200


async def test_client_ip_uses_forwarded_for_only_when_trusted(app: FastAPI, security: SecurityContext) -> None:
    async with make_client(app, ip="192.0.2.20") as c:
        headers = {"X-Forwarded-For": "10.1.1.1, 192.0.2.99"}
        assert (await c.get("/api/v1/limited-ip", headers=headers)).status_code == 200
        assert (await c.get("/api/v1/limited-ip", headers=headers)).status_code == 429  # same real IP
        security.settings = replace(security.settings, trust_proxy=True)
        # Behind a trusted proxy the last hop counts, a new address here.
        assert (await c.get("/api/v1/limited-ip", headers=headers)).status_code == 200
        bad = {"X-Forwarded-For": "not-an-ip"}
        assert (await c.get("/api/v1/limited-ip", headers=bad)).status_code == 429  # falls back to the peer


async def test_c06_missing_security_context_fails_closed() -> None:
    bare = FastAPI()
    install_error_handlers(bare)

    @bare.get("/x")
    def x(ctx: Annotated[object, Depends(get_security)]) -> dict[str, str]:
        return {"ip": "never"}

    async with make_client(bare) as c:
        r = await c.get("/x")
    assert r.status_code == 500
    assert r.json()["error"]["code"] == "internal"


def test_client_ip_without_security_context() -> None:
    from starlette.requests import Request

    bare = FastAPI()
    scope = {"type": "http", "app": bare, "headers": [], "client": ("192.0.2.5", 1), "method": "GET", "path": "/"}
    assert client_ip(Request(scope)) == "192.0.2.5"
