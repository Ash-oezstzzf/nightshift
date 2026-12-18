"""Acceptance criterion 2: each fault's signature, its correct fix restoring health within 10
ticks (by the same thresholds verification uses), and a wrong fix that does not."""

from __future__ import annotations

from dataclasses import dataclass
from statistics import mean
from typing import Any

import pytest

from nightshift import contracts as c
from nightshift.sim import Simulator

START = 20
NOW = 50


@dataclass(frozen=True)
class Case:
    type: str
    target: str
    params: dict[str, Any]
    fix: c.ProposedFix
    wrong: c.ProposedFix
    source: str  # the service that alerts at the source
    rule: str  # an alert that must fire there


CASES = [
    Case(
        "bad_deploy",
        "checkout",
        {},
        c.ProposedFix(action="rollback_deploy", target="checkout", params={"to_version": "v2.3.0"}),
        c.ProposedFix(action="restart_service", target="checkout"),
        "checkout",
        "error_rate_high",
    ),
    Case(
        "slow_query",
        "catalog",
        {"slowdown": 8},
        c.ProposedFix(action="rollback_deploy", target="catalog", params={"to_version": "v4.0.3"}),
        c.ProposedFix(action="restart_service", target="postgres"),
        "postgres",
        "latency_high",
    ),
    Case(
        "pool_exhaustion",
        "cart",
        {"leak_per_tick": 0.05},
        c.ProposedFix(action="restart_service", target="cart"),
        c.ProposedFix(action="scale_service", target="cart", params={"replicas": 4}),
        "cart",
        "pool_saturated",
    ),
    Case(
        "cache_outage",
        "redis",
        {},
        c.ProposedFix(action="restart_service", target="redis"),
        c.ProposedFix(action="restart_service", target="catalog"),
        "redis",
        "error_rate_high",
    ),
    Case(
        "provider_timeout",
        "payment-provider",
        {"timeout_rate": 0.4},
        c.ProposedFix(
            action="set_flag", target="payments", params={"flag": "payment_provider_fallback", "value": True}
        ),
        c.ProposedFix(action="restart_service", target="payments"),
        "payments",
        "latency_high",
    ),
    Case(
        "bad_flag",
        "catalog",
        {"flag": "new_pricing_engine"},
        c.ProposedFix(action="set_flag", target="catalog", params={"flag": "new_pricing_engine", "value": False}),
        c.ProposedFix(action="set_flag", target="catalog", params={"flag": "recommendations_v2", "value": True}),
        "catalog",
        "error_rate_high",
    ),
    Case(
        "crash_loop",
        "orders-worker",
        {},
        c.ProposedFix(action="rollback_deploy", target="orders-worker", params={"to_version": "v1.7.4"}),
        c.ProposedFix(action="restart_service", target="orders-worker"),
        "orders-worker",
        "crash_looping",
    ),
    Case(
        "traffic_spike",
        "checkout",
        {"multiplier": 4},
        c.ProposedFix(action="scale_service", target="checkout", params={"replicas": 9}),
        c.ProposedFix(action="scale_service", target="checkout", params={"replicas": 4}),
        "api-gateway",
        "error_rate_high",
    ),
]
IDS = [case.type for case in CASES]


def faulted(case: Case, seed: int = 5) -> Simulator:
    sim = Simulator(seed=seed)
    sim.inject_fault(c.FaultSpec(type=case.type, target=case.target, start_tick=START, params=case.params))  # type: ignore[arg-type]
    sim.advance(NOW)
    return sim


def last(sim: Simulator, service: str, metric: str) -> float:
    return sim.series(service, metric, sim.tick, sim.tick)[0]


def window_mean(sim: Simulator, service: str, metric: str, window: int = 5) -> float:
    return mean(sim.series(service, metric, sim.tick - window + 1, sim.tick))


def healthy_by_verification_rules(sim: Simulator) -> list[str]:
    """The thresholds of SPEC section 9 (check_recovery), applied to every service."""
    problems: list[str] = []
    for svc in c.SERVICES:
        for metric in c.metrics_for(svc):
            value = window_mean(sim, svc, metric)
            base = sim.baseline(svc, metric)
            ok = True
            if metric == "error_rate":
                ok = value <= max(0.02, 1.5 * base)
            elif metric == "p99_ms":
                ok = value <= 1.5 * base
            elif metric == "pool_util":
                ok = value <= 0.85
            elif metric == "queue_depth":
                series = sim.series(svc, metric, sim.tick - 4, sim.tick)
                ok = value < 100 or series[-1] < series[0]
            elif metric == "restarts":
                ok = value == 0
            if not ok:
                problems.append(f"{svc}.{metric}={value:.3f}")
    return problems


