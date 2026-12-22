"""The query the agent would send at the start of each scenario, without a model."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import replace

from nightshift.agent.recall import recall_query
from nightshift.config import Settings
from nightshift.contracts import Scenario
from nightshift.sim import Simulator
from nightshift.tools import ToolRegistry


def alert_queries(scenarios: Sequence[Scenario], settings: Settings) -> Iterator[tuple[Scenario, str]]:
    plain = replace(settings, runbook_search="bm25")
    for scenario in scenarios:
        if not scenario.truth.incident:
            continue
        tools = ToolRegistry(Simulator.from_scenario(scenario), settings=plain)
        alerts = tools.call("get_alerts", {})["items"]
        patterns = tools.call("search_logs", {"level": "ERROR"})["patterns"]
        patterns = patterns or tools.call("search_logs", {"level": "WARN"})["patterns"]
        text = recall_query(alerts, patterns)
        if text:
            yield scenario, text
