"""Shared fixtures: the real scenario files, loaded once, and their simulators at the alert tick."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from nightshift.contracts import Scenario
from nightshift.sim import Simulator, list_scenarios

SCENARIOS = list_scenarios()
_SIMS: dict[str, Simulator] = {}


@pytest.fixture(scope="session")
def scenarios() -> list[Scenario]:
    return SCENARIOS


@pytest.fixture(scope="session")
def by_id(scenarios: list[Scenario]) -> dict[str, Scenario]:
    return {s.id: s for s in scenarios}


@pytest.fixture(scope="session")
def sim_for() -> Callable[[Scenario], Simulator]:
    """A simulator at the alert tick. Shared: tests must clone it before changing it."""

    def get(scenario: Scenario) -> Simulator:
        if scenario.id not in _SIMS:
            _SIMS[scenario.id] = Simulator.from_scenario(scenario)
        return _SIMS[scenario.id]

    return get
