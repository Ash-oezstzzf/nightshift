"""CSRF protection for state-changing routes (C-07, T-07)."""

from __future__ import annotations

from dataclasses import replace

import httpx
import pytest

from nightshift.security import SecurityContext
from tests.security.conftest import audit_actions, login

ROUTE = "/api/v1/operator"


async def test_c07_valid_token_passes(client: httpx.AsyncClient) -> None:
    info = await login(client, "otto")
    r = await client.post(ROUTE, headers={"X-CSRF-Token": info["csrf_token"]})
    assert r.status_code == 200
    assert r.json() == {"user": "otto"}


async def test_c07_same_origin_header_passes(client: httpx.AsyncClient) -> None:
    info = await login(client, "otto")
    r = await client.post(ROUTE, headers={"X-CSRF-Token": info["csrf_token"], "Origin": "https://127.0.0.1"})
    assert r.status_code == 200


async def test_c07_missing_token_is_403_and_audited(client: httpx.AsyncClient, security: SecurityContext) -> None:
    await login(client, "otto")
    r = await client.post(ROUTE)
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "csrf_failed"
    entry = security.audit.tail(1)[0]
    assert entry.action == "csrf.failed"
    assert entry.outcome == "denied"
    assert entry.details == {"method": "POST", "reason": "missing_token"}


async def test_c07_wrong_token_is_403(client: httpx.AsyncClient, security: SecurityContext) -> None:
    await login(client, "otto")
    r = await client.post(ROUTE, headers={"X-CSRF-Token": "not-the-token"})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "csrf_failed"
    assert security.audit.tail(1)[0].details["reason"] == "wrong_token"


async def test_c07_token_of_another_session_is_rejected(client: httpx.AsyncClient) -> None:
    other = await login(client, "alma")
    await login(client, "otto")
    r = await client.post(ROUTE, headers={"X-CSRF-Token": other["csrf_token"]})
    assert r.status_code == 403


@pytest.mark.parametrize("origin", ["https://evil.example", "null", "http://127.0.0.1", "https://127.0.0.1:9999"])
async def test_c07_foreign_origin_is_403(client: httpx.AsyncClient, security: SecurityContext, origin: str) -> None:
    info = await login(client, "otto")
    r = await client.post(ROUTE, headers={"X-CSRF-Token": info["csrf_token"], "Origin": origin})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "csrf_failed"
    assert security.audit.tail(1)[0].details["reason"] == "foreign_origin"


async def test_c07_configured_cors_origin_is_allowed(client: httpx.AsyncClient, security: SecurityContext) -> None:
    security.settings = replace(security.settings, cors_origins=("https://ui.example.test",))
    info = await login(client, "otto")
    r = await client.post(ROUTE, headers={"X-CSRF-Token": info["csrf_token"], "Origin": "https://ui.example.test"})
    assert r.status_code == 200


async def test_c07_forwarded_proto_counts_only_behind_trusted_proxy(
    client: httpx.AsyncClient, security: SecurityContext
) -> None:
    info = await login(client, "otto")
    headers = {"X-CSRF-Token": info["csrf_token"], "Origin": "http://127.0.0.1", "X-Forwarded-Proto": "http"}
    assert (await client.post(ROUTE, headers=headers)).status_code == 403
    security.settings = replace(security.settings, trust_proxy=True)
    assert (await client.post(ROUTE, headers=headers)).status_code == 200


async def test_c07_unauthenticated_post_is_401_not_csrf(client: httpx.AsyncClient, security: SecurityContext) -> None:
    r = await client.post(ROUTE, headers={"X-CSRF-Token": "x"})
    assert r.status_code == 401
    assert "csrf.failed" not in audit_actions(security)
