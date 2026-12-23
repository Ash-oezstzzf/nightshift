"""Static web serving (C-19, T-11): files only from the dist folder, long cache for hashed assets,
no-cache for index.html, SPA fallback for client routes but never for /api or /mcp, the HTML CSP, no
directory listing, and no path traversal."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from starlette.types import Message

from nightshift.api.web import HASHED_ASSET_RE, LONG_CACHE, NO_CACHE, safe_relative
from nightshift.security.middleware import HTML_CSP
from tests.api.conftest import Api, ApiFactory

INDEX = "<!doctype html><title>Nightshift</title><app-root></app-root>"


@pytest.fixture
def dist(tmp_path: Path) -> Path:
    folder = tmp_path / "webdist"
    (folder / "assets").mkdir(parents=True)
    (folder / "index.html").write_text(INDEX, encoding="utf-8")
    (folder / "main-TPQ5ZNLP.js").write_text("console.log(1)", encoding="utf-8")
    (folder / "styles-MM46JI2S.css").write_text("body{}", encoding="utf-8")
    (folder / "theme-settings.js").write_text("1", encoding="utf-8")
    (folder / "favicon.ico").write_bytes(b"\x00\x00")
    (folder / "assets" / "logo.svg").write_text("<svg/>", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("top secret", encoding="utf-8")
    (folder / ".hidden").write_text("hidden", encoding="utf-8")
    return folder


@pytest.fixture
async def web(make_api: ApiFactory, dist: Path) -> Api:
    return await make_api(serve_web=True, web_dist_dir=dist)


async def raw_get(app: FastAPI, path: str) -> tuple[int, dict[str, str], bytes]:
    """Send a request with an exact, unnormalised path (clients collapse `..` before sending)."""
    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "https",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": [(b"host", b"127.0.0.1")],
        "client": ("203.0.113.50", 1234),
        "server": ("127.0.0.1", 443),
    }
    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Message) -> None:
        sent.append(message)

    await app(scope, receive, send)
    start = next(m for m in sent if m["type"] == "http.response.start")
    headers = {k.decode().lower(): v.decode() for k, v in start["headers"]}
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return start["status"], headers, body


async def test_index_and_assets(web: Api) -> None:
    client = web.anonymous()
    r = await client.get("/")
    assert r.status_code == 200 and r.text == INDEX
    assert r.headers["cache-control"] == NO_CACHE
    assert r.headers["content-security-policy"] == HTML_CSP
    assert r.headers["x-frame-options"] == "DENY"
    js = await client.get("/main-TPQ5ZNLP.js")
    assert js.status_code == 200 and js.headers["cache-control"] == LONG_CACHE
    assert js.headers["content-security-policy"] != HTML_CSP
    css = await client.get("/styles-MM46JI2S.css")
    assert css.headers["cache-control"] == LONG_CACHE
    icon = await client.get("/favicon.ico")
    assert icon.status_code == 200 and icon.headers["cache-control"] == NO_CACHE
    assert (await client.get("/index.html")).headers["cache-control"] == NO_CACHE
    logo = await client.get("/assets/logo.svg")
    assert logo.status_code == 200 and logo.headers["cache-control"] == NO_CACHE
    word = await client.get("/theme-settings.js")  # a word after the dash is not a content hash
    assert word.status_code == 200 and word.headers["cache-control"] == NO_CACHE
    head = await client.head("/")
    assert head.status_code == 200


async def test_spa_fallback_for_client_routes(web: Api) -> None:
    client = web.anonymous()
    for path in ("/incidents/inc-0123456789ab", "/dashboard", "/assets"):
        r = await client.get(path)
        assert r.status_code == 200 and r.text == INDEX, path
        assert r.headers["content-security-policy"] == HTML_CSP
    missing = await client.get("/missing-file.js")
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "not_found"
    assert missing.headers["cache-control"] == "no-store"  # the file may exist after the next deploy


async def test_never_fallback_for_api_or_mcp(web: Api) -> None:
    client = web.anonymous()
    r = await client.get("/api/v1/does-not-exist")
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"
    assert r.headers["cache-control"] == "no-store"
    assert (await client.get("/api")).status_code == 404
    mcp = await client.get("/mcp/")
    assert mcp.status_code in (401, 404) and INDEX not in mcp.text


@pytest.mark.parametrize(
    "path",
    [
        "/../secret.txt",
        "/assets/../../secret.txt",
        "/..%2fsecret.txt",
        "/..\\secret.txt",
        "/C:/Windows/win.ini",
        "/.hidden",
        "/assets/.%2e/secret.txt",
        "/\x00index.html",
    ],
)
async def test_t11_no_path_traversal(web: Api, path: str) -> None:
    status, headers, body = await raw_get(web.app, path)
    assert status == 404, path
    assert b"top secret" not in body and b"hidden" not in body
    assert headers["content-type"].startswith("application/json")


def test_safe_relative() -> None:
    assert str(safe_relative("assets/logo.svg")) == "assets/logo.svg"
    assert safe_relative("") is not None
    for bad in ("../x", "a/../b", ".env", "a\\b", "c:x", "a\x00", "a\n", "/".join(["a"] * 17)):
        assert safe_relative(bad) is None, bad


async def test_no_web_when_disabled_or_missing(make_api: ApiFactory, dist: Path, tmp_path: Path) -> None:
    off = await make_api(serve_web=False, web_dist_dir=dist)
    r = await off.anonymous().get("/")
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"
    absent = await make_api(serve_web=True, web_dist_dir=tmp_path / "nothing-here")
    assert (await absent.anonymous().get("/dashboard")).status_code == 404


async def test_fallback_when_index_deleted(web: Api, dist: Path) -> None:
    (dist / "index.html").unlink()
    assert (await web.anonymous().get("/dashboard")).status_code == 404


@pytest.mark.parametrize(
    ("name", "hashed"),
    [
        ("chunk-BNwS_zs6.js", True),
        ("chunk-v-uXt7sB.js", True),
        ("main-74X4VOLD.js", True),
        ("chunk-short.js", False),
        ("my-chunk-abcdefgh.js", False),
        ("main-dashboard.js", False),
    ],
)
def test_which_names_get_the_long_cache(name: str, hashed: bool) -> None:
    assert bool(HASHED_ASSET_RE.search(name)) is hashed
