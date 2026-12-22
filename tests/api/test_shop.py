"""Shop routes: fault types, state, reset, faults and
advance, with their audit entries and refusals."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from nightshift.contracts import FAULT_TYPES
from nightshift.security.audit import AuditError
from tests.api.conftest import Api
from tests.sim.factories import SCENARIO_DESCRIPTION


async def test_fault_types(api: Api) -> None:
    viewer = await api.client("viewer")
    items = (await viewer.get("/api/v1/fault-types")).json()
    assert [i["type"] for i in items] == list(FAULT_TYPES)
    flag = next(i for i in items if i["type"] == "bad_flag")
    options = next(p for p in flag["params"] if p["type"] == "flag")["options"]
    assert "payment_provider_fallback" not in options and "new_pricing_engine" in options
    timeout = next(i for i in items if i["type"] == "provider_timeout")
    assert timeout["category"] == "dependency_timeout" and timeout["targets"] == ["payment-provider"]


async def test_state(api: Api) -> None:
    viewer = await api.client("viewer")
    state = (await viewer.get("/api/v1/state")).json()
    assert state["tick"] == 60 and len(state["services"]) == 12 and state["alerts"] == []


async def test_reset_healthy_and_from_scenario(api: Api, scenarios_dir: Path) -> None:
    operator = await api.client("operator")
    r = await operator.post("/api/v1/sim/reset", json={"seed": 5})
    assert r.status_code == 200 and r.json()["tick"] == 60 and r.json()["scenario_id"] is None
    r = await operator.post("/api/v1/sim/reset", json={"scenario_id": "s99-kitchen-sink"})
    state = r.json()
    assert r.status_code == 200 and state["tick"] == 60 and state["scenario_id"] == "s99-kitchen-sink"
    assert state["alerts"]
    assert SCENARIO_DESCRIPTION not in r.text
    r = await operator.post("/api/v1/sim/reset", json={"scenario_id": "s99-kitchen-sink", "seed": 3})
    assert r.status_code == 200
    assert api.manager.shop.sim.seed == 3
    missing = await operator.post("/api/v1/sim/reset", json={"scenario_id": "s01-not-there"})
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "not_found"
    entries = [e for e in api.security.audit.tail(100) if e.action == "sim.reset"]
    assert len(entries) == 3 and entries[0].actor == "otto"


async def test_fault_and_advance(api: Api) -> None:
    operator = await api.client("operator")
    r = await operator.post(
        "/api/v1/sim/faults",
        json={"type": "bad_flag", "target": "catalog", "params": {"flag": "new_pricing_engine", "error_rate": 0.5}},
    )
    assert r.status_code == 200
    r = await operator.post("/api/v1/sim/advance", json={"ticks": 6})
    assert r.status_code == 200 and r.json()["tick"] == 66
    assert r.json()["flags"]["new_pricing_engine"] is True
    actions = api.audit_actions()
    assert "sim.fault_injected" in actions and "sim.advanced" in actions


async def test_fault_delay(api: Api) -> None:
    operator = await api.client("operator")
    r = await operator.post("/api/v1/sim/faults", json={"type": "cache_outage", "target": "redis", "delay_ticks": 5})
    assert r.status_code == 200
    entry = next(e for e in reversed(api.security.audit.tail(10)) if e.action == "sim.fault_injected")
    assert entry.details["start_tick"] == 66


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"type": "cache_outage", "target": "checkout"}, "target"),
        ({"type": "bad_deploy", "target": "checkout", "params": {"bogus": 1}}, "params.bogus"),
        ({"type": "bad_deploy", "target": "checkout", "params": {"error_rate": 5}}, "params.error_rate"),
        ({"type": "bad_deploy", "target": "checkout", "params": {"error_rate": True}}, "params.error_rate"),
        ({"type": "bad_deploy", "target": "checkout", "params": {"version": "latest"}}, "params.version"),
        ({"type": "bad_flag", "target": "catalog", "params": {"flag": "one_click_checkout"}}, "params.flag"),
        ({"type": "bad_flag", "target": "payments", "params": {"flag": "payment_provider_fallback"}}, "target"),
    ],
)
async def test_fault_validation(api: Api, body: dict[str, Any], field: str) -> None:
    operator = await api.client("operator")
    r = await operator.post("/api/v1/sim/faults", json=body)
    assert r.status_code == 422, r.text
    assert field in r.json()["error"]["fields"]
    assert "sim.fault_injected" not in api.audit_actions()


async def test_fault_refused_by_simulator(api: Api) -> None:
    operator = await api.client("operator")
    body = {"type": "bad_flag", "target": "catalog", "params": {"flag": "new_pricing_engine"}}
    assert (await operator.post("/api/v1/sim/faults", json=body)).status_code == 200
    r = await operator.post("/api/v1/sim/faults", json=body)  # the flag already has a fault
    assert r.status_code == 422 and r.json()["error"]["fields"] == {}
    assert "new_pricing_engine" not in r.json()["error"]["message"]
    assert "sim.fault_refused" in api.audit_actions()


async def test_advance_past_end_of_day(api: Api) -> None:
    operator = await api.client("operator")
    api.manager.shop.sim.advance(1440 - 60 - 10)
    r = await operator.post("/api/v1/sim/advance", json={"ticks": 20})
    assert r.status_code == 409 and r.json()["error"]["code"] == "wrong_state"


async def test_audit_failure_refuses_shop_change(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    operator = await api.client("operator")

    def broken(*args: Any, **kwargs: Any) -> Any:
        raise AuditError("nope")

    monkeypatch.setattr(api.security.audit, "append", broken)
    for path, body in (
        ("/api/v1/sim/advance", {"ticks": 5}),
        ("/api/v1/sim/reset", {"seed": 9}),
        ("/api/v1/sim/faults", {"type": "cache_outage", "target": "redis"}),
    ):
        r = await operator.post(path, json=body)
        assert r.status_code == 503, path
    assert api.manager.shop.sim.tick == 60 and api.manager.shop.sim.seed == api.settings.seed
    assert api.manager.shop.generation == 0
