"""Investigations through the API: the status machine, 409 busy, the model check, the hourly limit
per user (C-22, T-27), bounded history (T-28) and safe failures."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from nightshift.agent.llm import ModelStatus
from nightshift.api import readiness as readiness_module
from nightshift.api.incidents import FAILED_MESSAGE, TOOLS_DOWN_MESSAGE
from nightshift.security.audit import AuditError
from tests.api.conftest import (
    Api,
    ApiFactory,
    ScriptedModel,
    break_checkout,
    start_incident,
    wait_closed,
    wait_status,
    wait_until,
)


async def test_start_and_read_incident(api: Api) -> None:
    operator = await api.client("operator")
    state = await break_checkout(operator)
    alert_id = state["alerts"][0]["id"]
    incident_id = await start_incident(operator, {"alert_id": alert_id})
    assert incident_id.startswith("inc-") and len(incident_id) == 16
    record = await wait_status(api, incident_id, "awaiting_approval")
    assert record["started_by"] == "otto"
    assert record["context"]["alerts"][0]["id"] == alert_id
    assert record["investigation"]["status"] == "diagnosed"
    assert record["proposal_sha256"]
    viewer = await api.client("viewer")
    listed = (await viewer.get("/api/v1/incidents")).json()
    assert listed[0]["id"] == incident_id and listed[0]["status"] == "awaiting_approval"
    assert listed[0]["title"].startswith("checkout: error rate high")
    one = await viewer.get(f"/api/v1/incidents/{incident_id}")
    assert one.status_code == 200 and one.json()["id"] == incident_id
    assert (await viewer.get(f"/api/v1/incidents/{incident_id}/postmortem")).status_code == 404
    types = [e.type for e in api.manager.require(incident_id).events]
    assert types[0] == "incident.opened" and types[-2:] == ["diagnosis.ready", "approval.requested"]
    assert "investigation.started" in api.audit_actions() and "investigation.finished" in api.audit_actions()


async def test_unknown_incident_and_bad_id(api: Api) -> None:
    viewer = await api.client("viewer")
    assert (await viewer.get("/api/v1/incidents/inc-000000000000")).status_code == 404
    bad = await viewer.get("/api/v1/incidents/INC-1")
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "validation_error"
    assert (await viewer.get("/api/v1/incidents/inc-000000000000/postmortem")).status_code == 404


async def test_alert_must_be_firing(api: Api) -> None:
    operator = await api.client("operator")
    r = await operator.post("/api/v1/incidents", json={"alert_id": "alert:checkout:error_rate_high:t1"})
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"
    assert not api.manager.busy


async def test_nothing_firing_needs_a_note(api: Api) -> None:
    operator = await api.client("operator")
    r = await operator.post("/api/v1/incidents", json={})
    assert r.status_code == 422 and r.json()["error"]["fields"] == {"note": "Field required."}
    assert not api.manager.busy


async def test_no_incident_closes_without_approval(make_api: ApiFactory) -> None:
    api = await make_api(ScriptedModel(mode="no_incident"))
    operator = await api.client("operator")
    incident_id = await start_incident(operator, {"note": "checkout felt slow"})
    await wait_closed(api, incident_id)
    inc = api.manager.require(incident_id)
    assert inc.record.status == "no_incident" and inc.record.proposal_sha256 is None
    assert inc.title == "checkout felt slow"
    types = [e.type for e in inc.events]
    assert "approval.requested" not in types and types[-1] == "incident.closed"


async def test_invalid_diagnosis_closes_without_fix(make_api: ApiFactory) -> None:
    api = await make_api(ScriptedModel(mode="invalid"))
    operator = await api.client("operator")
    await break_checkout(operator)
    incident_id = await start_incident(operator)
    await wait_closed(api, incident_id)
    inc = api.manager.require(incident_id)
    assert inc.record.status == "invalid" and inc.record.diagnosis is None
    ready = next(e for e in inc.events if e.type == "diagnosis.ready")
    assert ready.data == {"status": "invalid", "diagnosis": None, "proposal_sha256": None}
    assert "approval.requested" not in [e.type for e in inc.events]


async def test_incident_without_fix_is_unresolved(make_api: ApiFactory) -> None:
    api = await make_api(ScriptedModel(mode="no_fix"))
    operator = await api.client("operator")
    await break_checkout(operator)
    incident_id = await start_incident(operator)
    await wait_closed(api, incident_id)
    assert api.manager.require(incident_id).record.status == "unresolved"


async def test_model_error_gives_safe_error_event(make_api: ApiFactory) -> None:
    api = await make_api(ScriptedModel(mode="error"))
    operator = await api.client("operator")
    await break_checkout(operator)
    incident_id = await start_incident(operator)
    await wait_closed(api, incident_id)
    inc = api.manager.require(incident_id)
    assert inc.record.status == "error"
    error = next(e for e in inc.events if e.type == "error")
    assert error.data["message"] == "The model server is unreachable."
    entry = next(e for e in reversed(api.security.audit.tail(100)) if e.action == "investigation.finished")
    assert entry.outcome == "failure"


async def test_tools_unreachable_ends_safely(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    from nightshift.api import incidents

    class Broken:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> Any:
            raise ConnectionError(r"C:\secret\path refused")

        async def __aexit__(self, *args: Any) -> None:
            return None

    monkeypatch.setattr(incidents, "MCPToolClient", Broken)
    operator = await api.client("operator")
    await break_checkout(operator)
    incident_id = await start_incident(operator)
    await wait_closed(api, incident_id)
    inc = api.manager.require(incident_id)
    assert inc.record.status == "error"
    assert [e.data for e in inc.events if e.type == "error"] == [{"message": TOOLS_DOWN_MESSAGE}]


async def test_unexpected_failure_is_generic(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    def explode(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("internal detail")

    monkeypatch.setattr(api.manager, "_conclude", explode)
    operator = await api.client("operator")
    await break_checkout(operator)
    incident_id = await start_incident(operator)
    await wait_closed(api, incident_id)
    inc = api.manager.require(incident_id)
    assert [e.data for e in inc.events if e.type == "error"] == [{"message": FAILED_MESSAGE}]


async def test_c22_one_investigation_at_a_time(make_api: ApiFactory) -> None:
    model = ScriptedModel(gate=asyncio.Event())
    api = await make_api(model)
    operator = await api.client("operator")
    await break_checkout(operator)
    incident_id = await start_incident(operator)
    assert api.manager.busy
    for path, body in (
        ("/api/v1/incidents", {}),
        ("/api/v1/sim/reset", {}),
        ("/api/v1/sim/advance", {"ticks": 1}),
        ("/api/v1/sim/faults", {"type": "cache_outage", "target": "redis"}),
    ):
        r = await operator.post(path, json=body)
        assert r.status_code == 409 and r.json()["error"]["code"] == "busy", path
    viewer = await api.client("viewer")
    assert (await viewer.get("/api/v1/state")).status_code == 200  # reads still work
    assert model.gate is not None
    model.gate.set()
    await wait_status(api, incident_id, "awaiting_approval")
    await wait_until(lambda: not api.manager.busy)
    assert (await operator.post("/api/v1/sim/advance", json={"ticks": 1})).status_code == 200


async def test_model_unavailable_is_503(make_api: ApiFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    async def missing(settings: Any, **kwargs: Any) -> ModelStatus:
        return ModelStatus(model=settings.model, available=False, status="missing")

    monkeypatch.setattr(readiness_module, "check_model", missing)
    api = await make_api(ollama=True)
    operator = await api.client("operator")
    r = await operator.post("/api/v1/incidents", json={"note": "slow"})
    assert r.status_code == 503 and r.json()["error"]["code"] == "model_unavailable"
    assert not api.manager.busy and api.manager.newest_first() == []


async def test_c22_hourly_investigation_limit(make_api: ApiFactory) -> None:
    api = await make_api(ScriptedModel(mode="no_incident"), rate_investigations_per_user_hour=2)
    operator = await api.client("operator")
    for _ in range(2):
        incident_id = await start_incident(operator, {"note": "slow"})
        await wait_closed(api, incident_id)
    r = await operator.post("/api/v1/incidents", json={"note": "slow"})
    assert r.status_code == 429 and r.json()["error"]["code"] == "rate_limited"
    assert int(r.headers["Retry-After"]) > 0
    assert len(api.manager.newest_first()) == 2
    assert "rate_limited" in api.audit_actions()


async def test_t28_history_is_bounded(make_api: ApiFactory) -> None:
    api = await make_api(ScriptedModel(mode="no_incident"), max_incidents_kept=2)
    operator = await api.client("operator")
    ids = []
    for _ in range(3):
        incident_id = await start_incident(operator, {"note": "slow"})
        await wait_closed(api, incident_id)
        ids.append(incident_id)
    kept = [i.record.id for i in api.manager.newest_first()]
    assert kept == [ids[2], ids[1]]
    viewer = await api.client("viewer")
    assert (await viewer.get(f"/api/v1/incidents/{ids[0]}")).status_code == 404


async def test_audit_failure_refuses_investigation(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    operator = await api.client("operator")
    await break_checkout(operator)

    def broken(*args: Any, **kwargs: Any) -> Any:
        raise AuditError("nope")

    monkeypatch.setattr(api.security.audit, "append", broken)
    r = await operator.post("/api/v1/incidents", json={})
    assert r.status_code == 503
    assert api.manager.newest_first() == [] and not api.manager.busy


async def test_long_note_title_is_shortened(make_api: ApiFactory) -> None:
    api = await make_api(ScriptedModel(mode="no_incident"))
    operator = await api.client("operator")
    incident_id = await start_incident(operator, {"note": "slow " * 40})
    await wait_closed(api, incident_id)
    title = api.manager.require(incident_id).title
    assert len(title) == 80 and title.endswith("...")
