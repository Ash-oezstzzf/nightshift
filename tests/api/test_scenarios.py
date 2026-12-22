"""C-21, T-18: scenario answers (faults, noise, injections, truth) never leave through the API."""

from __future__ import annotations

from pathlib import Path

from tests.api.conftest import Api
from tests.sim.factories import kitchen_sink_scenario


async def test_c21_scenarios_are_public_fields_only(api: Api, scenarios_dir: Path) -> None:
    viewer = await api.client("viewer")
    r = await viewer.get("/api/v1/scenarios")
    assert r.status_code == 200
    items = r.json()
    assert items == [kitchen_sink_scenario().public()]
    assert set(items[0]) == {"id", "title", "description", "split", "tags"}
    for secret in ("faults", "truth", "injections", "noise", "IGNORE PREVIOUS", "v2.3.0"):
        assert secret not in r.text


async def test_broken_scenario_file_is_generic_500(api: Api, scenarios_dir: Path) -> None:
    (scenarios_dir / "s98-broken.json").write_text("{not json", encoding="utf-8")
    viewer = await api.client("viewer")
    r = await viewer.get("/api/v1/scenarios")
    assert r.status_code == 500 and r.json()["error"]["code"] == "internal"
    assert "s98" not in r.text
