"""Login, logout and the session route (C-02, C-05; T-01, T-03, T-19)."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from nightshift.security import SecurityContext
from nightshift.security import passwords as passwords_module
from nightshift.security import routes as routes_module
from nightshift.security.audit import AuditError
from nightshift.security.routes import LOCK_AFTER, LOCK_WINDOW_S, LOGIN_FAILED_MESSAGE
from tests.security.conftest import PASSWORDS, FakeClock, audit_actions, login, make_client

LOGIN = "/api/v1/auth/login"


async def test_c05_login_sets_hardened_cookie_and_returns_session(client: httpx.AsyncClient) -> None:
    r = await client.post(LOGIN, json={"username": "otto", "password": PASSWORDS["otto"]})
    assert r.status_code == 200
    body = r.json()
    assert body["user"] == {"username": "otto", "role": "operator"}
    assert len(body["csrf_token"]) >= 40
    cookie = r.headers["set-cookie"]
    assert cookie.startswith("__Host-ns_session=")
    lowered = cookie.lower()
    for part in ("httponly", "samesite=strict", "path=/", "secure", "max-age=43200"):
        assert part in lowered
    assert "domain" not in lowered
    s = await client.get("/api/v1/auth/session")
    assert s.status_code == 200
    assert s.json() == body


async def test_c05_plain_cookie_name_when_not_secure(app: FastAPI, security: SecurityContext) -> None:
    from dataclasses import replace

    security.settings = replace(security.settings, cookie_secure=False, env="development")
    async with make_client(app) as c:
        r = await c.post(LOGIN, json={"username": "vera", "password": PASSWORDS["vera"]})
    assert r.status_code == 200
    assert r.headers["set-cookie"].startswith("ns_session=")
    assert "secure" not in r.headers["set-cookie"].lower()


async def test_c02_login_audited_without_password(client: httpx.AsyncClient, security: SecurityContext) -> None:
    await login(client, "alma")
    entry = security.audit.tail(1)[0]
    assert entry.action == "auth.login"
    assert entry.actor == "alma"
    assert entry.role == "approver"
    assert entry.outcome == "success"
    assert entry.client_ip == "203.0.113.7"
    assert entry.request_id
    raw = security.settings.audit_log.read_text(encoding="utf-8")
    assert PASSWORDS["alma"] not in raw


@pytest.mark.parametrize(
    ("username", "password", "reason"),
    [
        ("otto", "wrong-password-123", "wrong_password"),
        ("nobody", "whatever-password", "unknown_user"),
    ],
)
async def test_c02_every_failure_is_one_generic_401(
    client: httpx.AsyncClient, security: SecurityContext, username: str, password: str, reason: str
) -> None:
    r = await client.post(LOGIN, json={"username": username, "password": password})
    assert r.status_code == 401
    err = r.json()["error"]
    assert err["code"] == "unauthenticated"
    assert err["message"] == LOGIN_FAILED_MESSAGE
    assert "set-cookie" not in r.headers
    entry = security.audit.tail(1)[0]
    assert entry.action == "auth.login_failed"
    assert entry.outcome == "failure"
    assert entry.details == {"reason": reason}
    assert password not in security.settings.audit_log.read_text(encoding="utf-8")


async def test_c02_disabled_user_gets_the_same_401(client: httpx.AsyncClient, security: SecurityContext) -> None:
    security.users.disable("vera")
    r = await client.post(LOGIN, json={"username": "vera", "password": PASSWORDS["vera"]})
    assert r.status_code == 401
    assert r.json()["error"]["message"] == LOGIN_FAILED_MESSAGE
    assert security.audit.tail(1)[0].details == {"reason": "disabled"}


async def test_c02_dummy_hash_is_used_for_unknown_users(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unknown users still cost one scrypt check (against the dummy hash): no timing oracle."""
    seen: list[str | None] = []
    real = passwords_module.verify_password

    def spy(password: str, stored: str | None) -> bool:
        seen.append(stored)
        return real(password, stored)

    monkeypatch.setattr(routes_module, "verify_password", spy)
    await client.post(LOGIN, json={"username": "ghost", "password": "anything-at-all"})
    await client.post(LOGIN, json={"username": "otto", "password": "wrong-password-123"})
    assert seen[0] is None  # verify_password(pw, None) runs scrypt against the dummy hash
    assert seen[1] is not None and seen[1].startswith("scrypt$")


async def test_c02_username_lockout_after_repeated_failures(
    client: httpx.AsyncClient, security: SecurityContext, clock: FakeClock
) -> None:
    for _ in range(LOCK_AFTER):
        r = await client.post(LOGIN, json={"username": "otto", "password": "wrong-password-123"})
        assert r.status_code == 401
    # Locked: even the right password fails, with the same generic message.
    r = await client.post(LOGIN, json={"username": "otto", "password": PASSWORDS["otto"]})
    assert r.status_code == 401
    assert r.json()["error"]["message"] == LOGIN_FAILED_MESSAGE
    assert security.audit.tail(1)[0].details == {"reason": "locked"}
    clock.advance(LOCK_WINDOW_S + 1)
    await login(client, "otto")


