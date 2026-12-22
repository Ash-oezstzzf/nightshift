"""Races and staleness around approval, and an audit log under attack."""

from __future__ import annotations

import asyncio
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

from nightshift.agent.executor import Executor
from nightshift.security.audit import AuditLog
from tests.api.conftest import ApiFactory, awaiting_incident, start_incident, wait_closed, wait_until

P = "/api/v1"


async def settled(api: Any) -> None:
    if api.manager.task is not None:
        await asyncio.wait([api.manager.task])


async def test_racing_decisions_run_the_fix_once(make_api: ApiFactory) -> None:
    api = await make_api()
    incident_id, sha, approver = await awaiting_incident(api)
    await settled(api)
    url, body = f"{P}/incidents/{incident_id}", {"proposal_sha256": sha}
    calls = [approver.post(f"{url}/approve", json=body) for _ in range(10)]
    calls += [approver.post(f"{url}/reject", json=body) for _ in range(5)]
    codes = [r.status_code for r in await asyncio.gather(*calls)]
    assert sorted(codes) == [200] + [409] * 14
    await wait_closed(api, incident_id)
    entries = api.security.audit.tail(200)
    decided = [e for e in entries if e.action in ("fix.approved", "fix.rejected") and e.outcome == "success"]
    assert len(decided) == 1
    assert [e.action for e in entries].count("fix.executed") <= 1
    assert api.security.audit.verify() == (True, None)


async def test_proposal_from_before_a_reset_is_refused(make_api: ApiFactory) -> None:
    api = await make_api()
    incident_id, sha, approver = await awaiting_incident(api)
    await settled(api)
    operator = await api.client("operator")
    assert (await operator.post(f"{P}/sim/reset", json={})).status_code == 200
    r = await approver.post(f"{P}/incidents/{incident_id}/approve", json={"proposal_sha256": sha})
    assert (r.status_code, r.json()["error"]["code"]) == (409, "stale_proposal")
    assert "fix.executed" not in api.audit_actions()


async def test_proposal_goes_stale_when_the_shop_moved_on(make_api: ApiFactory) -> None:
    # QA-11: only a reset makes a proposal stale, not time or new faults
    api = await make_api()
    incident_id, sha, approver = await awaiting_incident(api)
    await settled(api)
    operator = await api.client("operator")
    fault = {"type": "cache_outage", "target": "redis"}
    assert (await operator.post(f"{P}/sim/faults", json=fault)).status_code == 200
    assert (await operator.post(f"{P}/sim/advance", json={"ticks": 60})).status_code == 200
    r = await approver.post(f"{P}/incidents/{incident_id}/approve", json={"proposal_sha256": sha})
    assert r.status_code == 409


async def test_a_waiting_proposal_is_not_evicted(make_api: ApiFactory) -> None:
    # QA-12: history is trimmed by age only, so a proposal that waits for a decision can vanish
    api = await make_api(max_incidents_kept=2)
    incident_id, sha, approver = await awaiting_incident(api)
    operator = await api.client("operator")
    for _ in range(2):
        await settled(api)
        await start_incident(operator)
    await settled(api)
    r = await approver.post(f"{P}/incidents/{incident_id}/reject", json={"proposal_sha256": sha})
    assert r.status_code == 200


async def test_shutdown_during_a_fix_reports_the_fix(make_api: ApiFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    # QA-14: the record says the run was stopped although the fix ran
    api = await make_api()
    incident_id, sha, approver = await awaiting_incident(api)
    await settled(api)
    started, release = threading.Event(), threading.Event()
    real = Executor.execute

    def slow(self: Executor, *args: Any, **kwargs: Any) -> Any:
        started.set()
        release.wait(5)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Executor, "execute", slow)
    r = await approver.post(f"{P}/incidents/{incident_id}/approve", json={"proposal_sha256": sha})
    assert r.status_code == 200
    await wait_until(started.is_set)
    api.manager.begin_shutdown()
    release.set()
    await api.manager.shutdown()
    if "fix.executed" not in api.audit_actions():
        pytest.fail("the fix did not run, so this test proves nothing")
    assert api.manager.require(incident_id).record.action is not None


# --- audit log ---------------------------------------------------------------------------------------


async def test_damaged_audit_log_blocks_approval(make_api: ApiFactory) -> None:
    api = await make_api()
    incident_id, sha, approver = await awaiting_incident(api)
    await settled(api)
    damage(api.settings.audit_log)
    r = await approver.post(f"{P}/incidents/{incident_id}/approve", json={"proposal_sha256": sha})
    assert r.status_code == 503
    assert not [c for c in api.app.state.shop.sim.changes() if c.kind == "rollback"]


async def test_ready_reports_a_damaged_audit_log(make_api: ApiFactory) -> None:
    # QA-05: readiness only opens the file
    api = await make_api()
    await api.client("viewer")
    damage(api.settings.audit_log)
    r = await api.anonymous().get(f"{P}/ready")
    assert r.json()["checks"]["audit_log"] != "ok"


def damage(path: Path) -> None:
    raw = path.read_bytes()
    path.write_bytes(raw[:-20] + b"XXXX" + raw[-16:])


WRITER = """
import sys
from pathlib import Path
from nightshift.security.audit import AuditLog
log = AuditLog(Path(sys.argv[1]))
print("ready", flush=True)
sys.stdin.readline()
for _ in range(40):
    log.append("qa.write", actor="qa", role="none", outcome="success")
"""


def test_two_processes_keep_one_chain(tmp_path: Path) -> None:
    # QA-04: the append lock is per process, so the CLI and the API can chain from the same entry
    path = tmp_path / "audit.jsonl"
    writers = [
        subprocess.Popen(  # noqa: S603 - our own interpreter and a fixed script
            [sys.executable, "-c", WRITER, str(path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
        )
        for _ in range(3)
    ]
    for w in writers:
        assert w.stdout is not None and w.stdout.readline().strip() == "ready"
    for w in writers:
        assert w.stdin is not None
        w.stdin.write("go\n")
        w.stdin.flush()
    for w in writers:
        w.communicate(timeout=60)
    assert AuditLog(path).verify() == (True, None)
