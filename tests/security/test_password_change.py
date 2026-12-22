"""Changing one's own password, and temporary passwords (ASVS 5.0: 6.2.2, 6.2.3, 6.4.1)."""

from __future__ import annotations

import httpx
import pytest

from nightshift.security import SecurityContext
from nightshift.security.users import UserStore
from tests.security.conftest import PASSWORDS, audit_actions, login

URL = "/api/v1/auth/password"
NEW = "copper-window-ladder-58"


async def change(client: httpx.AsyncClient, csrf: str, current: str, new: str) -> httpx.Response:
    body = {"current_password": current, "new_password": new}
    return await client.post(URL, json=body, headers={"X-CSRF-Token": csrf})


async def test_change_ends_every_other_session(client: httpx.AsyncClient, security: SecurityContext) -> None:
    await login(client, "vera")
    other = client.cookies["__Host-ns_session"]
    info = await login(client, "vera")
    mine = client.cookies["__Host-ns_session"]
    r = await change(client, info["csrf_token"], PASSWORDS["vera"], NEW)
    assert r.status_code == 200, r.text
    assert r.json()["csrf_token"] != info["csrf_token"]
    assert client.cookies["__Host-ns_session"] not in (mine, other)
    assert (await client.get("/api/v1/viewer")).status_code == 200
    assert security.sessions.get(mine) is None and security.sessions.get(other) is None
    assert "user.password_changed" in audit_actions(security)
    await login(client, "vera", NEW)


@pytest.mark.parametrize(
    ("current", "new", "field"),
    [
        ("wrong-guess-of-hers", NEW, "current_password"),
        (PASSWORDS["vera"], PASSWORDS["vera"], "new_password"),
        (PASSWORDS["vera"], "short", "new_password"),
        (PASSWORDS["vera"], "password1234", "new_password"),
        (PASSWORDS["vera"], "vera-vera-2026", "new_password"),
    ],
)
async def test_refused_changes(
    client: httpx.AsyncClient, security: SecurityContext, current: str, new: str, field: str
) -> None:
    info = await login(client, "vera")
    r = await change(client, info["csrf_token"], current, new)
    assert (r.status_code, list(r.json()["error"]["fields"])) == (422, [field])
    assert "password1234" not in r.text
    assert audit_actions(security)[-1] == "user.password_change_refused"
    await login(client, "vera")  # the old password still works


async def test_change_needs_session_and_csrf(client: httpx.AsyncClient) -> None:
    assert (await change(client, "x", PASSWORDS["vera"], NEW)).status_code == 401
    await login(client, "vera")
    assert (await change(client, "x", PASSWORDS["vera"], NEW)).status_code == 403


async def test_guessing_the_current_password_is_limited(client: httpx.AsyncClient) -> None:
    info = await login(client, "vera")
    codes = [(await change(client, info["csrf_token"], f"guess-number-{i}", NEW)).status_code for i in range(6)]
    assert codes == [422] * 5 + [429]


async def test_a_temporary_password_only_allows_changing_it(
    client: httpx.AsyncClient, security: SecurityContext
) -> None:
    temporary = "harbour-lantern-31"
    security.users.set_password("vera", temporary, temporary=True)
    info = await login(client, "vera", temporary)
    assert info["must_change_password"] is True
    r = await client.get("/api/v1/viewer")
    assert (r.status_code, r.json()["error"]["code"]) == (403, "password_change_required")
    r = await change(client, info["csrf_token"], temporary, NEW)
    assert r.status_code == 200 and r.json()["must_change_password"] is False
    assert (await client.get("/api/v1/viewer")).status_code == 200


async def test_nothing_changes_when_the_audit_log_fails(client: httpx.AsyncClient, security: SecurityContext) -> None:
    info = await login(client, "vera")
    with security.audit.path.open("ab") as fh:
        fh.write(b"damage")
    assert (await change(client, info["csrf_token"], PASSWORDS["vera"], NEW)).status_code == 503
    user = security.users.get("vera")
    assert user is not None
    assert user.password_hash == security.users.list()[-1].password_hash
    assert (await client.get("/api/v1/viewer")).status_code == 200


def test_two_stores_do_not_lose_each_others_change(security: SecurityContext) -> None:
    """The command line tool and the API each hold their own store over one file."""
    path = security.users.path
    assert path is not None
    tool = UserStore(path)
    security.users.add("one", "viewer", "harbour-lantern-31")
    tool.add("two", "viewer", "harbour-lantern-31")
    security.users.add("three", "viewer", "harbour-lantern-31")
    assert {"one", "two", "three"} <= {u.username for u in UserStore(path).list()}
