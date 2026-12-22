"""T-30, C-06, C-07: broken function-level authorisation. Walks the real app's routes, so a route added
without a role, or with the wrong one, fails here.

The table below is SPEC section 10. Every /api/v1 route must be in it (and nothing else may exist);
each is called with no session and as viewer, operator and approver; every state-changing route is
called without a CSRF token. "Allowed" means the request got past authentication, authorisation and
CSRF: it may still answer 404 or 422, because the calls use harmless placeholder data.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute, iter_route_contexts

from nightshift.agent.llm import FakeChat
from nightshift.api import create_app
from nightshift.contracts import ROLES
from tests.security.conftest import PASSWORDS, ROLES_BY_USER, login, make_client, make_settings

PREFIX = "/api/v1"
MATRIX: dict[tuple[str, str], str] = {
    ("GET", "/health"): "public",
    ("GET", "/ready"): "public",
    ("POST", "/auth/login"): "public",
    ("POST", "/auth/logout"): "viewer",
    ("POST", "/auth/password"): "viewer",
    ("GET", "/auth/session"): "public",
    ("GET", "/scenarios"): "viewer",
    ("GET", "/fault-types"): "viewer",
    ("GET", "/state"): "viewer",
    ("POST", "/sim/reset"): "operator",
    ("POST", "/sim/faults"): "operator",
    ("POST", "/sim/advance"): "operator",
    ("POST", "/incidents"): "operator",
    ("GET", "/incidents"): "viewer",
    ("GET", "/incidents/{incident_id}"): "viewer",
    ("GET", "/incidents/{incident_id}/events"): "viewer",
    ("POST", "/incidents/{incident_id}/approve"): "approver",
    ("POST", "/incidents/{incident_id}/reject"): "approver",
    ("GET", "/incidents/{incident_id}/postmortem"): "viewer",
    ("GET", "/audit"): "approver",
}
PROTECTED = [(m, p, r) for (m, p), r in MATRIX.items() if r != "public"]
STATE_CHANGING = [(m, p, r) for m, p, r in PROTECTED if m != "GET"]
USER_FOR = {role: user for user, role in ROLES_BY_USER.items()}
IDS = [f"{m} {p}" for m, p, _ in PROTECTED]


@pytest.fixture
def web_dist(tmp_path: Path) -> Path:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html><title>x</title>", encoding="utf-8")
    return dist


@pytest.fixture
async def real_app(tmp_path: Path, web_dist: Path) -> AsyncIterator[FastAPI]:
    settings = make_settings(
        tmp_path, serve_web=True, web_dist_dir=web_dist, max_body_bytes=16_384, rate_login_per_ip=1000
    )
    app = create_app(settings, FakeChat([]))
    for name, password in PASSWORDS.items():
        app.state.security.users.add(name, ROLES_BY_USER[name], password)
    started, stop = asyncio.Event(), asyncio.Event()

    async def serve() -> None:
        """Enter and leave the lifespan in one task, as a server does: the MCP session manager needs it."""
        async with app.router.lifespan_context(app):
            started.set()
            await stop.wait()

    async with asyncio.TaskGroup() as server:
        server.create_task(serve())
        await started.wait()
        yield app
        stop.set()


def walk(app: FastAPI) -> Iterator[tuple[str, str]]:
    for context in iter_route_contexts(app.routes):
        for method in sorted(context.methods or {"MOUNT"}):
            yield method, str(context.path)


async def call(client: httpx.AsyncClient, method: str, path: str) -> httpx.Response:
    url = PREFIX + path.replace("{incident_id}", "inc-000000000000")
    return await client.request(method, url, json={} if method == "POST" else None)


def code_of(response: httpx.Response) -> str | None:
    if not response.headers.get("content-type", "").startswith("application/json"):
        return None
    body = response.json()
    return body["error"]["code"] if isinstance(body, dict) and "error" in body else None


def test_t30_every_route_is_in_the_table(real_app: FastAPI) -> None:
    api_routes = {(m, p.removeprefix(PREFIX)) for m, p in walk(real_app) if p.startswith(PREFIX)}
    assert api_routes == set(MATRIX)
    others = {(m, p) for m, p in walk(real_app) if not p.startswith(PREFIX)}
    # The static web app, and the MCP server behind its own key check (tests/api/test_mcp_mount.py).
    assert others == {("GET", "/{full_path:path}"), ("HEAD", "/{full_path:path}"), ("MOUNT", "/mcp")}


def test_c06_every_api_route_is_a_plain_api_route(real_app: FastAPI) -> None:
    """No mounts, websockets or raw routes under the prefix: those would skip the dependencies."""
    for context in iter_route_contexts(real_app.routes):
        if str(context.path).startswith("/api"):
            assert isinstance(context.original_route, APIRoute), context.path


@pytest.mark.parametrize(("method", "path", "role"), PROTECTED, ids=IDS)
async def test_t30_no_session_is_401(real_app: FastAPI, method: str, path: str, role: str) -> None:
    async with make_client(real_app) as client:
        r = await call(client, method, path)
        assert r.status_code == 401 and code_of(r) == "unauthenticated"
        client.cookies.set("__Host-ns_session", "A" * 43)
        client.headers["X-CSRF-Token"] = "x" * 43
        assert (await call(client, method, path)).status_code == 401  # a made-up session is no better


@pytest.mark.parametrize("path", ["/health", "/ready", "/auth/session"])
async def test_public_routes_need_no_session(real_app: FastAPI, path: str) -> None:
    async with make_client(real_app) as client:
        assert (await call(client, "GET", path)).status_code == 200


@pytest.mark.parametrize("caller", ROLES)
@pytest.mark.parametrize(("method", "path", "role"), PROTECTED, ids=IDS)
async def test_t30_minimum_role(real_app: FastAPI, method: str, path: str, role: str, caller: str) -> None:
    async with make_client(real_app) as client:
        session = await login(client, USER_FOR[caller])
        client.headers["X-CSRF-Token"] = session["csrf_token"]
        r = await call(client, method, path)
    if ROLES.index(caller) >= ROLES.index(role):
        assert r.status_code not in (401, 403, 405, 500), (r.status_code, r.text)
    else:
        assert r.status_code == 403 and code_of(r) == "forbidden"
        denied = [e for e in real_app.state.security.audit.tail(10) if e.action == "authz.denied"]
        assert denied and denied[-1].actor == USER_FOR[caller] and denied[-1].details["required_role"] == role


@pytest.mark.parametrize(("method", "path", "role"), STATE_CHANGING, ids=[f"{m} {p}" for m, p, _ in STATE_CHANGING])
async def test_c07_state_changing_routes_need_csrf(real_app: FastAPI, method: str, path: str, role: str) -> None:
    async with make_client(real_app) as client:
        session = await login(client, "alma")
        r = await call(client, method, path)
        assert r.status_code == 403 and code_of(r) == "csrf_failed"
        client.headers["X-CSRF-Token"] = session["csrf_token"]
        client.headers["Origin"] = "https://evil.example"
        r = await call(client, method, path)
        assert r.status_code == 403 and code_of(r) == "csrf_failed"
    assert real_app.state.manager.shop.sim.tick == 60
    assert real_app.state.manager.newest_first() == []


def test_c07_every_route_that_is_not_get_is_listed_as_state_changing() -> None:
    assert {(m, p) for m, p, _ in STATE_CHANGING} == {k for k in MATRIX if k[0] != "GET"} - {("POST", "/auth/login")}
