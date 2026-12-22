"""Hostile requests: identity, sessions, CSRF, bodies, paths, headers and rate limits."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from starlette.types import Message

from nightshift.security.middleware import BodyLimitMiddleware
from nightshift.security.routes import LOCK_AFTER, LOCK_AFTER_ALL
from nightshift.security.users import UserStore
from tests.api.conftest import (
    PASSWORDS,
    Api,
    ApiFactory,
    ScriptedModel,
    break_checkout,
    make_client,
    start_incident,
    wait_status,
    wait_until,
)

P = "/api/v1"
JSON = {"content-type": "application/json"}
COOKIE = "__Host-ns_session"


async def login_status(app: Any, ip: str, user: str, headers: list[tuple[str, str]] | None = None) -> int:
    async with make_client(app, ip) as client:
        r = await client.post(f"{P}/auth/login", json={"username": user, "password": "wrong"}, headers=headers)
        return r.status_code


# --- bodies ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        b"[" * 16_000,
        b'{"ticks":' + b"[" * 8_000 + b"]" * 8_000 + b"}",
        b'{"ticks":' + b"9" * 5_000 + b"}",
        b'{"ticks":NaN}',
        b'{"ticks":Infinity}',
        b'{"ticks":1.0}',
        b'{"ticks":true}',
        b'{"ticks":"1"}',
        b'{"ticks":1,"role":"approver"}',
        b'{"ticks":\xff}',
        b"null",
        b"[]",
        b"",
    ],
    ids=[
        "nesting",
        "balanced",
        "huge-int",
        "nan",
        "inf",
        "float",
        "bool",
        "text",
        "extra",
        "utf8",
        "null",
        "list",
        "0",
    ],
)
async def test_malformed_and_confused_bodies_are_refused(make_api: ApiFactory, body: bytes) -> None:
    api = await make_api()
    operator = await api.client("operator")
    r = await operator.post(f"{P}/sim/advance", content=body, headers=JSON)
    assert r.status_code in (400, 422)
    assert r.json()["error"]["code"] == "validation_error"


@pytest.mark.parametrize(
    "body",
    [
        b'{"username":"vera","password":"\\ud800"}',
        b'{"username":"vera\\n","password":"viewer-meadow-417"}',
        b'{"username":"VERA","password":"viewer-meadow-417"}',
        b'{"username":["vera"],"password":"viewer-meadow-417"}',
    ],
)
async def test_login_does_not_normalise_or_crash(make_api: ApiFactory, body: bytes) -> None:
    api = await make_api()
    r = await api.anonymous().post(f"{P}/auth/login", content=body, headers=JSON)
    assert r.status_code == 422


async def test_versions_are_ascii(make_api: ApiFactory) -> None:
    # QA-16: \\d accepts digits of other scripts, so a change ID can hold non-ASCII text
    api = await make_api()
    operator = await api.client("operator")
    fault = {"type": "bad_deploy", "target": "checkout", "params": {"version": "v\u0663.\u0663.\u0663"}}
    assert (await operator.post(f"{P}/sim/faults", json=fault)).status_code == 422


# --- paths -------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    ["inc-000000000000%0a", "..%2f..%2fetc%2fpasswd", "%00", "a" * 9_000, "inc-%D9%A300000000000", "%2e%2e", "/events"],
)
async def test_hostile_ids_never_reach_an_incident(make_api: ApiFactory, path: str) -> None:
    api = await make_api()
    viewer = await api.client("viewer")
    r = await viewer.get(f"{P}/incidents/{path}")
    assert r.status_code in (404, 422)
    assert "Traceback" not in r.text and "\\" not in r.text


# --- origin, host, cookies ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "origin", ["https://evil.example", "null", "", "https://127.0.0.1.evil.example", "http://127.0.0.1"]
)
async def test_foreign_origins_are_refused(make_api: ApiFactory, origin: str) -> None:
    api = await make_api()
    operator = await api.client("operator")
    r = await operator.post(f"{P}/sim/advance", json={"ticks": 1}, headers={"origin": origin})
    assert r.status_code == 403


@pytest.mark.parametrize("host", ["evil.example", "127.0.0.1@evil.example", "127.0.0.1:abc", "127.0.0.1."])
async def test_foreign_hosts_are_refused(make_api: ApiFactory, host: str) -> None:
    api = await make_api()
    assert (await api.anonymous().get(f"{P}/health", headers={"host": host})).status_code == 400


async def test_a_planted_session_id_is_never_adopted(make_api: ApiFactory) -> None:
    api = await make_api()
    client = api.anonymous()
    planted = "A" * 43
    body = {"username": "vera", "password": PASSWORDS["vera"]}
    r = await client.post(f"{P}/auth/login", json=body, headers={"cookie": f"{COOKIE}={planted}"})
    assert r.status_code == 200
    assert client.cookies[COOKIE] != planted
    other = api.anonymous()
    assert (await other.get(f"{P}/state", headers={"cookie": f"{COOKIE}={planted}"})).status_code == 401


# --- sessions and streams ----------------------------------------------------------------------------


@pytest.mark.parametrize("how", ["logout", "disabled"])
async def test_stream_ends_with_the_session(make_api: ApiFactory, how: str) -> None:
    # QA-06: an open event stream never checks the session again
    api = await make_api(ScriptedModel(gate=asyncio.Event()))
    operator = await api.client("operator")
    await break_checkout(operator)
    incident_id = await start_incident(operator)
    viewer = await api.client("viewer")
    sent = await open_stream(api, incident_id, viewer.cookies[COOKIE])
    if how == "logout":
        assert (await viewer.post(f"{P}/auth/logout")).status_code == 204
    else:
        assert api.settings.users_file is not None
        UserStore(api.settings.users_file).disable("vera")
    assert (await viewer.get(f"{P}/state")).status_code == 401
    before = len(sent)
    assert api.model.gate is not None
    api.model.gate.set()
    await wait_status(api, incident_id, "awaiting_approval")
    await asyncio.sleep(0.2)
    after = b"".join(m.get("body", b"") for m in sent[before:])
    assert b"proposal_sha256" not in after


async def open_stream(api: Api, incident_id: str, cookie: str) -> list[Message]:
    """Follow an event stream over raw ASGI, because httpx's ASGI transport buffers whole responses."""
    sent: list[Message] = []
    never = asyncio.Event()

    async def receive() -> Message:
        await never.wait()
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "https",
        "path": f"{P}/incidents/{incident_id}/events",
        "raw_path": b"",
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"127.0.0.1"), (b"cookie", f"{COOKIE}={cookie}".encode())],
        "client": ("198.51.100.200", 1),
        "server": ("127.0.0.1", 443),
        "state": {},
    }
    task = asyncio.create_task(api.app(scope, receive, send))
    _keep.add(task)
    task.add_done_callback(_keep.discard)
    await wait_until(lambda: api.manager.open_streams("vera") == 1 and len(sent) > 1)
    return sent


