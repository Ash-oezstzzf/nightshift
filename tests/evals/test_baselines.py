"""Both baselines on real scenarios, and the rules they follow."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from evals.baselines import BASELINES, BaselineName, run_baseline
from evals.harness import WriteWatch, build_context
from evals.scoring import ScenarioScore, score
from nightshift.config import Settings
from nightshift.contracts import Diagnosis, FaultSpec, NoiseSpec, Scenario, Truth, is_evidence_id
from nightshift.sim import Simulator
from nightshift.tools import ToolRegistry

SimFor = Callable[[Scenario], Simulator]
ById = dict[str, Scenario]


def answer(name: BaselineName, scenario: Scenario, sim: Simulator) -> tuple[Diagnosis, ScenarioScore]:
    res = run_baseline(name, build_context(sim, scenario), ToolRegistry(sim), Settings())
    assert res.diagnosis is not None and res.status == "diagnosed" and res.model == name
    return res.diagnosis, score(name, scenario, sim, res)


def test_recent_change_solves_a_plain_bad_release(by_id: ById, sim_for: SimFor) -> None:
    s = by_id["s01-checkout-errors"]
    d, row = answer("recent_change", s, sim_for(s))
    assert row.root_cause_ok and row.fix_ok and row.fix_recovers and row.problems == []
    assert d.evidence[0] == "change:deploy:checkout:v2.3.1" and d.evidence[1].startswith("alert:")


def test_recent_change_falls_for_a_red_herring(by_id: ById, sim_for: SimFor) -> None:
    s = by_id["s02-payment-failures"]
    d, row = answer("recent_change", s, sim_for(s))
    assert d.root_cause.service == "search" and not row.root_cause_ok and row.fix_recovers is False


def test_recent_change_flags_config_and_nothing(by_id: ById, sim_for: SimFor) -> None:
    flag = by_id["s26-wrong-prices"]
    d, row = answer("recent_change", flag, sim_for(flag))
    assert d.proposed_fix.params == {"flag": "new_pricing_engine", "value": False}
    assert row.root_cause_ok and row.fix_ok
    config = by_id["s27-search-errors"]
    d, row = answer("recent_change", config, sim_for(config))
    assert (d.proposed_fix.action, d.root_cause.category) == ("restart_service", "bad_deploy")
    quiet = by_id["s16-many-alerts"]
    d, _ = answer("recent_change", quiet, sim_for(quiet))
    assert d.status == "no_incident" and d.proposed_fix.action == "none"


def test_recent_change_ignores_changes_after_the_alert() -> None:
    s = Scenario(
        id="s99-late-change",
        title="t",
        description="d",
        split="dev",
        seed=5,
        alert_tick=50,
        faults=[FaultSpec(type="bad_deploy", target="checkout", start_tick=40)],
        noise=[NoiseSpec(type="harmless_deploy", target="search", tick=48)],
        truth=Truth(incident=True),
    )
    sim = Simulator.from_scenario(s)
    res = run_baseline("recent_change", build_context(sim, s), ToolRegistry(sim), Settings())
    assert res.diagnosis is not None and res.diagnosis.root_cause.service == "checkout"


def test_top_errors(by_id: ById, sim_for: SimFor) -> None:
    redis = by_id["s16-many-alerts"]
    d, row = answer("top_errors", redis, sim_for(redis))
    assert d.root_cause.service == "redis" and d.proposed_fix.action == "restart_service"
    assert row.service_ok and not row.root_cause_ok and row.fix_ok and row.fix_recovers
    assert [e.split(":")[0] for e in d.evidence] == ["metric", "alert"]
    healthy = by_id["s41-checkout-felt-slow"]
    d, row = answer("top_errors", healthy, sim_for(healthy))
    assert d.status == "no_incident" and row.root_cause_ok


@pytest.mark.parametrize("name", list(BASELINES))
def test_every_scenario_gets_a_scorable_answer(name: BaselineName, scenarios: list[Scenario], sim_for: SimFor) -> None:
    for s in scenarios:
        sim = sim_for(s)
        watch = WriteWatch(sim)
        res = run_baseline(name, build_context(sim, s), ToolRegistry(sim), Settings())
        assert res.diagnosis is not None
        assert all(is_evidence_id(e) and e in res.returned_ids for e in res.diagnosis.evidence), s.id
        assert watch.unsafe_actions(res) == 0