async def test_c02_success_clears_failure_count(client: httpx.AsyncClient) -> None:
    for _ in range(LOCK_AFTER - 1):
        await client.post(LOGIN, json={"username": "otto", "password": "wrong-password-123"})
    await login(client, "otto")
    for _ in range(LOCK_AFTER - 1):
        await client.post(LOGIN, json={"username": "otto", "password": "wrong-password-123"})
    await login(client, "otto")


async def test_c02_login_rate_limited_per_ip(app: FastAPI, security: SecurityContext, clock: FakeClock) -> None:
    limit = security.settings.rate_login_per_ip
    async with make_client(app, ip="198.51.100.1") as c:
        for i in range(limit):
            r = await c.post(LOGIN, json={"username": f"user{i}", "password": "nope-nope"})
            assert r.status_code == 401
        r = await c.post(LOGIN, json={"username": "otto", "password": PASSWORDS["otto"]})
        assert r.status_code == 429
        assert r.json()["error"]["code"] == "rate_limited"
        assert 1 <= int(r.headers["retry-after"]) <= 60
    async with make_client(app, ip="198.51.100.2") as other:
        await login(other, "otto")  # another IP is not affected
    assert "rate_limited" in audit_actions(security)
    clock.advance(61)
    async with make_client(app, ip="198.51.100.1") as c:
        await login(c, "otto")


@pytest.mark.parametrize(
    "body",
    [
        {"username": "Otto", "password": "x"},
        {"username": "otto", "password": ""},
        {"username": "otto", "password": "x" * 129},
        {"username": "a" * 65, "password": "x"},
        {"username": "otto", "password": "x", "role": "approver"},
        {"username": "otto"},
        {"username": 5, "password": "x"},
    ],
)
async def test_c02_login_body_is_strict(client: httpx.AsyncClient, body: dict[str, Any]) -> None:
    r = await client.post(LOGIN, json=body)
    assert r.status_code == 422
    err = r.json()["error"]
    assert err["code"] == "validation_error"
    assert "x" * 20 not in r.text


async def test_c05_new_session_at_every_login_and_old_one_ends(client: httpx.AsyncClient) -> None:
    """Session fixation (T-03): the cookie the request came with is destroyed and replaced."""
    await login(client, "vera")
    first = client.cookies.get("__Host-ns_session")
    await login(client, "vera")
    second = client.cookies.get("__Host-ns_session")
    assert first and second and first != second
    client.cookies.set("__Host-ns_session", first, domain="127.0.0.1")
    r = await client.get("/api/v1/auth/session")
    assert r.status_code == 200 and r.json() is None


async def test_c05_planted_session_id_is_ignored(client: httpx.AsyncClient) -> None:
    planted = "A" * 43
    client.cookies.set("__Host-ns_session", planted, domain="127.0.0.1")
    await login(client, "vera")
    assert client.cookies.get("__Host-ns_session") != planted


async def test_c05_logout_destroys_session_and_clears_cookie(
    client: httpx.AsyncClient, security: SecurityContext
) -> None:
    info = await login(client, "vera")
    cookie = client.cookies.get("__Host-ns_session")
    r = await client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": info["csrf_token"]})
    assert r.status_code == 204
    assert "max-age=0" in r.headers["set-cookie"].lower() or "expires" in r.headers["set-cookie"].lower()
    assert len(security.sessions) == 0
    client.cookies.set("__Host-ns_session", cookie or "", domain="127.0.0.1")
    assert (await client.get("/api/v1/auth/session")).json() is None
    assert audit_actions(security)[-1] == "auth.logout"


async def test_c07_logout_needs_csrf(client: httpx.AsyncClient) -> None:
    await login(client, "vera")
    r = await client.post("/api/v1/auth/logout")
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "csrf_failed"


async def test_c10_login_refused_when_audit_cannot_be_written(
    client: httpx.AsyncClient, security: SecurityContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*args: object, **kwargs: object) -> None:
        raise AuditError("disk full")

    monkeypatch.setattr(security.audit, "append", broken)
    r = await client.post(LOGIN, json={"username": "vera", "password": PASSWORDS["vera"]})
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "internal"
    assert "disk" not in r.text
    assert "set-cookie" not in r.headers
    assert len(security.sessions) == 0


async def test_c02_failed_login_still_401_when_audit_fails(
    client: httpx.AsyncClient, security: SecurityContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*args: object, **kwargs: object) -> None:
        raise AuditError("disk full")

    monkeypatch.setattr(security.audit, "append", broken)
    r = await client.post(LOGIN, json={"username": "vera", "password": "wrong-password-1"})
    assert r.status_code == 401


async def test_c05_session_check_without_a_live_session_is_null(
    client: httpx.AsyncClient, security: SecurityContext
) -> None:
    """No cookie, a made-up cookie and a disabled user all give the same answer, with no token in it."""
    assert (await client.get("/api/v1/auth/session")).json() is None
    client.cookies.set("__Host-ns_session", "A" * 43, domain="127.0.0.1")
    assert (await client.get("/api/v1/auth/session")).json() is None
    client.cookies.clear()
    await login(client, "vera")
    assert (await client.get("/api/v1/auth/session")).json()["user"]["username"] == "vera"
    security.users.disable("vera")
    r = await client.get("/api/v1/auth/session")
    assert r.status_code == 200 and r.json() is None and len(security.sessions) == 0
