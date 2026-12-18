"""The audit route (SPEC section 10: GET /audit, approver only)."""

from __future__ import annotations

import httpx

from nightshift.security import SecurityContext
from tests.security.conftest import login


async def test_c06_audit_route_is_approver_only(client: httpx.AsyncClient, security: SecurityContext) -> None:
    await login(client, "otto")
    r = await client.get("/api/v1/audit")
    assert r.status_code == 403
    assert security.audit.tail(1)[0].action == "authz.denied"


async def test_c10_audit_route_newest_first_with_limit(client: httpx.AsyncClient, security: SecurityContext) -> None:
    for i in range(5):
        security.audit.append("test.event", actor="system", role="system", outcome="success", target=str(i))
    await login(client, "alma")
    r = await client.get("/api/v1/audit", params={"limit": 3})
    assert r.status_code == 200
    entries = r.json()
    assert len(entries) == 3
    seqs = [e["seq"] for e in entries]
    assert seqs == sorted(seqs, reverse=True)
    assert entries[0]["action"] == "auth.login"
    assert set(entries[0]) >= {"seq", "at", "actor", "role", "action", "outcome", "prev_hash", "hash"}


async def test_c10_audit_limit_is_bounded(client: httpx.AsyncClient) -> None:
    await login(client, "alma")
    for bad in ("0", "501", "abc", "-1"):
        r = await client.get("/api/v1/audit", params={"limit": bad})
        assert r.status_code == 422
        assert r.json()["error"]["fields"] == {"query.limit": r.json()["error"]["fields"]["query.limit"]}
    assert (await client.get("/api/v1/audit", params={"limit": "500"})).status_code == 200