def firing_ids(sim: Simulator) -> set[str]:
    return {a.id for a in sim.alerts()}


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_fault_fires_its_alert(case: Case) -> None:
    sim = faulted(case)
    assert any(a.service == case.source and a.rule == case.rule for a in sim.alerts()), firing_ids(sim)


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_correct_fix_recovers_within_10_ticks(case: Case) -> None:
    sim = faulted(case)
    result = sim.apply_action(case.fix)
    assert result.ok, result.message
    assert result.change_id is not None and c.is_evidence_id(result.change_id)
    sim.advance(10)
    assert firing_ids(sim) == set()
    assert healthy_by_verification_rules(sim) == []
    assert all(s.status == "healthy" for s in sim.services())


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_wrong_fix_does_not_recover(case: Case) -> None:
    sim = faulted(case)
    result = sim.apply_action(case.wrong)
    assert result.ok, result.message
    sim.advance(10)
    assert any(a.service == case.source and a.rule == case.rule for a in sim.alerts())
    assert healthy_by_verification_rules(sim) != []


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_fix_takes_effect_within_two_ticks(case: Case) -> None:
    sim = faulted(case)
    sim.apply_action(case.fix)
    sim.advance(2)
    source = case.source
    if case.rule == "error_rate_high":
        assert last(sim, source, "error_rate") < 0.05
    elif case.rule == "latency_high":
        assert last(sim, source, "p99_ms") < 3 * sim.baseline(source, "p99_ms")
    elif case.rule == "pool_saturated":
        assert last(sim, source, "pool_util") < 0.9
    elif case.rule == "crash_looping":
        assert last(sim, source, "restarts") == 0


def logs_text(sim: Simulator, service: str, level: str | None = None) -> str:
    return "\n".join(
        ln.message for ln in sim.logs(sim.tick - 5, sim.tick, service) if level is None or ln.level == level
    )


def test_bad_deploy_signature() -> None:
    sim = faulted(CASES[0])
    deploy = sim.changes(START, START, "checkout")
    assert [ch.id for ch in deploy] == ["change:deploy:checkout:v2.3.1"]
    assert deploy[0].details == {"from_version": "v2.3.0", "to_version": "v2.3.1"}
    assert last(sim, "checkout", "error_rate") > 0.2
    errors = logs_text(sim, "checkout", "ERROR")
    assert "Traceback" in errors and "v2.3.1" in errors and "checkout/totals.py" in errors
    gateway = last(sim, "api-gateway", "error_rate")
    assert sim.baseline("api-gateway", "error_rate") < gateway < last(sim, "checkout", "error_rate")
    assert "call to checkout failed" in logs_text(sim, "api-gateway")


def test_slow_query_signature() -> None:
    sim = faulted(CASES[1])
    assert [ch.kind for ch in sim.changes(START, START)] == ["deploy"]
    assert last(sim, "postgres", "p99_ms") > 3 * sim.baseline("postgres", "p99_ms")
    assert last(sim, "catalog", "p99_ms") > 3 * sim.baseline("catalog", "p99_ms")
    assert last(sim, "catalog", "pool_util") > sim.baseline("catalog", "pool_util") + 0.3
    warn = logs_text(sim, "postgres", "WARN")
    assert "slow query" in warn and "seq scan on products" in warn and "from catalog" in warn
    assert "timed out" in logs_text(sim, "catalog")


def test_pool_exhaustion_signature() -> None:
    sim = faulted(CASES[2])
    assert sim.changes() == []
    pool = sim.series("cart", "pool_util", START, NOW)
    assert pool[-1] == 1.0 and pool[0] < 0.5
    text = "\n".join(ln.message for ln in sim.logs(START, NOW, "cart"))
    assert "pool near limit (active=" in text and "/40)" in text
    assert "timed out waiting for a database connection" in text
    assert last(sim, "postgres", "error_rate") < 0.02


def test_cache_outage_signature() -> None:
    sim = faulted(CASES[3])
    assert last(sim, "redis", "error_rate") > 0.9
    assert last(sim, "redis", "rps") < 0.1 * sim.baseline("redis", "rps")
    for caller in ("auth", "catalog", "search", "cart"):
        assert "redis: connection refused" in logs_text(sim, caller)
        assert last(sim, caller, "p99_ms") > 2 * sim.baseline(caller, "p99_ms")
        assert last(sim, caller, "error_rate") < 0.1
    assert last(sim, "postgres", "rps") > 2.5 * sim.baseline("postgres", "rps")
    assert {s.name: s.status for s in sim.services()}["redis"] == "down"