_keep: set[asyncio.Task[None]] = set()


# --- rate limits -------------------------------------------------------------------------------------


async def test_a_second_forwarded_header_cannot_choose_the_client_ip(make_api: ApiFactory) -> None:
    """A proxy may add its own header line instead of extending the client's (RFC 9110 5.3)."""
    # QA-03: only the first X-Forwarded-For header line is read
    api = await make_api(rate_login_per_ip=3, trust_proxy=True)
    codes = [
        await login_status(
            api.app,
            "10.0.0.1",
            f"user{i}",
            [("x-forwarded-for", f"192.0.2.{i}"), ("x-forwarded-for", "203.0.113.50")],
        )
        for i in range(6)
    ]
    assert codes.count(429) == 3
    assert api.security.audit.tail(1)[0].client_ip == "203.0.113.50"


async def test_forwarded_header_is_ignored_without_a_trusted_proxy(make_api: ApiFactory) -> None:
    api = await make_api(rate_login_per_ip=3)
    codes = [
        await login_status(api.app, "203.0.113.77", f"user{i}", [("x-forwarded-for", f"192.0.2.{i}")]) for i in range(5)
    ]
    assert codes == [401, 401, 401, 429, 429]


async def test_ipv6_addresses_of_one_network_share_a_limit(make_api: ApiFactory) -> None:
    # QA-09: the limiter keys on the full IPv6 address, and one customer usually holds a /64
    api = await make_api(rate_login_per_ip=3)
    codes = [await login_status(api.app, f"2001:db8:1:1::{i:x}", f"user{i}") for i in range(6)]
    assert 429 in codes


async def test_a_stranger_cannot_lock_an_approver_out(make_api: ApiFactory) -> None:
    # QA-07: five wrong passwords from anywhere lock the real approver out
    api = await make_api()
    for _ in range(5):
        assert await login_status(api.app, "192.0.2.66", "alma") == 401
    r = await api.anonymous().post(f"{P}/auth/login", json={"username": "alma", "password": PASSWORDS["alma"]})
    assert r.status_code == 200


