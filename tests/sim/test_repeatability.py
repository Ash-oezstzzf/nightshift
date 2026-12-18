"""Acceptance criterion 1: the same scenario and seed give byte-identical tool output, across two
simulators, after unrelated queries, and across processes."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from nightshift import config
from nightshift import contracts as c
from nightshift.sim import Simulator
from nightshift.tools import ToolRegistry
from tests.sim.factories import CALLS, dump_all, kitchen_sink_scenario

CHILD = """
import sys
from pathlib import Path
from nightshift.sim import Simulator, load_scenario
from nightshift.tools import ToolRegistry
from tests.sim.factories import dump_all
sim = Simulator.from_scenario(load_scenario(Path(sys.argv[1])))
sys.stdout.write(dump_all(ToolRegistry(sim)))
"""


def test_two_simulators_give_identical_output() -> None:
    a = Simulator.from_scenario(kitchen_sink_scenario())
    b = Simulator.from_scenario(kitchen_sink_scenario())
    assert dump_all(ToolRegistry(a)) == dump_all(ToolRegistry(b))


def test_output_does_not_depend_on_query_order_or_earlier_queries() -> None:
    a = Simulator.from_scenario(kitchen_sink_scenario())
    b = Simulator.from_scenario(kitchen_sink_scenario())
    reg_b = ToolRegistry(b)
    # Unrelated queries first, in another order, touching other ticks and caches.
    for name, args in reversed(CALLS):
        reg_b.call(name, args)
    b.logs(0, 60)
    b.traces(0, 60)
    b.state(spark_window=120)
    expected = json.loads(dump_all(ToolRegistry(a)))
    for entry in expected:
        assert json.dumps(reg_b.call(entry["call"], entry["args"]), sort_keys=True) == json.dumps(
            entry["result"], sort_keys=True
        )


def test_clone_is_identical_then_independent() -> None:
    a = Simulator.from_scenario(kitchen_sink_scenario())
    b = a.clone()
    assert dump_all(ToolRegistry(a)) == dump_all(ToolRegistry(b))
    b.advance(5)
    assert a.tick == 60 and b.tick == 65
    a.advance(5)
    assert dump_all(ToolRegistry(a)) == dump_all(ToolRegistry(b))


def test_different_seeds_differ() -> None:
    a = Simulator.from_scenario(kitchen_sink_scenario(seed=1))
    b = Simulator.from_scenario(kitchen_sink_scenario(seed=2))
    assert dump_all(ToolRegistry(a)) != dump_all(ToolRegistry(b))


def test_identical_across_processes(tmp_path: Path) -> None:
    scenario = kitchen_sink_scenario()
    path = tmp_path / "scenario.json"
    path.write_text(scenario.model_dump_json(), encoding="utf-8")
    here = dump_all(ToolRegistry(Simulator.from_scenario(scenario)))
    child = subprocess.run(  # noqa: S603 - fixed interpreter and script, no shell
        [sys.executable, "-c", CHILD, str(path)],
        cwd=config.REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    assert child.stdout == here


def test_healthy_shop_is_repeatable_and_quiet() -> None:
    a, b = Simulator(seed=7), Simulator(seed=7)
    a.advance(120)
    b.advance(60)
    b.advance(60)
    assert a.state().model_dump() == b.state().model_dump()
    assert a.alerts(include_resolved=True) == []
    assert all(s.status == "healthy" for s in a.services())
    assert isinstance(a, c.SimulatorProtocol)
