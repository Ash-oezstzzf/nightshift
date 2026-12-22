"""SSE (T-26, T-53): ordered events with SSE ids, replay of past events, resume with Last-Event-ID,
the heartbeat comment, the per-user stream limit, and streams closing after `incident.closed`."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from fastapi import routing as fastapi_routing
from starlette.types import Message, Scope

from tests.api.conftest import (
    Api,
    ApiFactory,
    ScriptedModel,
    awaiting_incident,
    break_checkout,
    parse_sse,
    start_incident,
    wait_closed,
    wait_status,
    wait_until,
)


def events_of(response: httpx.Response) -> list[dict[str, str]]:
    return [b for b in parse_sse(response.text) if "event" in b]


async def test_t53_stream_delivers_ordered_events_live(make_api: ApiFactory) -> None:
    model = ScriptedModel(gate=asyncio.Event())
    api = await make_api(model)
    operator = await api.client("operator")
    await break_checkout(operator)
    incident_id = await start_incident(operator)
    viewer = await api.client("viewer")
    stream = asyncio.create_task(viewer.get(f"/api/v1/incidents/{incident_id}/events"))
    await wait_until(lambda: api.manager.open_streams("vera") == 1)
    assert model.gate is not None
    model.gate.set()
    record = await wait_status(api, incident_id, "awaiting_approval")
    approver = await api.client("approver")
    r = await approver.post(
        f"/api/v1/incidents/{incident_id}/reject", json={"proposal_sha256": record["proposal_sha256"]}
    )
    assert r.status_code == 200
    response = await asyncio.wait_for(stream, 15)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-store"
    blocks = events_of(response)
    seqs = [int(b["id"]) for b in blocks]
    assert seqs == list(range(len(blocks)))
    types = [b["event"] for b in blocks]
    assert types[0] == "incident.opened" and types[-1] == "incident.closed"
    order = ["incident.opened", "step.started", "step.finished", "diagnosis.checked", "diagnosis.ready"]
    positions = [types.index(t) for t in order]
    assert positions == sorted(positions)
    assert types[-4:] == ["diagnosis.ready", "approval.requested", "approval.decided", "incident.closed"]
    for block in blocks:
        data = json.loads(block["data"])
        assert data["type"] == block["event"] and str(data["seq"]) == block["id"]
        assert data["incident_id"] == incident_id and data["at_ms"] >= 0
    assert api.manager.open_streams("vera") == 0


async def test_stream_replays_closed_incident_and_resumes(make_api: ApiFactory) -> None:
    api = await make_api(ScriptedModel(mode="no_incident"))
    operator = await api.client("operator")
    incident_id = await start_incident(operator, {"note": "slow"})
    await wait_closed(api, incident_id)
    total = len(api.manager.require(incident_id).events)
    viewer = await api.client("viewer")
    full = events_of(await viewer.get(f"/api/v1/incidents/{incident_id}/events"))
    assert [int(b["id"]) for b in full] == list(range(total))
    resumed = await viewer.get(f"/api/v1/incidents/{incident_id}/events", headers={"Last-Event-ID": "3"})
    assert [int(b["id"]) for b in events_of(resumed)] == list(range(4, total))
    past_end = await viewer.get(f"/api/v1/incidents/{incident_id}/events", headers={"Last-Event-ID": "999"})
    assert past_end.status_code == 200 and events_of(past_end) == []


async def test_bad_last_event_id_is_rejected(api: Api) -> None:
    viewer = await api.client("viewer")
    r = await viewer.get("/api/v1/incidents/inc-000000000000/events", headers={"Last-Event-ID": "abc"})
    assert r.status_code in (404, 422)
    operator = await api.client("operator")
    incident_id = await start_incident(operator, {"note": "slow"})
    await wait_until(lambda: api.manager.require(incident_id).closed or not api.manager.busy)
    r = await viewer.get(f"/api/v1/incidents/{incident_id}/events", headers={"Last-Event-ID": "-1"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"


async def test_stream_for_unknown_incident_is_404(api: Api) -> None:
    viewer = await api.client("viewer")
    r = await viewer.get("/api/v1/incidents/inc-000000000000/events")
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"
    assert api.manager.open_streams("vera") == 0


async def test_stream_needs_a_session(api: Api) -> None:
    r = await api.anonymous().get("/api/v1/incidents/inc-000000000000/events")
    assert r.status_code == 401


async def test_heartbeat_comment_keeps_stream_open(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fastapi_routing, "_PING_INTERVAL", 0.05)
    incident_id, sha, approver = await awaiting_incident(api)
    viewer = await api.client("viewer")
    stream = asyncio.create_task(viewer.get(f"/api/v1/incidents/{incident_id}/events"))
    await wait_until(lambda: api.manager.open_streams("vera") == 1)
    await asyncio.sleep(0.3)
    await approver.post(f"/api/v1/incidents/{incident_id}/reject", json={"proposal_sha256": sha})
    response = await asyncio.wait_for(stream, 15)
    comments = [b for b in parse_sse(response.text) if "comment" in b and "event" not in b]
    assert comments and comments[0]["comment"] == "ping"
    assert events_of(response)[-1]["event"] == "incident.closed"


async def test_t26_stream_limit_per_user(make_api: ApiFactory) -> None:
    api = await make_api(max_streams_per_user=2)
    incident_id, sha, approver = await awaiting_incident(api)
    viewer = await api.client("viewer")
    path = f"/api/v1/incidents/{incident_id}/events"
    streams = [asyncio.create_task(viewer.get(path)) for _ in range(2)]
    await wait_until(lambda: api.manager.open_streams("vera") == 2)
    third = await viewer.get(path)
    assert third.status_code == 429 and third.json()["error"]["code"] == "rate_limited"
    assert third.headers["Retry-After"]
    other_user = await api.client("operator")
    other = asyncio.create_task(other_user.get(path))
    await wait_until(lambda: api.manager.open_streams("otto") == 1)
    await approver.post(f"/api/v1/incidents/{incident_id}/reject", json={"proposal_sha256": sha})
    results = await asyncio.wait_for(asyncio.gather(*streams, other), 15)
    assert all(r.status_code == 200 for r in results)
    assert api.manager.open_streams("vera") == 0 and api.manager.open_streams("otto") == 0


async def test_t26_disconnect_releases_the_stream_slot(api: Api) -> None:
    """A browser tab that goes away must not keep holding one of the user's streams."""
    incident_id, _, _ = await awaiting_incident(api)
    viewer = await api.client("viewer")
    cookie = "; ".join(f"{c.name}={c.value}" for c in viewer.cookies.jar)
    gone = asyncio.Event()
    sent: list[Message] = []
    path = f"/api/v1/incidents/{incident_id}/events"
    scope: Scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "https",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": [(b"host", b"127.0.0.1"), (b"cookie", cookie.encode())],
        "client": ("198.51.100.99", 1234),
        "server": ("127.0.0.1", 443),
    }
    asked = False

    async def receive() -> Message:
        nonlocal asked
        if not asked:
            asked = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await gone.wait()
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        sent.append(message)

    request = asyncio.create_task(api.app(scope, receive, send))
    await wait_until(lambda: any(b"approval.requested" in m.get("body", b"") for m in sent))
    assert api.manager.open_streams("vera") == 1
    gone.set()
    await wait_until(lambda: api.manager.open_streams("vera") == 0)
    await asyncio.wait([request], timeout=5)
    assert request.done()
