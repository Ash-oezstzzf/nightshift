"""SPEC section 17: graceful shutdown. A running investigation or fix ends with one safe error event,
event streams close, nothing new starts, and the audit log records what was interrupted."""

from __future__ import annotations

import asyncio
import threading
from typing import Any

import pytest

from nightshift.agent.executor import Executor
from nightshift.api.incidents import FIX_RAN_MESSAGE, SHUTDOWN_MESSAGE
from nightshift.contracts import ActionResult
from tests.api.conftest import (
    Api,
    ApiFactory,
    ScriptedModel,
    awaiting_incident,
    break_checkout,
    parse_sse,
    start_incident,
    wait_status,
    wait_until,
)


def errors(api: Api, incident_id: str) -> list[dict[str, Any]]:
    return [e.data for e in api.manager.require(incident_id).events if e.type == "error"]


async def running(make_api: ApiFactory) -> tuple[Api, str]:
    api = await make_api(ScriptedModel(gate=asyncio.Event()))
    operator = await api.client("operator")
    await break_checkout(operator)
    return api, await start_incident(operator)


async def test_running_investigation_ends_safely_and_streams_close(make_api: ApiFactory) -> None:
    api, incident_id = await running(make_api)
    viewer = await api.client("viewer")
    stream = asyncio.create_task(viewer.get(f"/api/v1/incidents/{incident_id}/events"))
    await wait_until(lambda: api.manager.open_streams("vera") == 1 and api.model.calls > 0)
    await api.manager.shutdown()
    response = await asyncio.wait_for(stream, 5)
    types = [b["event"] for b in parse_sse(response.text) if "event" in b]
    assert types[0] == "incident.opened"
    inc = api.manager.require(incident_id)
    assert inc.record.status == "error" and inc.closed
    assert errors(api, incident_id) == [{"message": SHUTDOWN_MESSAGE}]
    assert [e.type for e in inc.events][-2:] == ["error", "incident.closed"]
    assert api.audit_actions()[-2:] == ["incident.interrupted", "system.shutdown"]
    assert api.security.audit.verify() == (True, None)
    assert api.manager.open_streams("vera") == 0


async def test_streams_of_waiting_incidents_close_and_new_work_is_refused(api: Api) -> None:
    incident_id, sha, approver = await awaiting_incident(api)
    stream = asyncio.create_task(approver.get(f"/api/v1/incidents/{incident_id}/events"))
    await wait_until(lambda: api.manager.open_streams("alma") == 1)
    api.manager.begin_shutdown()
    assert (await asyncio.wait_for(stream, 5)).status_code == 200
    operator = await api.client("operator")
    for client, path, body in (
        (operator, "/api/v1/incidents", {"note": "slow"}),
        (operator, "/api/v1/sim/advance", {"ticks": 1}),
        (approver, f"/api/v1/incidents/{incident_id}/approve", {"proposal_sha256": sha}),
    ):
        r = await client.post(path, json=body)
        assert r.status_code == 503, path
    assert api.manager.require(incident_id).record.status == "awaiting_approval"


async def test_run_that_never_got_to_start_is_still_closed(make_api: ApiFactory) -> None:
    """Cancelling a task before its first step skips its own handlers: shutdown must close the incident."""
    api, incident_id = await running(make_api)
    assert api.manager.task is not None
    api.manager.task.cancel()
    await asyncio.wait([api.manager.task])
    inc = api.manager.require(incident_id)
    inc.closed, inc.record.status = False, "investigating"
    api.manager._task = asyncio.create_task(asyncio.sleep(60))
    await api.manager.shutdown()
    assert api.manager.require(incident_id).closed
    assert errors(api, incident_id)[-1] == {"message": SHUTDOWN_MESSAGE}


async def test_shutdown_requested_before_the_task_exists_still_cancels_it(make_api: ApiFactory) -> None:
    """A request already in flight may start its run just after the shutdown signal."""
    api = await make_api(ScriptedModel(gate=asyncio.Event()))
    operator = await api.client("operator")
    await break_checkout(operator)
    real = api.manager.audit_required

    async def signal_then_audit(*args: Any, **kwargs: Any) -> None:
        api.manager.begin_shutdown()
        await real(*args, **kwargs)

    api.manager.audit_required = signal_then_audit  # type: ignore[method-assign]
    incident_id = await start_incident(operator)
    await asyncio.wait_for(api.manager.shutdown(), 5)
    assert api.manager.require(incident_id).record.status == "error"
    assert "incident.interrupted" in api.audit_actions()


async def test_c10_fix_cut_off_by_shutdown_is_still_audited(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    """Cancelling cannot stop the executor's thread, so its audit entry must be written regardless."""
    incident_id, sha, approver = await awaiting_incident(api)
    entered, release = threading.Event(), threading.Event()
    real = Executor.execute

    def slow(self: Executor, *args: Any) -> ActionResult:
        entered.set()
        release.wait(10)
        return real(self, *args)

    monkeypatch.setattr(Executor, "execute", slow)
    r = await approver.post(f"/api/v1/incidents/{incident_id}/approve", json={"proposal_sha256": sha})
    assert r.status_code == 200
    await wait_until(entered.is_set)
    stopping = asyncio.create_task(api.manager.shutdown())
    await asyncio.sleep(0.05)
    release.set()
    await asyncio.wait_for(stopping, 10)
    await wait_until(lambda: "fix.executed" in api.audit_actions())
    assert errors(api, incident_id) == [{"message": FIX_RAN_MESSAGE}]


async def test_signal_handler_path_reaches_the_loop(make_api: ApiFactory) -> None:
    api, incident_id = await running(make_api)
    thread = threading.Thread(target=api.manager.request_shutdown_threadsafe)
    thread.start()
    thread.join()
    await wait_status(api, incident_id, "error")
    assert api.manager.closing