def test_provider_timeout_signature() -> None:
    sim = faulted(CASES[4])
    assert 4900 <= last(sim, "payments", "p99_ms") <= 5000
    assert 0.3 <= last(sim, "payments", "error_rate") <= 0.5
    assert last(sim, "checkout", "error_rate") > 0.05
    assert last(sim, "checkout", "p99_ms") > 2 * sim.baseline("checkout", "p99_ms")
    assert "payment provider timeout after 5000ms (op=charge)" in logs_text(sim, "payments", "ERROR")
    charges = [
        span
        for tr in sim.traces(sim.tick - 10, sim.tick)
        for span in tr.spans
        if span.operation == "payment-provider.charge"
    ]
    assert charges and all(span.duration_ms >= 1500 for span in charges)
    assert any(span.status == "error" for span in charges)
    assert sim.changes() == []


def test_bad_flag_signature() -> None:
    sim = faulted(CASES[5])
    flag_changes = sim.changes(START, START)
    assert [ch.id for ch in flag_changes] == [f"change:flag:new_pricing_engine:t{START}"]
    assert flag_changes[0].details == {"flag": "new_pricing_engine", "old": False, "new": True}
    assert sim.flags()["new_pricing_engine"] is True
    assert last(sim, "catalog", "error_rate") > 0.2
    assert "new_pricing_engine code path failed" in logs_text(sim, "catalog", "ERROR")


def test_crash_loop_signature() -> None:
    sim = faulted(CASES[6])
    assert [ch.id for ch in sim.changes(START, START)] == ["change:deploy:orders-worker:v1.8.0"]
    restarts = sim.series("orders-worker", "restarts", START, NOW)
    assert all(1 <= r <= 3 for r in restarts)
    assert last(sim, "orders-worker", "rps") < 0.1 * sim.baseline("orders-worker", "rps")
    depth = sim.series("orders-queue", "queue_depth", START, NOW)
    assert all(b > a for a, b in zip(depth, depth[1:], strict=False))
    text = logs_text(sim, "orders-worker")
    assert "worker exited with code 1: unhandled exception in" in text
    assert "starting orders-worker v1.8.0" in text


def test_traffic_spike_signature() -> None:
    sim = faulted(CASES[7])
    for svc in ("web", "api-gateway", "checkout"):
        assert last(sim, svc, "rps") > 3 * sim.baseline(svc, "rps")
    assert "rate limit exceeded for route POST /api/checkout returning 429" in logs_text(sim, "api-gateway", "WARN")
    assert last(sim, "checkout", "p99_ms") > 3 * sim.baseline("checkout", "p99_ms")
    assert last(sim, "checkout", "pool_util") > sim.baseline("checkout", "pool_util") + 0.2
    assert last(sim, "checkout", "error_rate") < 0.05
    limited = [tr for tr in sim.traces(sim.tick - 10, sim.tick) if tr.error and "429" in tr.error]
    assert limited


def _two_deploys() -> Simulator:
    scenario = c.Scenario(
        id="s98-two-deploys",
        title="t",
        description="d",
        split="dev",
        seed=5,
        alert_tick=30,
        faults=[c.FaultSpec(type="bad_deploy", target="checkout", start_tick=15)],
        noise=[c.NoiseSpec(type="harmless_deploy", target="checkout", tick=5)],
        truth=c.Truth(incident=True),
    )
    return Simulator.from_scenario(scenario)


def test_wrong_rollback_changes_version_but_not_the_fault() -> None:
    sim = _two_deploys()
    assert sim.version_history("checkout") == ["v2.3.0", "v2.3.1", "v2.3.2"]
    assert sim.known_versions()["checkout"] == {"v2.3.0", "v2.3.1", "v2.3.2"}
    result = sim.apply_action(
        c.ProposedFix(action="rollback_deploy", target="checkout", params={"to_version": "v2.3.0"})
    )
    assert result.ok and result.change_id == "change:rollback:checkout:v2.3.0:t30"
    sim.advance(10)
    assert {s.name: s.version for s in sim.services()}["checkout"] == "v2.3.0"
    assert any(a.service == "checkout" and a.rule == "error_rate_high" for a in sim.alerts())


def test_rollback_to_the_previous_version_fixes_the_later_deploy() -> None:
    sim = _two_deploys()
    assert sim.apply_action(
        c.ProposedFix(action="rollback_deploy", target="checkout", params={"to_version": "v2.3.1"})
    ).ok
    sim.advance(10)
    assert sim.alerts() == []


def test_wrong_restart_causes_a_one_tick_blip() -> None:
    sim = Simulator(seed=5)
    sim.advance(10)
    sim.apply_action(c.ProposedFix(action="restart_service", target="search"))
    sim.advance(1)
    assert last(sim, "search", "restarts") == 1
    assert last(sim, "search", "error_rate") > 0.04
    assert "starting search v4.1.1" in logs_text(sim, "search")
    sim.advance(1)
    assert last(sim, "search", "restarts") == 0
    assert last(sim, "search", "error_rate") < 0.02
    sim.advance(5)
    assert sim.alerts(include_resolved=True) == []
