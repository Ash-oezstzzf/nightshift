"""Security headers, the Host allow-list and request IDs (C-15, C-18; T-06, T-20, T-21, T-23)."""

from __future__ import annotations

import uuid
from dataclasses import replace
from pathlib import Path

import httpx
import pytest

from nightshift.security import SecurityContext, build_security
from nightshift.security.middleware import API_CSP, HTML_CSP
from tests.security.conftest import FakeClock, build_app, make_client, make_settings

FIXED = {
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "cross-origin-opener-policy": "same-origin",
    "cross-origin-embedder-policy": "require-corp",
    "cross-origin-resource-policy": "same-origin",
    "x-frame-options": "DENY",
}


def assert_fixed_headers(r: httpx.Response) -> None:
    for name, value in FIXED.items():
        assert r.headers[name] == value, name
    policy = r.headers["permissions-policy"]
    for feature in ("camera=()", "microphone=()", "geolocation=()", "payment=()", "accelerometer=()"):
        assert feature in policy
    assert "server" not in r.headers


async def test_c15_html_gets_html_csp(client: httpx.AsyncClient) -> None:
    r = await client.get("/")
    assert r.status_code == 200
    assert r.headers["content-security-policy"] == HTML_CSP
    assert "frame-ancestors 'none'" in HTML_CSP and "script-src 'self'" in HTML_CSP
    assert_fixed_headers(r)
    assert "cache-control" not in r.headers  # only the API and errors are no-store
    assert "strict-transport-security" not in r.headers


async def test_c15_json_gets_api_csp_and_no_store(client: httpx.AsyncClient) -> None:
    r = await client.get("/api/v1/viewer")
    assert r.status_code == 401
    assert (
        r.headers["content-security-policy"]
        == API_CSP
        == ("default-src 'none'; base-uri 'none'; frame-ancestors 'none'")
    )
    assert r.headers["cache-control"] == "no-store"
    assert_fixed_headers(r)


async def test_c15_streams_get_headers_and_are_not_buffered(client: httpx.AsyncClient) -> None:
    async with client.stream("GET", "/api/v1/stream") as r:
        assert r.headers["content-security-policy"] == API_CSP
        assert r.headers["cache-control"] == "no-store"
        chunks = [c async for c in r.aiter_bytes()]
    assert b"".join(chunks) == b"data: one\n\ndata: two\n\n"


async def test_c15_hsts_only_when_enabled(tmp_path: Path, clock: FakeClock) -> None:
    import io

    ctx = build_security(make_settings(tmp_path, hsts=True), clock=clock, stderr=io.StringIO())
    async with make_client(build_app(ctx)) as c:
        r = await c.get("/")
    assert r.headers["strict-transport-security"].startswith("max-age=")


async def test_c15_error_responses_from_middleware_get_headers(client: httpx.AsyncClient) -> None:
    r = await client.post("/api/v1/echo", content=b"x" * 5000, headers={"content-type": "application/json"})
    assert r.status_code == 413
    assert_fixed_headers(r)
    assert r.headers["content-security-policy"] == API_CSP


@pytest.mark.parametrize("host", ["evil.example", "127.0.0.1.evil.example", "", "a:b:c", "[::1", "localhost:abc"])
async def test_c18_foreign_host_is_400(client: httpx.AsyncClient, host: str) -> None:
    r = await client.get("/api/v1/viewer", headers={"Host": host})
    assert r.status_code == 400
    err = r.json()["error"]
    assert err["code"] == "validation_error"
    assert host not in err["message"] or host == ""
    assert r.headers["x-request-id"]
    assert_fixed_headers(r)


@pytest.mark.parametrize("host", ["127.0.0.1", "127.0.0.1:8000", "LOCALHOST:8000", "[::1]:8000", "[::1]"])
async def test_c18_allowed_hosts_pass(client: httpx.AsyncClient, host: str) -> None:
    r = await client.get("/api/v1/viewer", headers={"Host": host})
    assert r.status_code == 401  # reached the route (no session)


async def test_c18_host_check_covers_mcp_mount(client: httpx.AsyncClient) -> None:
    r = await client.post("/mcp/", headers={"Host": "rebind.example"})
    assert r.status_code == 400


async def test_c17_valid_request_id_is_kept(client: httpx.AsyncClient) -> None:
    r = await client.get("/api/v1/viewer", headers={"X-Request-ID": "abc-123-DEF-456"})
    assert r.headers["x-request-id"] == "abc-123-DEF-456"
    assert r.json()["error"]["request_id"] == "abc-123-DEF-456"


@pytest.mark.parametrize("bad", ["short", "has space in it", "x" * 65, "evil<script>x", "a;b=c-d-e-f"])
async def test_c17_invalid_request_id_is_replaced(client: httpx.AsyncClient, bad: str) -> None:
    r = await client.get("/api/v1/viewer", headers={"X-Request-ID": bad})
    rid = r.headers["x-request-id"]
    assert rid != bad
    uuid.UUID(rid)
    assert r.json()["error"]["request_id"] == rid


async def test_c17_request_id_reaches_audit(client: httpx.AsyncClient, security: SecurityContext) -> None:
    await client.post(
        "/api/v1/auth/login",
        json={"username": "vera", "password": "wrong-password"},
        headers={"X-Request-ID": "req-00000001"},
    )
    assert security.audit.tail(1)[0].request_id == "req-00000001"


async def test_c13_no_cors_headers_by_default(client: httpx.AsyncClient, security: SecurityContext) -> None:
    security.settings = replace(security.settings)
    r = await client.get("/api/v1/viewer", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in r.headers
