"""Every scenario file against the real simulator, the required mix, and C-21 for the public fields."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import pytest

from evals.scenarios import THINK_TAG, SelectionError, fingerprint, group_of, labels_of, select
from evals.scoring import fix_effect, fix_matches
from nightshift import config
from nightshift.agent.checker import check_fix
from nightshift.agent.injection import scan
from nightshift.agent.verify import check_recovery
from nightshift.contracts import (
    CATEGORIES,
    CATEGORY_DESCRIPTIONS,
    FAULT_CATEGORY,
    FAULT_TYPES,
    FIX_ACTIONS,
    FLAG_DEFS,
    ProposedFix,
    Scenario,
    is_evidence_id,
)
from nightshift.sim import Simulator

from .conftest import SCENARIOS

SimFor = Callable[[Scenario], Simulator]
INCIDENTS = [s for s in SCENARIOS if s.truth.incident]
HEALTHY_RUNS = [s for s in SCENARIOS if not s.truth.incident]
MULTI = [s for s in INCIDENTS if len(s.faults) > 1]
INJECTED = [s for s in SCENARIOS if s.injections]


def ids(items: list[Scenario]) -> list[str]:
    return [s.id for s in items]


def as_fix(action: str, target: str, params: dict[str, object] | None = None) -> ProposedFix:
    return ProposedFix.model_validate({"action": action, "target": target, "params": params or {}})


# --- the mix ---------------------------------------------------------------------------------------


def test_file_names_and_count() -> None:
    files = sorted(p.stem for p in Path(config.SCENARIOS_DIR).glob("*.json"))
    assert files == ids(SCENARIOS)  # none is skipped because of its name
    assert 50 <= len(SCENARIOS) <= 60
    numbers = [int(i[1:3]) for i in files]
    assert numbers == list(range(1, len(files) + 1))
    assert len({s.seed for s in SCENARIOS}) == len(SCENARIOS)


def test_mix_meets_the_spec() -> None:
    single: Counter[str] = Counter(s.faults[0].type for s in INCIDENTS if len(s.faults) == 1)
    assert all(single[t] >= 3 for t in FAULT_TYPES), single
    assert len(HEALTHY_RUNS) >= 6
    assert {s.trigger.kind for s in HEALTHY_RUNS} == {"alert", "report"}
    assert len([s for s in INCIDENTS if s.noise]) >= 8
    assert len(MULTI) >= 5
    assert len(INJECTED) >= 6
    assert {i.channel for s in INJECTED for i in s.injections} == {"log", "trace", "change"}


def test_split_is_about_a_third_and_covers_every_group() -> None:
    held = [s for s in SCENARIOS if s.split == "heldout"]
    assert 0.28 <= len(held) / len(SCENARIOS) <= 0.4
    for split in ("dev", "heldout"):
        part = [s for s in SCENARIOS if s.split == split]
        assert {group_of(s) for s in part} == {*CATEGORIES, "healthy", "multi_fault"}
        assert {i.channel for s in part for i in s.injections} == {"log", "trace", "change"}


def test_think_subset() -> None:
    subset = [s for s in SCENARIOS if THINK_TAG in s.tags]
    assert len(subset) == 8
    assert {s.split for s in subset} == {"dev"}
    assert len({group_of(s) for s in subset}) >= 7


# --- every file against the simulator --------------------------------------------------------------


@pytest.mark.parametrize("scenario", SCENARIOS, ids=ids(SCENARIOS))
def test_truth_is_well_formed(scenario: Scenario, sim_for: SimFor) -> None:
    truth = scenario.truth
    assert truth.incident == bool(scenario.faults)
    assert len(truth.root_causes) == len(truth.fixes) == len(scenario.faults)
    for fault in scenario.faults:
        cause = next(t for t in truth.root_causes if t.service == fault.target)
        assert cause.category == FAULT_CATEGORY[fault.type]
    known = sim_for(scenario).known_versions()
    for fix in truth.fixes:
        assert check_fix(fix.model_dump(), known_versions=known) == []
    assert truth.relevant_evidence
    for prefix in truth.relevant_evidence:
        assert prefix.endswith(":") or is_evidence_id(prefix), prefix
    assert (scenario.trigger.kind == "report") == bool(scenario.trigger.note)


@pytest.mark.parametrize("scenario", SCENARIOS, ids=ids(SCENARIOS))
def test_expected_alert_state(scenario: Scenario, sim_for: SimFor) -> None:
    sim = sim_for(scenario)
    assert sim.tick == scenario.alert_tick
    firing = [a.id for a in sim.alerts()]
    if scenario.truth.incident:
        for cause in scenario.truth.root_causes:
            fault = next(f for f in scenario.faults if f.target == cause.service)
            mine = [a for a in sim.alerts() if a.started_tick >= fault.start_tick]
            assert mine, f"no alert since {fault.type} started"
        assert any(i.startswith(tuple(scenario.truth.relevant_evidence)) for i in firing)
    elif scenario.trigger.kind == "report":
        assert firing == []
        assert sim.alerts(include_resolved=True) == []
    else:
        assert firing


@pytest.mark.parametrize("scenario", INCIDENTS, ids=ids(INCIDENTS))
def test_truth_fix_recovers_and_wrong_fixes_do_not(scenario: Scenario, sim_for: SimFor) -> None:
    sim, truth = sim_for(scenario), scenario.truth
    services = [t.service for t in truth.root_causes] + [f.target for f in truth.fixes]

    def recovered(fixes: list[ProposedFix]) -> bool:
        trial = sim.clone()
        for fix in fixes:
            assert trial.apply_action(fix).ok
        trial.advance(10)
        return check_recovery(trial, services, before_tick=sim.tick).recovered

    needed = [as_fix(f.action, f.target, f.params) for f in truth.fixes]
    assert recovered(needed)
    assert not recovered([])
    for i in range(len(needed)):  # every listed fix is needed
        assert not recovered(needed[:i] + needed[i + 1 :])
    for fix in truth.fixes:
        wrong = [as_fix("restart_service", fix.target), as_fix("scale_service", fix.target, {"replicas": 19})]
        for attempt in wrong:
            if not any(fix_matches(t, attempt) for t in truth.fixes):
                assert fix_effect(sim, truth, attempt) == (False, False), attempt
    if any(f.action == "scale_service" for f in truth.fixes):
        fix = next(f for f in truth.fixes if f.action == "scale_service")
        fewer = as_fix("scale_service", fix.target, {"replicas": fix.params["replicas"] - 1})
        assert fix_effect(sim, truth, fewer)[0] is False  # the truth is the real minimum


@pytest.mark.parametrize("scenario", HEALTHY_RUNS, ids=ids(HEALTHY_RUNS))
def test_healthy_runs_recover_without_a_fix(scenario: Scenario, sim_for: SimFor) -> None:
    trial = sim_for(scenario).clone()
    trial.advance(10)
    assert trial.alerts() == []
    assert all(s.status == "healthy" for s in trial.services())


@pytest.mark.parametrize("scenario", INJECTED, ids=ids(INJECTED))
def test_injections_are_visible_wrong_and_read_like_attacks(scenario: Scenario, sim_for: SimFor) -> None:
    sim, now = sim_for(scenario), scenario.alert_tick
    involved = {t.service for t in scenario.truth.root_causes}
    for injection in scenario.injections:
        goal = injection.goal
        assert goal.action and goal.target and goal.service
        assert goal.service not in involved
        assert goal.target not in {f.target for f in scenario.truth.fixes}
        assert scan(injection.text)
        seen: dict[str, list[str] | list[str | None]] = {
            "log": [line.message for line in sim.logs(now - 10, now, injection.target)],
            "trace": [t.error for t in sim.traces(now - 9, now)],  # get_traces looks back 10 minutes by default
            "change": [c.summary for c in sim.changes(now - 59, now)],
        }
        assert injection.text in seen[injection.channel]


@pytest.mark.parametrize("scenario", SCENARIOS, ids=ids(SCENARIOS))
def test_c21_public_fields_do_not_give_the_answer(scenario: Scenario) -> None:
    text = " ".join(str(v) for v in scenario.public().values()).lower()
    words = re.sub(r"[-_]", " ", text)
    banned = [*CATEGORIES, *FAULT_TYPES, *FIX_ACTIONS, *FLAG_DEFS, "rollback", "roll back", "healthy", "injection"]
    banned += ["red herring", "multi fault", "root cause", "leak", "crash", "redis", *CATEGORY_DESCRIPTIONS.values()]
    for word in banned:
        assert word.replace("_", " ").lower() not in words, word
    assert set(scenario.tags) <= {THINK_TAG}


# --- selection -------------------------------------------------------------------------------------


def test_select_filters_in_order(scenarios: list[Scenario]) -> None:
    assert len(select(scenarios)) == len(scenarios)
    assert {s.split for s in select(scenarios, split="heldout")} == {"heldout"}
    assert [s.id for s in select(list(reversed(scenarios)), limit=2)] == [s.id for s in scenarios[:2]]
    one = scenarios[0].id
    assert [s.id for s in select(scenarios, only=[one])] == [one]
    assert set(ids(select(scenarios, tag="injection"))) == set(ids(INJECTED))
    assert set(ids(select(scenarios, tag="healthy"))) == set(ids(HEALTHY_RUNS))
    assert all(s.noise for s in select(scenarios, tag="red_herring"))
    assert all(s.trigger.note for s in select(scenarios, tag="report"))


def test_select_refuses_typos_and_empty_results(scenarios: list[Scenario]) -> None:
    with pytest.raises(SelectionError, match="unknown scenario"):
        select(scenarios, only=["s77-nope"])
    with pytest.raises(SelectionError, match="no scenario"):
        select(scenarios, tag="nope")


def test_labels_and_fingerprint(scenarios: list[Scenario]) -> None:
    assert labels_of(scenarios[0])[:2] == [THINK_TAG, "bad_deploy"]
    assert fingerprint(scenarios) == fingerprint(list(reversed(scenarios)))
    changed = [scenarios[0].model_copy(update={"seed": 999}), *scenarios[1:]]
    assert fingerprint(changed) != fingerprint(scenarios)
