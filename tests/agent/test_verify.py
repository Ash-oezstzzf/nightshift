"""Recovery check (SPEC section 9, acceptance criterion 7): recovered after the right fix, not after a
wrong one, and never by default."""

from __future__ import annotations

from typing import Any

import pytest

from nightshift.agent.verify import CHECKED_METRICS, alerting_services, check_recovery
from nightshift.contracts import FaultSpec, ProposedFix, is_evidence_id, metrics_for
from nightshift.sim import Simulator

FAULTS: list[tuple[str, str, dict[str, Any], ProposedFix]] = [
    (
        "bad_deploy",
        "checkout",
        {},
        ProposedFix(action="rollback_deploy", target="checkout", params={"to_version": "v2.3.0"}),
    ),
    (
        "slow_query",
        "catalog",
        {},
        ProposedFix(action="rollback_deploy", target="catalog", params={"to_version": "v4.0.3"}),
    ),
    ("pool_exhaustion", "cart", {"leak_per_tick": 0.1}, ProposedFix(action="restart_service", target="cart")),
    ("cache_outage", "redis", {}, ProposedFix(action="restart_service", target="redis")),
    (
        "provider_timeout",
        "payment-provider",
        {},
        ProposedFix(action="set_flag", target="payments", params={"flag": "payment_provider_fallback", "value": True}),
    ),
    (
        "bad_flag",
        "catalog",
        {"flag": "new_pricing_engine"},
        ProposedFix(action="set_flag", target="catalog", params={"flag": "new_pricing_engine", "value": False}),
    ),
    (
        "crash_loop",
        "orders-worker",
        {},
        ProposedFix(action="rollback_deploy", target="orders-worker", params={"to_version": "v1.7.4"}),
    ),
    (
        "traffic_spike",
        "search",
        {"multiplier": 4},
        ProposedFix(action="scale_service", target="search", params={"replicas": 6}),
    ),
]


def broken(fault: str, target: str, params: dict[str, Any]) -> Simulator:
    sim = Simulator(seed=7)
    sim.advance(60)
    sim.inject_fault(FaultSpec(type=fault, target=target, start_tick=61, params=params))  # type: ignore[arg-type]
    sim.advance(15)
    assert sim.alerts()
    return sim


@pytest.mark.parametrize(("fault", "target", "params", "fix"), FAULTS, ids=[f[0] for f in FAULTS])
def test_right_fix_recovers_and_wrong_fix_does_not(
    fault: str, target: str, params: dict[str, Any], fix: ProposedFix
) -> None:
    sim = broken(fault, target, params)
    before = sim.tick
    wrong = sim.clone()
    assert sim.apply_action(fix).ok
    sim.advance(10)
    good = check_recovery(sim, [target, fix.target], before_tick=before)
    assert good.recovered, [c for c in good.checks if not c.ok]
    assert good.still_firing == [] and good.checked_at_tick == before + 10
    assert wrong.apply_action(ProposedFix(action="restart_service", target="auth")).ok
    wrong.advance(10)
    bad = check_recovery(wrong, [target, "auth"], before_tick=before)
    assert not bad.recovered
    assert bad.still_firing or any(not c.ok for c in bad.checks)


def test_checks_cover_the_alerting_services_with_evidence() -> None:
    sim = broken("bad_deploy", "checkout", {})
    result = check_recovery(sim, ["checkout"], before_tick=sim.tick)
    services = {c.service for c in result.checks}
    assert services == {"checkout", *alerting_services(sim, sim.tick)}
    for check in result.checks:
        assert check.metric in CHECKED_METRICS and check.metric in metrics_for(check.service)
        assert is_evidence_id(check.evidence_id)
        assert check.evidence_id.endswith(f":t{sim.tick - 4}-{sim.tick}")


def test_nothing_to_check_is_not_recovered() -> None:
    sim = Simulator(seed=7)
    sim.advance(20)
    result = check_recovery(sim, ["payment-provider", "none"], before_tick=20)
    assert not result.recovered and result.checks == []
    assert check_recovery(sim, ["checkout"], before_tick=20).recovered


def test_queue_counts_as_recovering_while_it_falls(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = Simulator(seed=7)
    sim.advance(20)
    values = {"queue": [900.0, 700.0, 500.0, 400.0, 300.0]}
    monkeypatch.setattr(sim, "series", lambda service, metric, start, end: list(values["queue"]))
    assert check_recovery(sim, ["orders-queue"], before_tick=20).recovered
    values["queue"].reverse()
    assert not check_recovery(sim, ["orders-queue"], before_tick=20).recovered


@pytest.mark.parametrize(("before", "window"), [(-1, 5), (21, 5), (True, 5), (20, 0), (20, 61), (20, True)])
def test_bad_arguments_are_refused(before: int, window: int) -> None:
    sim = Simulator(seed=7)
    sim.advance(20)
    with pytest.raises(ValueError, match="must be"):
        check_recovery(sim, ["checkout"], before_tick=before, window=window)
