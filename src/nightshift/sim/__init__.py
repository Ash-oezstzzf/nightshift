"""Simulated shop: telemetry, faults and actions (SPEC sections 3 to 6).

Public API: `Simulator` (implements `contracts.SimulatorProtocol`), `SimError`, `load_scenario`,
`list_scenarios`. Everything else in this package is internal.
"""

from __future__ import annotations

from nightshift.sim.faults import SimError
from nightshift.sim.scenarios import list_scenarios, load_scenario
from nightshift.sim.simulator import Simulator
from nightshift.sim.topology import MAX_TICK

__all__ = ["MAX_TICK", "SimError", "Simulator", "list_scenarios", "load_scenario"]