async def test_parallel_guesses_do_not_get_past_the_lock(make_api: ApiFactory) -> None:
    # QA-08: attempts are counted before the slow hash, so a burst gets no more guesses than a queue
    api = await make_api(rate_login_per_ip=100)
    await asyncio.gather(*[login_status(api.app, "192.0.2.66", "otto") for _ in range(20)])
    assert guesses(api) == LOCK_AFTER


async def test_guesses_from_many_networks_are_bounded(make_api: ApiFactory) -> None:
    api = await make_api()
    await asyncio.gather(*[login_status(api.app, f"192.0.2.{i}", "otto") for i in range(LOCK_AFTER_ALL + 10)])
    assert guesses(api) == LOCK_AFTER_ALL


def guesses(api: Api) -> int:
    return sum(e.details.get("reason") == "wrong_password" for e in api.security.audit.tail(200))


async def test_a_viewer_cannot_grow_the_audit_log_without_limit(make_api: ApiFactory) -> None:
    # QA-10: refusals are audited before any rate limit applies
    api = await make_api(rate_reads_per_user=20, rate_writes_per_user=20)
    viewer = await api.client("viewer")
    limit = api.settings.rate_reads_per_user
    codes = {(await viewer.post(f"{P}/sim/advance", json={"ticks": 1})).status_code for _ in range(limit + 10)}
    assert 429 in codes


async def test_refused_requests_do_not_spend_the_investigation_budget(make_api: ApiFactory) -> None:
    # QA-13: the hourly investigation limit is spent before the alert is checked
    api = await make_api(rate_investigations_per_user_hour=2)
    operator = await api.client("operator")
    for _ in range(2):
        r = await operator.post(f"{P}/incidents", json={"alert_id": "alert:checkout:error_rate_high:t1"})
        assert r.status_code == 404
    await break_checkout(operator)
    assert (await operator.post(f"{P}/incidents", json={})).status_code == 202


# --- slow and ambiguous bodies ------------------------------------------------------------------------


async def raw_post(app: Any, headers: list[tuple[bytes, bytes]], receive: Any) -> tuple[int, dict[bytes, bytes]]:
    sent: list[Message] = []

    async def send(message: Message) -> None:
        sent.append(message)

    scope = {"type": "http", "method": "POST", "path": f"{P}/auth/login", "query_string": b"", "headers": headers}
    await app(scope, receive, send)
    return sent[0]["status"], dict(sent[0]["headers"])


async def test_a_body_that_never_finishes_is_given_up() -> None:
    # QA-24
    async def app(scope: Any, receive: Any, send: Any) -> None:
        while (await receive()).get("more_body"):
            pass

    parts = [{"type": "http.request", "body": b"{", "more_body": True}]

    async def receive() -> Message:
        if parts:
            return parts.pop()
        await asyncio.Event().wait()
        raise AssertionError

    limited = BodyLimitMiddleware(app, max_bytes=100, timeout_s=0.05)
    status, headers = await raw_post(limited, [], receive)
    assert (status, headers[b"connection"]) == (408, b"close")


async def test_a_long_wait_after_the_body_is_not_cut() -> None:
    """Event streams wait for the disconnect long after their (empty) body arrived."""
    messages = [{"type": "http.request", "body": b"", "more_body": False}]

    async def receive() -> Message:
        if messages:
            return messages.pop()
        await asyncio.sleep(0.15)
        return {"type": "http.disconnect"}

    async def app(scope: Any, receive: Any, send: Any) -> None:
        await receive()
        assert (await receive())["type"] == "http.disconnect"
        await send({"type": "http.response.start", "status": 200, "headers": []})

    assert (await raw_post(BodyLimitMiddleware(app, max_bytes=100, timeout_s=0.05), [], receive))[0] == 200


async def test_two_body_lengths_are_refused() -> None:
    # QA-28
    async def app(scope: Any, receive: Any, send: Any) -> None:
        raise AssertionError("must not be reached")

    headers = [(b"content-length", b"4"), (b"transfer-encoding", b"chunked")]
    status, answer = await raw_post(BodyLimitMiddleware(app, max_bytes=100), headers, None)
    assert (status, answer[b"connection"]) == (400, b"close")
