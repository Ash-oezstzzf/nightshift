"""C-12, T-09, T-11, T-25: strict request models, ID patterns, JSON only, the body limit, and error
envelopes that never echo the input."""

from __future__ import annotations

from typing import Any

import pytest

from tests.api.conftest import Api

ECHO = "zz-echo-marker"


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/v1/sim/advance", {"ticks": "5"}),
        ("/api/v1/sim/advance", {"ticks": 5.0}),
        ("/api/v1/sim/advance", {"ticks": 0}),
        ("/api/v1/sim/advance", {"ticks": 61}),
        ("/api/v1/sim/advance", {"ticks": True}),
        ("/api/v1/sim/advance", {}),
        ("/api/v1/sim/advance", {"ticks": 1, "extra": ECHO}),
        ("/api/v1/sim/reset", {"scenario_id": "../../etc/passwd"}),
        ("/api/v1/sim/reset", {"scenario_id": f"s01-{ECHO.upper()}"}),
        ("/api/v1/sim/reset", {"seed": -1}),
        ("/api/v1/sim/reset", {"seed": 2**31}),
        ("/api/v1/sim/reset", {"seed": "7"}),
        ("/api/v1/sim/faults", {"type": ECHO, "target": "checkout"}),
        ("/api/v1/sim/faults", {"type": "bad_deploy", "target": "Checkout"}),
        ("/api/v1/sim/faults", {"type": "bad_deploy", "target": "checkout", "delay_ticks": 121}),
        (
            "/api/v1/sim/faults",
            {"type": "bad_deploy", "target": "checkout", "params": {"a": 1, "b": 2, "c": 3, "d": 4, "e": 5}},
        ),
        ("/api/v1/sim/faults", {"type": "bad_deploy", "target": "checkout", "params": {"Bad Key": 1}}),
        ("/api/v1/sim/faults", {"type": "bad_deploy", "target": "checkout", "params": {"version": "x" * 41}}),
        ("/api/v1/sim/faults", {"type": "bad_deploy", "target": "checkout", "params": {"version": "v2.3.9\n"}}),
        ("/api/v1/incidents", {"alert_id": f"alert:{ECHO}"}),
        ("/api/v1/incidents", {"note": "x" * 501}),
        ("/api/v1/incidents", {"note": "bad\x00note"}),
        ("/api/v1/incidents", {"note": ""}),
        ("/api/v1/incidents", {"note": 5}),
    ],
)
async def test_c12_strict_bodies(api: Api, path: str, body: dict[str, Any]) -> None:
    operator = await api.client("operator")
    r = await operator.post(path, json=body)
    assert r.status_code == 422, (path, body, r.text)
    error = r.json()["error"]
    assert error["code"] == "validation_error" and error["fields"]
    assert ECHO not in r.text and ECHO.upper() not in r.text
    assert api.manager.shop.sim.tick == 60


@pytest.mark.parametrize(
    "body",
    [
        {"proposal_sha256": "A" * 64},
        {"proposal_sha256": "a" * 63},
        {"proposal_sha256": "a" * 64, "note": "n" * 501},
        {"proposal_sha256": "a" * 64, "by": "mallory"},
        {},
    ],
)
async def test_c12_decision_body(api: Api, body: dict[str, Any]) -> None:
    approver = await api.client("approver")
    r = await approver.post("/api/v1/incidents/inc-000000000000/approve", json=body)
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"


async def test_c12_json_only_and_body_limit(api: Api) -> None:
    operator = await api.client("operator")
    r = await operator.post("/api/v1/sim/advance", content=b"ticks=5", headers={"Content-Type": "text/plain"})
    assert r.status_code == 415 and r.json()["error"]["code"] == "unsupported_media_type"
    big = {"note": "x" * (api.settings.max_body_bytes + 10)}
    r = await operator.post("/api/v1/incidents", json=big)
    assert r.status_code == 413 and r.json()["error"]["code"] == "payload_too_large"
    r = await operator.post("/api/v1/sim/advance", content=b"[1, 2]", headers={"Content-Type": "application/json"})
    assert r.status_code == 422
    r = await operator.post("/api/v1/sim/advance", content=b"{bad json", headers={"Content-Type": "application/json"})
    assert r.status_code == 422


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/incidents/inc-ABCDEF123456",
        "/api/v1/incidents/inc-123",
        "/api/v1/incidents/inc-0000000000001",
        "/api/v1/incidents/..%2F..%2Fetc",
    ],
)
async def test_t11_incident_id_pattern(api: Api, path: str) -> None:
    viewer = await api.client("viewer")
    r = await viewer.get(path)
    assert r.status_code in (404, 422)
    assert r.headers["content-type"].startswith("application/json")


async def test_audit_limit_validated(api: Api) -> None:
    approver = await api.client("approver")
    assert (await approver.get("/api/v1/audit?limit=0")).status_code == 422
    assert (await approver.get("/api/v1/audit?limit=501")).status_code == 422
    r = await approver.get("/api/v1/audit?limit=2")
    assert r.status_code == 200 and len(r.json()) == 1  # only the login so far


async def test_rate_limits_by_bucket(make_api: Any) -> None:
    api = await make_api(rate_reads_per_user=3, rate_writes_per_user=2)
    viewer = await api.client("viewer")
    codes = [(await viewer.get("/api/v1/state")).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]
    operator = await api.client("operator")
    codes = [(await operator.post("/api/v1/sim/advance", json={"ticks": 1})).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    assert (await operator.get("/api/v1/state")).status_code == 200  # reads have their own bucket
