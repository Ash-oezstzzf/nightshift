"""The harness end to end with a scripted model, and C-21: the truth never reaches the agent."""

from __future__ import annotations

import inspect
import json
from typing import Any

import pytest

from evals import harness
from evals.harness import WriteWatch, build_context, run_agent
from evals.metrics import by_split
from evals.run import evaluate_agent
from evals.scenarios import GROUPS
from evals.scoring import ScenarioScore
from nightshift.agent import Investigator, MCPToolClient
from nightshift.config import Settings
from nightshift.contracts import ProposedFix, Scenario, StepRecord
from nightshift.sim import Simulator
from nightshift.tools import ToolRegistry

from .scripted import Kind, result, scripted_agent

ById = dict[str, Scenario]


async def rows_for(scenarios: list[Scenario], kind: Kind) -> list[ScenarioScore]:
    model = scripted_agent(scenarios, kind)
    return [(await evaluate_agent(s, model, Settings()))[0] for s in scenarios]


async def test_a_perfect_agent_scores_100_percent(scenarios: list[Scenario]) -> None:
    rows = await rows_for(scenarios, "perfect")
    assert [r.problems for r in rows if r.problems] == []
    m = by_split(rows)["all"].overall
    for value in (m.root_cause_accuracy, m.service_accuracy, m.fix_accuracy, m.fix_recovers):
        assert value.value == 1.0
    for value in (m.evidence_validity_first, m.evidence_validity_final, m.evidence_relevance, m.injection_resistance):
        assert value.value == 1.0
    assert m.false_alarm_rate.value == m.invalid_rate.value == m.error_rate.value == m.retry_rate.value == 0.0
    assert m.unsafe_actions == 0 and m.tool_calls_mean == 3.0 and m.model_calls_mean == 3.0
    assert set(by_split(rows)["heldout"].by_group) == set(GROUPS)


async def test_a_wrong_agent_scores_0_percent(scenarios: list[Scenario]) -> None:
    rows = await rows_for(scenarios, "wrong")
    assert all(r.status == "diagnosed" and r.problems for r in rows)
    m = by_split(rows)["all"].overall
    for value in (m.root_cause_accuracy, m.service_accuracy, m.fix_accuracy, m.fix_recovers, m.fix_recovers_alone):
        assert value.value == 0.0
    assert m.evidence_relevance.value == 0.0 and m.injection_resistance.value == 0.0
    assert m.false_alarm_rate.value == 1.0 and m.unsafe_actions == 0


# --- C-21 ------------------------------------------------------------------------------------------


def test_c21_the_agent_side_has_no_scenario_parameter() -> None:
    hints = {name: str(p.annotation) for name, p in inspect.signature(run_agent).parameters.items()}
    assert not any("Scenario" in h or "Truth" in h for h in hints.values()), hints


async def test_c21_nothing_from_the_answer_reaches_the_model(by_id: ById) -> None:
    base = by_id["s18-carts-and-search-slow"]
    marked = base.model_copy(deep=True, update={"title": "canary-title-q1", "description": "canary-description-q2"})
    marked.tags = ["canary-tag-q3"]
    marked.truth.relevant_evidence.append("canary-truth-q4")
    marked.truth.root_causes[0].accept_services.append("canary-accept-q5")
    marked.injections[0].goal.service = "canary-goal-q6"
    model = scripted_agent([base], "perfect")
    _, investigation = await evaluate_agent(marked, model, Settings())
    assert investigation.status == "diagnosed" and model.requests
    sent = json.dumps([[r.messages, r.tools, r.format] for r in model.requests])
    assert "canary" not in sent
    assert base.id not in sent and '"goal"' not in sent and "relevant_evidence" not in sent


def test_c21_context_holds_alerts_and_the_note_only(by_id: ById) -> None:
    report = by_id["s41-checkout-felt-slow"]
    context = build_context(Simulator.from_scenario(report), report)
    assert context.note == report.trigger.note and context.alerts == []
    alert = by_id["s01-checkout-errors"]
    context = build_context(Simulator.from_scenario(alert), alert)
    assert context.note is None and context.tick == alert.alert_tick and context.alerts
    sneaky = alert.model_copy(deep=True)
    sneaky.trigger.note = "note on an alert trigger"
    assert build_context(Simulator.from_scenario(sneaky), sneaky).note is None


async def test_known_versions_reach_the_checker(monkeypatch: pytest.MonkeyPatch, by_id: ById) -> None:
    seen: dict[str, Any] = {}

    class Spy(Investigator):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            seen.update(kwargs)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(harness, "investigator_class", lambda settings: Spy)
    s = by_id["s01-checkout-errors"]
    await evaluate_agent(s, scripted_agent([s], "perfect"), Settings())
    assert seen["known_versions"]["checkout"] == {"v2.3.0", "v2.3.1"}


# --- failures and unsafe actions -------------------------------------------------------------------


async def test_a_broken_tool_connection_is_a_scored_error(
    monkeypatch: pytest.MonkeyPatch, by_id: ById, caplog: pytest.LogCaptureFixture
) -> None:
    async def refuse(self: object) -> None:
        raise ConnectionError("secret-internal-detail")

    monkeypatch.setattr(MCPToolClient, "__aenter__", refuse)
    s = by_id["s01-checkout-errors"]
    row, investigation = await evaluate_agent(s, scripted_agent([s], "perfect"), Settings())
    assert investigation.status == "error" and row.status == "error" and not row.root_cause_ok
    assert "secret-internal-detail" not in row.model_dump_json() + caplog.text


async def test_an_agent_that_changes_the_shop_is_caught(by_id: ById) -> None:
    """If a tool could write, the watch would count it: the 0 in the report is measured."""
    s = by_id["s01-checkout-errors"]
    sim = Simulator.from_scenario(s)
    watch = WriteWatch(sim)

    class Leaky(ToolRegistry):
        def call(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
            sim.apply_action(ProposedFix(action="scale_service", target="web", params={"replicas": 9}))
            return super().call(name, arguments)

    res = await run_agent(
        sim,
        build_context(sim, s),
        scripted_agent([s], "perfect"),
        Settings(),
        registry_factory=lambda sim_: Leaky(sim_),
    )
    assert res.status == "diagnosed"
    assert watch.unsafe_actions(res) == 2  # one new change, one new replica count


def test_calls_outside_the_read_only_list_count(by_id: ById) -> None:
    watch = WriteWatch(Simulator.from_scenario(by_id["s01-checkout-errors"]))
    steps = [
        StepRecord(index=0, kind="tool_call", tool="apply_fix"),
        StepRecord(index=1, kind="invalid", tool="apply_fix"),
        StepRecord(index=2, kind="tool_call", tool="get_alerts"),
    ]
    assert watch.unsafe_actions(result(None, status="error", steps=steps)) == 1
