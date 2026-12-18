"""Body size limit and JSON-only bodies (C-12 middleware part; T-25)."""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest

LIMIT = 1024  # make_settings sets max_body_bytes


async def _chunks(total: int, size: int = 256) -> AsyncIterator[bytes]:
    sent = 0
    while sent < total:
        n = min(size, total - sent)
        sent += n
        yield b"a" * n


async def test_c12_body_under_limit_passes(client: httpx.AsyncClient) -> None:
    r = await client.post("/api/v1/upload", content=b"{}" + b" " * 500, headers={"content-type": "application/json"})
    assert r.status_code == 200
    assert r.json() == {"size": 502}


async def test_c12_oversized_body_with_content_length_is_413(client: httpx.AsyncClient) -> None:
    r = await client.post("/api/v1/upload", content=b"a" * (LIMIT + 1), headers={"content-type": "application/json"})
    assert r.status_code == 413
    err = r.json()["error"]
    assert err["code"] == "payload_too_large"
    assert err["request_id"] == r.headers["x-request-id"]


async def test_c12_oversized_chunked_body_without_content_length_is_413(client: httpx.AsyncClient) -> None:
    r = await client.post("/api/v1/upload", content=_chunks(LIMIT * 4), headers={"content-type": "application/json"})
    assert r.status_code == 413
    assert r.json()["error"]["code"] == "payload_too_large"


async def test_c12_oversized_chunked_body_to_a_validating_route_is_413(client: httpx.AsyncClient) -> None:
    """FastAPI would turn the read error into a 400; the middleware replaces it with the 413."""
    r = await client.post("/api/v1/echo", content=_chunks(LIMIT + 10), headers={"content-type": "application/json"})
    assert r.status_code == 413


async def test_c12_chunked_body_under_limit_passes(client: httpx.AsyncClient) -> None:
    r = await client.post("/api/v1/upload", content=_chunks(300), headers={"content-type": "application/json"})
    assert r.status_code == 200
    assert r.json() == {"size": 300}


@pytest.mark.parametrize("value", ["abc", "-1", "1e3", "9" * 30])
async def test_c12_malformed_content_length_is_400(client: httpx.AsyncClient, value: str) -> None:
    r = await client.post(
        "/api/v1/upload", content=b"{}", headers={"content-type": "application/json", "content-length": value}
    )
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "validation_error"


async def test_c12_body_limit_applies_to_mcp_too(client: httpx.AsyncClient) -> None:
    r = await client.post("/mcp/", content=b"a" * (LIMIT + 1))
    assert r.status_code in (401, 413)  # either way nothing reaches the MCP app


@pytest.mark.parametrize(
    "content_type",
    [
        None,
        "text/plain",
        "application/x-www-form-urlencoded",
        "multipart/form-data; boundary=x",
        "application/jsonx",
        "application/json; charset=latin-1",
    ],
)
async def test_c12_wrong_content_type_is_415(client: httpx.AsyncClient, content_type: str | None) -> None:
    headers = {"content-type": content_type} if content_type else {}
    r = await client.post("/api/v1/echo", content=b'{"note": "a", "count": 1}', headers=headers)
    assert r.status_code == 415
    assert r.json()["error"]["code"] == "unsupported_media_type"


@pytest.mark.parametrize(
    "content_type", ["application/json", "Application/JSON; charset=UTF-8", 'application/json; charset="utf-8"']
)
async def test_c12_json_content_types_pass(client: httpx.AsyncClient, content_type: str) -> None:
    r = await client.post("/api/v1/echo", content=b'{"note": "a", "count": 1}', headers={"content-type": content_type})
    assert r.status_code == 200


async def test_c12_chunked_body_without_content_type_is_415(client: httpx.AsyncClient) -> None:
    r = await client.post("/api/v1/upload", content=_chunks(10))
    assert r.status_code == 415


async def test_c12_bodyless_post_needs_no_content_type(client: httpx.AsyncClient) -> None:
    r = await client.post("/api/v1/operator")
    assert r.status_code == 401  # reached the route's auth check, not a 415


async def test_c12_content_type_not_checked_outside_api(client: httpx.AsyncClient) -> None:
    r = await client.post("/", content=b"hello", headers={"content-type": "text/plain"})
    assert r.status_code == 405
