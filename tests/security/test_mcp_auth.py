"""Bearer-key authentication for /mcp (C-09; T-04)."""

from __future__ import annotations

import httpx
import pytest
from fastapi import FastAPI

from nightshift.security import SecurityContext
from nightshift.security.middleware import MCP_AUTH_FAILURES_PER_IP_MIN
from tests.security.conftest import FakeClock, audit_actions, make_client


@pytest.fixture
def key(security: SecurityContext) -> str:
    return security.keys.add("ops-bot")


async def test_c09_valid_key_reaches_mcp(client: httpx.AsyncClient, key: str) -> None:
    r = await client.post("/mcp/", headers={"Authorization": f"Bearer {key}"}, json={})
    assert r.status_code == 200
    assert r.json() == {"key": "ops-bot"}
    assert r.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    ("header", "reason"),
    [
        (None, "missing"),
        ("Bearer nsk_" + "A" * 43, "invalid"),
        ("Basic dXNlcjpwYXNz", "invalid"),
        ("Bearer", "missing"),
    ],
)
async def test_c09_missing_or_wrong_key_is_401_and_audited(
    client: httpx.AsyncClient, security: SecurityContext, key: str, header: str | None, reason: str
) -> None:
    headers = {"Authorization": header} if header else {}
    r = await client.post("/mcp/", headers=headers, json={})
    assert r.status_code == 401
    assert r.headers["www-authenticate"].startswith('Bearer realm="nightshift-mcp"')
    assert r.json()["error"]["code"] == "unauthenticated"
    entry = security.audit.tail(1)[0]
    assert entry.action == "mcp.auth_failed"
    assert entry.outcome == "failure"
    assert entry.client_ip == "203.0.113.7"
    prefix = entry.details["presented_prefix"]
    assert prefix is None or len(prefix) <= 8


async def test_c09_audit_never_holds_more_than_8_key_characters(
    client: httpx.AsyncClient, security: SecurityContext, key: str
) -> None:
    wrong = key[:-1] + ("A" if key[-1] != "A" else "B")
    r = await client.get("/mcp", headers={"Authorization": f"Bearer {wrong}"})
    assert r.status_code == 401
    assert 'error="invalid_token"' in r.headers["www-authenticate"]
    raw = security.settings.audit_log.read_text(encoding="utf-8")
    assert wrong[:9] not in raw
    assert security.audit.tail(1)[0].details["presented_prefix"] == wrong[:8]


async def test_c09_revoked_key_is_refused(client: httpx.AsyncClient, security: SecurityContext, key: str) -> None:
    security.keys.revoke("ops-bot")
    r = await client.post("/mcp/", headers={"Authorization": f"Bearer {key}"}, json={})
    assert r.status_code == 401


async def test_c09_per_key_rate_limit(
    client: httpx.AsyncClient, security: SecurityContext, key: str, clock: FakeClock
) -> None:
    headers = {"Authorization": f"Bearer {key}"}
    for _ in range(security.settings.rate_mcp_per_key):
        assert (await client.post("/mcp/", headers=headers, json={})).status_code == 200
    r = await client.post("/mcp/", headers=headers, json={})
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "rate_limited"
    assert int(r.headers["retry-after"]) >= 1
    assert "rate_limited" in audit_actions(security)
    clock.advance(60)
    assert (await client.post("/mcp/", headers=headers, json={})).status_code == 200


async def test_c09_auth_failures_are_limited_per_ip(app: FastAPI, security: SecurityContext, key: str) -> None:
    async with make_client(app, ip="192.0.2.77") as c:
        for _ in range(MCP_AUTH_FAILURES_PER_IP_MIN):
            assert (await c.get("/mcp/")).status_code == 401
        r = await c.get("/mcp/")
        assert r.status_code == 429
        # Even a valid key from that address is fine: limits apply to failures only.
        assert (await c.post("/mcp/", headers={"Authorization": f"Bearer {key}"}, json={})).status_code == 200
    assert audit_actions(security).count("mcp.auth_failed") == MCP_AUTH_FAILURES_PER_IP_MIN


async def test_c09_other_paths_do_not_need_a_key(client: httpx.AsyncClient) -> None:
    assert (await client.get("/")).status_code == 200
    assert (await client.get("/mcpx")).status_code == 404
