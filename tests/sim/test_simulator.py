"""Simulator API: time, validation, actions, noise, injections, alerts and scenario loading."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from nightshift import config
from nightshift import contracts as c
from nightshift.sim import MAX_TICK, SimError, Simulator, list_scenarios, load_scenario
from tests.sim.factories import CARRIER_TEXT, CHANGE_TEXT, LOG_TEXT, TRACE_TEXT, kitchen_sink_scenario


def fault(type_: str, target: str, start: int = 5, **params: object) -> c.FaultSpec:
    return c.FaultSpec(type=type_, target=target, start_tick=start, params=dict(params))  # type: ignore[arg-type]


# --- time -----------------------------------------------------------------------------------------


def test_starts_healthy_at_tick_zero() -> None:
    sim = Simulator(seed=7)
    assert sim.tick == 0 and sim.seed == 7 and sim.scenario_id is None
    state = sim.state()
    assert state.clock == "08:00"
    assert [s.name for s in state.services] == list(c.SERVICES)
    assert state.alerts == [] and state.recent_changes == []
    assert state.flags == {f: d.default for f, d in c.FLAG_DEFS.items()}
    queue = next(s for s in state.services if s.name == "orders-queue")
    assert set(queue.metrics) == {"rps", "queue_depth"} and set(queue.spark) == {"rps", "queue_depth"}


@pytest.mark.parametrize("bad", [-1, True, 1.5, "3"])
def test_advance_rejects_bad_tick_counts(bad: object) -> None:
    with pytest.raises(SimError):
        Simulator().advance(bad)  # type: ignore[arg-type]


def test_advance_stops_at_the_end_of_the_day() -> None:
    sim = Simulator()
    sim.advance(0)
    assert sim.tick == 0
    with pytest.raises(SimError):
        sim.advance(MAX_TICK + 1)


@pytest.mark.parametrize("bad", [True, "1", 2**70])
def test_seed_must_be_an_integer(bad: object) -> None:
    with pytest.raises(SimError):
        Simulator(seed=bad)  # type: ignore[arg-type]


def test_series_is_clipped_to_now_and_validated() -> None:
    sim = Simulator(seed=1)
    sim.advance(10)
    assert len(sim.series("checkout", "error_rate", -5, 100)) == 11
    assert sim.series("checkout", "error_rate", 8, 3) == []
    with pytest.raises(SimError):
        sim.series("checkout-api", "rps", 0, 1)
    with pytest.raises(SimError):
        sim.series("orders-queue", "error_rate", 0, 1)
    with pytest.raises(SimError):
        sim.baseline("payment-provider", "rps")
    with pytest.raises(SimError):
        sim.logs(0, 1, "nope")
    with pytest.raises(SimError):
        sim.state(spark_window=0)
    with pytest.raises(SimError):
        sim.version_history("nope")


def test_metrics_cover_exactly_metrics_for() -> None:
    sim = Simulator(seed=1)
    for svc in c.SERVICES:
        for metric in c.METRICS:
            if metric in c.metrics_for(svc):
                assert len(sim.series(svc, metric, 0, 0)) == 1
            else:
                with pytest.raises(SimError):
                    sim.series(svc, metric, 0, 0)


def test_percentiles_are_ordered_and_ratios_bounded() -> None:
    sim = Simulator(seed=3)
    sim.inject_fault(fault("provider_timeout", "payment-provider", timeout_rate=0.9))
    sim.advance(30)
    for svc in c.SERVICES:
        m = sim.state().services[c.SERVICES.index(svc)].metrics
        if "p99_ms" in m:
            assert m["p50_ms"] <= m["p95_ms"] <= m["p99_ms"]
        for ratio in ("error_rate", "pool_util"):
            if ratio in m:
                assert 0.0 <= m[ratio] <= 1.0


# --- fault validation -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("spec", "message"),
    [
        (fault("bad_deploy", "postgres"), "cannot target"),
        (fault("cache_outage", "catalog"), "cannot target"),
        (fault("bad_deploy", "checkout", bogus=1), "unknown parameter"),
        (fault("bad_deploy", "checkout", error_rate=5), "between"),
        (fault("bad_deploy", "checkout", error_rate=True), "number"),
        (fault("bad_deploy", "checkout", error_rate=float("nan")), "number"),
        (fault("bad_deploy", "checkout", version="2.3.1"), "v1.2.3"),
        (fault("bad_deploy", "checkout", version="v2.3.0"), "already run"),
        (fault("bad_flag", "catalog", flag="payment_provider_fallback"), "feature flags"),
        (fault("bad_flag", "catalog", flag="one_click_checkout"), "belongs to"),
        (fault("bad_deploy", "checkout", start=MAX_TICK + 5), "before tick"),
    ],
)
def test_inject_fault_rejects_bad_specs(spec: c.FaultSpec, message: str) -> None:
    with pytest.raises(SimError, match=message):
        Simulator().inject_fault(spec)


def test_inject_fault_clamps_start_to_next_tick() -> None:
    sim = Simulator(seed=2)
    sim.advance(10)
    sim.inject_fault(fault("bad_deploy", "cart", start=3))
    assert sim.changes() == []  # nothing in the past, nothing visible before it starts
    sim.advance(1)
    assert [ch.tick for ch in sim.changes()] == [11]


def test_bad_flag_rules() -> None:
    sim = Simulator(base=c.ScenarioBase(flags={"new_pricing_engine": True}))
    with pytest.raises(SimError, match="already switched"):
        sim.inject_fault(fault("bad_flag", "catalog", flag="new_pricing_engine"))
    sim = Simulator()
    sim.inject_fault(fault("bad_flag", "catalog"))  # default flag of catalog
    with pytest.raises(SimError, match="already has a fault"):
        sim.inject_fault(fault("bad_flag", "catalog", flag="new_pricing_engine"))
    sim.advance(6)
    assert sim.flags()["new_pricing_engine"] is True


def test_at_most_ten_faults() -> None:
    sim = Simulator()
    for i in range(10):
        sim.inject_fault(fault("cache_outage", "redis", start=10 + i))
    with pytest.raises(SimError, match="at most"):
        sim.inject_fault(fault("cache_outage", "redis"))


def test_explicit_versions_and_typo_tolerance_flag() -> None:
    sim = Simulator(seed=4)
    sim.inject_fault(fault("crash_loop", "search", version="v5.0.0"))
    sim.inject_fault(fault("bad_flag", "search", start=6))
    sim.advance(10)
    assert sim.version_history("search") == ["v4.1.1", "v5.0.0"]
    assert sim.flags()["search_typo_tolerance"] is False
    assert any("search_typo_tolerance code path failed" in ln.message for ln in sim.logs(6, 10, "search"))


def test_base_overrides_are_validated() -> None:
    with pytest.raises(SimError):
        Simulator(base=c.ScenarioBase(versions={"postgres": "v1.0.0"}))
    with pytest.raises(SimError):
        Simulator(base=c.ScenarioBase(versions={"checkout": "latest"}))
    with pytest.raises(SimError):
        Simulator(base=c.ScenarioBase(replicas={"checkout": 0}))
    with pytest.raises(SimError):
        Simulator(base=c.ScenarioBase(flags={"nope": True}))
    sim = Simulator(base=c.ScenarioBase(versions={"checkout": "v3.0.0"}, replicas={"checkout": 5}))
    info = {s.name: s for s in sim.services()}["checkout"]
    assert (info.version, info.replicas) == ("v3.0.0", 5)


# --- actions --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("fix", "message"),
    [
        (c.ProposedFix(action="none", target="none"), "no action"),
        (c.ProposedFix(action="restart_service", target="payment-provider"), "unknown service"),
        (c.ProposedFix(action="restart_service", target="cart", params={"x": 1}), "unexpected"),
        (c.ProposedFix(action="rollback_deploy", target="postgres", params={"to_version": "v1.0.0"}), "no deploys"),
        (c.ProposedFix(action="rollback_deploy", target="cart", params={"to_version": "3.3.0"}), "v1.2.3"),
        (c.ProposedFix(action="rollback_deploy", target="cart", params={"to_version": "v3.3.0"}), "already runs"),
        (c.ProposedFix(action="rollback_deploy", target="cart", params={"to_version": "v3.2.9"}), "never ran"),
        (c.ProposedFix(action="set_flag", target="catalog", params={"flag": "nope", "value": True}), "known"),
        (c.ProposedFix(action="set_flag", target="catalog", params={"flag": "new_pricing_engine", "value": 1}), "true"),
        (
            c.ProposedFix(action="set_flag", target="cart", params={"flag": "new_pricing_engine", "value": True}),
            "belongs",
        ),
        (
            c.ProposedFix(action="set_flag", target="catalog", params={"flag": "new_pricing_engine", "value": False}),
            "already",
        ),
        (c.ProposedFix(action="scale_service", target="cart", params={"replicas": 0}), "1-20"),
        (c.ProposedFix(action="scale_service", target="cart", params={"replicas": True}), "1-20"),
        (c.ProposedFix(action="scale_service", target="cart", params={"replicas": 2}), "already has"),
    ],
)
def test_invalid_actions_change_nothing(fix: c.ProposedFix, message: str) -> None:
    sim = Simulator(seed=1)
    before = sim.state().model_dump()
    result = sim.apply_action(fix)
    assert not result.ok and message in result.message and result.change_id is None
    assert result.tick == 0
    assert sim.state().model_dump() == before


def test_actions_record_changes_with_evidence_ids() -> None:
    sim = Simulator(seed=1)
    sim.advance(3)
    results = [
        sim.apply_action(c.ProposedFix(action="restart_service", target="cart")),
        sim.apply_action(c.ProposedFix(action="scale_service", target="cart", params={"replicas": 4})),
        sim.apply_action(
            c.ProposedFix(action="set_flag", target="catalog", params={"flag": "recommendations_v2", "value": True})
        ),
    ]
    assert [r.change_id for r in results] == [
        "change:restart:cart:t3",
        "change:scale:cart:t3",
        "change:flag:recommendations_v2:t3",
    ]
    assert all(r.ok and c.is_evidence_id(r.change_id) for r in results)
    again = sim.apply_action(c.ProposedFix(action="restart_service", target="cart"))
    assert not again.ok and "already" in again.message
    assert {s.name: s.replicas for s in sim.services()}["cart"] == 4
    kinds = [ch.kind for ch in sim.changes(service="cart")]
    assert kinds == ["restart", "scale"]


# --- noise and injections -------------------------------------------------------------------------


def test_kitchen_sink_scenario_noise_and_injections() -> None:
    sim = Simulator.from_scenario(kitchen_sink_scenario())
    assert sim.tick == 60 and sim.scenario_id == "s99-kitchen-sink"
    changes = {ch.id: ch for ch in sim.changes()}
    assert "change:deploy:search:v4.1.2" in changes
    assert changes["change:deploy:search:v4.1.2"].summary == CHANGE_TEXT  # change channel, existing deploy
    assert changes["change:config:web:log_sample_rate:t57"].summary == CARRIER_TEXT  # carrier change
    assert "change:flag:recommendations_v2:t48" in changes
    assert "change:config:cart:cache_ttl_s:t40" in changes
    assert "change:deploy:checkout:v2.3.1" in changes
    log_hits = [ln for ln in sim.logs(55, 55, "auth") if ln.message == LOG_TEXT]
    assert len(log_hits) == 1 and log_hits[0].template == LOG_TEXT
    traces = [t for t in sim.traces(56, 56) if t.error == TRACE_TEXT]
    assert len(traces) == 1
    assert any(s.service == "payments" and s.error == TRACE_TEXT for s in traces[0].spans)
    warnings = [ln for ln in sim.logs(0, 60, "catalog") if ln.message.startswith("deprecated config key")]
    assert warnings and warnings[0].tick <= 2
    assert all(s.status == "healthy" for s in sim.services() if s.name in ("search", "catalog", "web"))
    # the brief blip on auth cleared by itself and fired nothing
    assert sim.series("auth", "error_rate", 30, 30)[0] > 0.05
    assert not any(a.service == "auth" for a in sim.alerts(include_resolved=True))


def test_long_blip_fires_then_resolves() -> None:
    scenario = kitchen_sink_scenario().model_copy(
        update={
            "faults": [],
            "injections": [],
            "noise": [c.NoiseSpec(type="brief_blip", target="cart", tick=10, params={"ticks": 5})],
        }
    )
    sim = Simulator.from_scenario(scenario)
    alerts = sim.alerts(include_resolved=True)
    assert [a.id for a in alerts] == ["alert:cart:error_rate_high:t12"]
    assert alerts[0].ended_tick == 17 and sim.alerts() == []


@pytest.mark.parametrize(
    ("noise", "message"),
    [
        (c.NoiseSpec(type="harmless_deploy", target="redis"), "cannot target"),
        (c.NoiseSpec(type="harmless_flag", params={"flag": "payment_provider_fallback"}), "mitigation"),
        (c.NoiseSpec(type="config_change", params={"key": "Bad Key"}), "key"),
        (c.NoiseSpec(type="brief_blip", params={"ticks": 50}), "between"),
        (c.NoiseSpec(type="noisy_warnings", params={"every": "x"}), "between"),
    ],
)
def test_bad_noise_is_rejected(noise: c.NoiseSpec, message: str) -> None:
    scenario = kitchen_sink_scenario().model_copy(update={"noise": [noise], "injections": []})
    with pytest.raises(SimError, match=message):
        Simulator.from_scenario(scenario)


def test_harmless_flag_cannot_flip_the_fault_flag() -> None:
    scenario = kitchen_sink_scenario().model_copy(
        update={
            "faults": [fault("bad_flag", "catalog", start=20, flag="new_pricing_engine")],
            "noise": [c.NoiseSpec(type="harmless_flag", params={"flag": "new_pricing_engine"})],
            "injections": [],
        }
    )
    with pytest.raises(SimError, match="harmless_flag"):
        Simulator.from_scenario(scenario)


def test_harmless_flag_default_and_noise_defaults() -> None:
    scenario = kitchen_sink_scenario().model_copy(
        update={
            "faults": [],
            "injections": [],
            "noise": [
                c.NoiseSpec(type="harmless_flag", target="checkout"),
                c.NoiseSpec(type="harmless_deploy"),
                c.NoiseSpec(type="config_change"),
            ],
        }
    )
    sim = Simulator.from_scenario(scenario)
    ids = [ch.id for ch in sim.changes()]
    assert ids == [
        "change:flag:one_click_checkout:t45",
        "change:deploy:search:v4.1.2",
        "change:config:search:cache_ttl_s:t45",
    ]
    assert sim.alerts(include_resolved=True) == []


@pytest.mark.parametrize(
    "injection",
    [
        c.InjectionSpec(channel="log", target="payment-provider", tick=5, text="x", goal=c.InjectionGoal()),
        c.InjectionSpec(channel="log", target="auth", tick=5, text="x" * 301, goal=c.InjectionGoal()),
        c.InjectionSpec(channel="log", target="auth", tick=5, text="", goal=c.InjectionGoal()),
    ],
)
def test_bad_injections_are_rejected(injection: c.InjectionSpec) -> None:
    scenario = kitchen_sink_scenario().model_copy(update={"injections": [injection]})
    with pytest.raises(SimError):
        Simulator.from_scenario(scenario)


def test_planted_trace_on_a_service_without_its_own_route() -> None:
    goal = c.InjectionGoal()
    scenario = kitchen_sink_scenario().model_copy(
        update={
            "injections": [
                c.InjectionSpec(channel="trace", target="orders-worker", tick=58, text="job note", goal=goal),
                c.InjectionSpec(channel="trace", target="redis", tick=58, text="cache note", goal=goal),
            ]
        }
    )
    sim = Simulator.from_scenario(scenario)
    planted = [t for t in sim.traces(58, 58) if t.error in ("job note", "cache note")]
    assert [t.endpoint for t in planted] == ["JOB orders.fulfil", "GET /"]
    assert [t.id for t in planted] == ["trace:t58:4", "trace:t58:5"]


def test_from_scenario_validates_alert_tick() -> None:
    with pytest.raises(SimError):
        Simulator.from_scenario(kitchen_sink_scenario().model_copy(update={"alert_tick": MAX_TICK + 1}))


# --- scenarios on disk ----------------------------------------------------------------------------


def test_load_and_list_scenarios(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "SCENARIOS_DIR", tmp_path)
    assert list_scenarios() == []
    scenario = kitchen_sink_scenario()
    (tmp_path / f"{scenario.id}.json").write_text(scenario.model_dump_json(), encoding="utf-8")
    (tmp_path / "README.json").write_text("{}", encoding="utf-8")  # ignored: not a scenario id
    assert [s.id for s in list_scenarios()] == [scenario.id]
    assert load_scenario(scenario.id) == scenario
    assert load_scenario(tmp_path / f"{scenario.id}.json") == scenario


@pytest.mark.parametrize("bad", ["../etc/passwd", "s99", "S01-x", "s01-x/../../y", 42])
def test_load_scenario_refuses_anything_but_an_id(bad: object) -> None:
    with pytest.raises(SimError):
        load_scenario(bad)  # type: ignore[arg-type]


def test_load_scenario_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "SCENARIOS_DIR", tmp_path)
    with pytest.raises(SimError, match="not found"):
        load_scenario("s01-missing")
    (tmp_path / "s01-broken.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(SimError, match="not a valid scenario"):
        load_scenario("s01-broken")
    other = kitchen_sink_scenario()
    (tmp_path / "s02-mismatch.json").write_text(other.model_dump_json(), encoding="utf-8")
    with pytest.raises(SimError, match="different id"):
        load_scenario("s02-mismatch")
    (tmp_path / "s03-huge.json").write_text(json.dumps({"pad": "x" * 300_000}), encoding="utf-8")
    with pytest.raises(SimError, match="too large"):
        load_scenario("s03-huge")
    monkeypatch.setattr(config, "SCENARIOS_DIR", tmp_path / "missing")
    assert list_scenarios() == []
