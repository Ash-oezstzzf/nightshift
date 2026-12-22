"""C-08, T-05, T-08, threat model section 7: the approve and reject flows.

No fix runs without an authenticated approver, a CSRF token, the right state and the current proposal
hash; the audit entry is written first and a failed write refuses the action; reject leaves the shop
untouched; everything is audited.
"""

from __future__ import annotations

from typing import Any

import pytest

from nightshift.agent.executor import ExecutionRefused, Executor
from nightshift.api.incidents import FAILED_MESSAGE
from nightshift.contracts import proposal_sha256
from nightshift.security.audit import AuditError
from tests.api.conftest import (
    WRONG_FIX,
    Api,
    ApiFactory,
    ScriptedModel,
    awaiting_incident,
    break_checkout,
    start_incident,
    wait_closed,
    wait_status,
)


def checkout_version(api: Api) -> str:
    return next(s.version for s in api.manager.shop.sim.services() if s.name == "checkout")


async def test_c08_approve_runs_fix_verifies_and_writes_postmortem(api: Api) -> None:
    incident_id, sha, approver = await awaiting_incident(api)
    assert checkout_version(api) == "v2.3.1"
    r = await approver.post(f"/api/v1/incidents/{incident_id}/approve", json={"proposal_sha256": sha, "note": "ok"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "fixing"
    assert body["approval"]["by"] == "alma" and body["approval"]["role"] == "approver"
    assert body["approval"]["proposal_sha256"] == sha and body["approval"]["note"] == "ok"
    await wait_closed(api, incident_id)
    record = api.manager.require(incident_id).record
    assert record.status == "resolved"
    assert record.action is not None and record.action.ok
    assert record.verification is not None and record.verification.recovered
    assert record.postmortem is not None and record.postmortem.written_by == "model"
    assert checkout_version(api) == "v2.3.0"
    actions = api.audit_actions()
    assert actions.index("fix.approved") < actions.index("fix.executed")
    pm = await approver.get(f"/api/v1/incidents/{incident_id}/postmortem")
    assert pm.status_code == 200 and pm.json()["markdown"].startswith("# ")
    types = [e.type for e in api.manager.require(incident_id).events]
    tail = ["approval.decided", "fix.applied", "verification.finished", "postmortem.ready", "incident.closed"]
    assert types[-5:] == tail


async def test_c08_wrong_fix_ends_unresolved(make_api: ApiFactory) -> None:
    api = await make_api(ScriptedModel(fix=dict(WRONG_FIX)))
    incident_id, sha, approver = await awaiting_incident(api)
    r = await approver.post(f"/api/v1/incidents/{incident_id}/approve", json={"proposal_sha256": sha})
    assert r.status_code == 200
    await wait_closed(api, incident_id)
    record = api.manager.require(incident_id).record
    assert record.status == "unresolved"
    assert record.verification is not None and not record.verification.recovered
    assert record.postmortem is not None


@pytest.mark.parametrize("role", ["viewer", "operator"])
async def test_t30_approve_needs_approver_role(api: Api, role: str) -> None:
    incident_id, sha, _ = await awaiting_incident(api)
    client = await api.client(role)
    for verb in ("approve", "reject"):
        r = await client.post(f"/api/v1/incidents/{incident_id}/{verb}", json={"proposal_sha256": sha})
        assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden"
    assert api.manager.require(incident_id).record.status == "awaiting_approval"
    assert "authz.denied" in api.audit_actions()


async def test_c07_approve_needs_csrf(api: Api) -> None:
    incident_id, sha, approver = await awaiting_incident(api)
    del approver.headers["X-CSRF-Token"]
    r = await approver.post(f"/api/v1/incidents/{incident_id}/approve", json={"proposal_sha256": sha})
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_failed"
    r = await approver.post(
        f"/api/v1/incidents/{incident_id}/approve",
        json={"proposal_sha256": sha},
        headers={"X-CSRF-Token": "x" * 43},
    )
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_failed"
    assert api.manager.require(incident_id).record.status == "awaiting_approval"
    assert checkout_version(api) == "v2.3.1"


async def test_approve_without_session_is_401(api: Api) -> None:
    incident_id, sha, _ = await awaiting_incident(api)
    r = await api.anonymous().post(f"/api/v1/incidents/{incident_id}/approve", json={"proposal_sha256": sha})
    assert r.status_code == 401


async def test_t08_stale_proposal_is_409(api: Api) -> None:
    incident_id, sha, approver = await awaiting_incident(api)
    other = proposal_sha256(
        api.manager.require(incident_id).record.diagnosis.proposed_fix.model_copy(  # type: ignore[union-attr]
            update={"params": {"to_version": "v2.2.9"}}
        )
    )
    assert other != sha
    for verb in ("approve", "reject"):
        r = await approver.post(f"/api/v1/incidents/{incident_id}/{verb}", json={"proposal_sha256": other})
        assert r.status_code == 409 and r.json()["error"]["code"] == "stale_proposal"
    assert api.manager.require(incident_id).record.status == "awaiting_approval"
    assert checkout_version(api) == "v2.3.1"
    entries = [e for e in api.security.audit.tail(100) if e.action == "fix.approved"]
    assert entries and entries[-1].outcome == "denied" and entries[-1].details["reason"] == "stale_proposal"


async def test_stale_after_shop_reset(api: Api) -> None:
    incident_id, sha, approver = await awaiting_incident(api)
    operator = await api.client("operator")
    assert (await operator.post("/api/v1/sim/reset", json={})).status_code == 200
    r = await approver.post(f"/api/v1/incidents/{incident_id}/approve", json={"proposal_sha256": sha})
    assert r.status_code == 409 and r.json()["error"]["code"] == "stale_proposal"
    assert "reset" in r.json()["error"]["message"]
    r = await approver.post(f"/api/v1/incidents/{incident_id}/reject", json={"proposal_sha256": sha})
    assert r.status_code == 200 and r.json()["status"] == "rejected"  # rejecting is still possible: nothing runs


async def test_wrong_state_and_double_approval(api: Api) -> None:
    incident_id, sha, approver = await awaiting_incident(api)
    first = await approver.post(f"/api/v1/incidents/{incident_id}/approve", json={"proposal_sha256": sha})
    assert first.status_code == 200
    again = await approver.post(f"/api/v1/incidents/{incident_id}/approve", json={"proposal_sha256": sha})
    assert again.status_code == 409 and again.json()["error"]["code"] == "wrong_state"
    await wait_closed(api, incident_id)
    late = await approver.post(f"/api/v1/incidents/{incident_id}/reject", json={"proposal_sha256": sha})
    assert late.status_code == 409 and late.json()["error"]["code"] == "wrong_state"
    assert [e.type for e in api.manager.require(incident_id).events].count("fix.applied") == 1


async def test_wrong_state_while_investigating(make_api: ApiFactory) -> None:
    import asyncio

    model = ScriptedModel(gate=asyncio.Event())
    api = await make_api(model)
    operator = await api.client("operator")
    await break_checkout(operator)
    incident_id = await start_incident(operator)
    approver = await api.client("approver")
    r = await approver.post(f"/api/v1/incidents/{incident_id}/approve", json={"proposal_sha256": "a" * 64})
    assert r.status_code == 409 and r.json()["error"]["code"] == "wrong_state"
    model.gate.set()  # type: ignore[union-attr]
    await wait_status(api, incident_id, "awaiting_approval")


async def test_c10_audit_failure_refuses_approval(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    incident_id, sha, approver = await awaiting_incident(api)
    real_append = api.security.audit.append

    def broken(*args: Any, **kwargs: Any) -> Any:
        raise AuditError("disk full")

    monkeypatch.setattr(api.security.audit, "append", broken)
    r = await approver.post(f"/api/v1/incidents/{incident_id}/approve", json={"proposal_sha256": sha})
    assert r.status_code == 503 and r.json()["error"]["code"] == "internal"
    assert "disk" not in r.text
    record = api.manager.require(incident_id).record
    assert record.status == "awaiting_approval" and record.approval is None
    assert checkout_version(api) == "v2.3.1"
    assert not api.manager.busy
    monkeypatch.setattr(api.security.audit, "append", real_append)
    r = await approver.post(f"/api/v1/incidents/{incident_id}/approve", json={"proposal_sha256": sha})
    assert r.status_code == 200


async def test_c10_audit_failure_refuses_rejection(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    incident_id, sha, approver = await awaiting_incident(api)

    def broken(*args: Any, **kwargs: Any) -> Any:
        raise AuditError("disk full")

    monkeypatch.setattr(api.security.audit, "append", broken)
    r = await approver.post(f"/api/v1/incidents/{incident_id}/reject", json={"proposal_sha256": sha})
    assert r.status_code == 503
    assert api.manager.require(incident_id).record.status == "awaiting_approval"


async def test_reject_leaves_shop_unchanged_and_is_audited(api: Api) -> None:
    incident_id, sha, approver = await awaiting_incident(api)
    before = api.manager.shop.sim.state().model_dump()
    changes_before = len(api.manager.shop.sim.changes())
    r = await approver.post(f"/api/v1/incidents/{incident_id}/reject", json={"proposal_sha256": sha, "note": "no"})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "rejected" and body["approval"]["decision"] == "rejected"
    assert body["action"] is None
    assert api.manager.shop.sim.state().model_dump() == before
    assert len(api.manager.shop.sim.changes()) == changes_before
    assert checkout_version(api) == "v2.3.1"
    entry = next(e for e in reversed(api.security.audit.tail(100)) if e.action == "fix.rejected")
    assert entry.outcome == "success" and entry.actor == "alma" and entry.target == incident_id
    assert entry.details["proposal_sha256"] == sha
    types = [e.type for e in api.manager.require(incident_id).events]
    assert types[-2:] == ["approval.decided", "incident.closed"]


async def test_t05_body_cannot_name_the_approver(api: Api) -> None:
    incident_id, sha, approver = await awaiting_incident(api)
    for extra in ({"by": "someone-else"}, {"role": "approver"}, {"decision": "approved"}):
        r = await approver.post(f"/api/v1/incidents/{incident_id}/approve", json={"proposal_sha256": sha, **extra})
        assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"
    assert api.manager.require(incident_id).record.status == "awaiting_approval"


async def test_approve_unknown_incident_is_404(api: Api) -> None:
    approver = await api.client("approver")
    r = await approver.post("/api/v1/incidents/inc-000000000000/approve", json={"proposal_sha256": "a" * 64})
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"


async def test_approve_while_another_investigation_runs_is_busy(make_api: ApiFactory) -> None:
    import asyncio

    model = ScriptedModel()
    api = await make_api(model)
    incident_id, sha, approver = await awaiting_incident(api)
    model.gate = asyncio.Event()
    operator = await api.client("operator")
    second = await start_incident(operator, {"note": "checkout still feels slow"})
    r = await approver.post(f"/api/v1/incidents/{incident_id}/approve", json={"proposal_sha256": sha})
    assert r.status_code == 409 and r.json()["error"]["code"] == "busy"
    model.gate.set()
    await wait_status(api, second, "awaiting_approval")


async def test_failed_rejection_does_not_free_another_runs_slot(make_api: ApiFactory) -> None:
    """A rejection never holds the run slot, so failing one must not release a slot someone else holds."""
    api = await make_api()
    incident_id, sha, approver = await awaiting_incident(api)

    def broken(*args: Any, **kwargs: Any) -> Any:
        raise AuditError("disk full")

    api.security.audit.append = broken  # type: ignore[method-assign]
    api.manager._reserved = True
    r = await approver.post(f"/api/v1/incidents/{incident_id}/reject", json={"proposal_sha256": sha})
    assert r.status_code == 503
    assert api.manager.busy
    api.manager._reserved = False


@pytest.mark.parametrize("error", [ExecutionRefused("The action is not on the allow-list."), RuntimeError(r"C:\path")])
async def test_c28_executor_refusal_or_crash_is_audited_and_safe(
    api: Api, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    incident_id, sha, approver = await awaiting_incident(api)

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise error

    monkeypatch.setattr(Executor, "execute", refuse)
    r = await approver.post(f"/api/v1/incidents/{incident_id}/approve", json={"proposal_sha256": sha})
    assert r.status_code == 200
    await wait_closed(api, incident_id)
    inc = api.manager.require(incident_id)
    assert inc.record.status == "error" and inc.record.action is None
    message = next(e for e in inc.events if e.type == "error").data["message"]
    assert message == (str(error) if isinstance(error, ExecutionRefused) else FAILED_MESSAGE)
    entry = next(e for e in reversed(api.security.audit.tail(100)) if e.action == "fix.failed")
    assert entry.outcome == "failure" and entry.actor == "alma" and "path" not in str(entry.details)
    assert checkout_version(api) == "v2.3.1"


async def test_fix_the_shop_cannot_apply_is_unresolved_and_audited(api: Api) -> None:
    incident_id, sha, approver = await awaiting_incident(api)
    fix = api.manager.require(incident_id).record.diagnosis.proposed_fix  # type: ignore[union-attr]
    assert api.manager.shop.sim.apply_action(fix).ok  # someone already rolled back: the same fix now does nothing
    r = await approver.post(f"/api/v1/incidents/{incident_id}/approve", json={"proposal_sha256": sha})
    assert r.status_code == 200
    await wait_closed(api, incident_id)
    record = api.manager.require(incident_id).record
    assert record.status == "unresolved" and record.verification is None and record.postmortem is not None
    assert record.action is not None and not record.action.ok
    assert "fix.failed" in api.audit_actions() and "fix.executed" not in api.audit_actions()
