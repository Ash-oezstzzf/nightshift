"""What the graph adds to the loop: the second look before the report (SPEC section 9).

The shared behaviour (steps, budgets, checks, injection flags) is covered by `test_loop.py` and
`test_budgets.py`, which run against both versions.
"""

from __future__ import annotations

from typing import Any

import pytest
from langsmith.utils import tracing_is_enabled
from mcp.server.mcpserver import MCPServer

from nightshift.agent import Investigator, investigator_class
from nightshift.agent.graph import SECOND_LOOK_CALLS, GraphInvestigator
from nightshift.agent.llm import FakeChat, ModelError
from nightshift.agent.mcp_client import MCPToolClient
from nightshift.agent.recall import LOGS_REASON
from nightshift.config import ConfigError, Settings
from nightshift.contracts import AlertContext, InvestigationResult
from tests.agent.conftest import ALERT_ID, CHECKOUT_LOG_ID, DEPLOY_ID, answer, diagnosis, step

GRAPH = Settings(agent="graph", first_look=False)
SEARCHES = [step("get_alerts"), step("list_changes"), step("query_metrics", {"service": "checkout"})]


async def run(
    server: MCPServer, script: list[Any], context: AlertContext, settings: Settings = GRAPH
) -> tuple[InvestigationResult, FakeChat]:
    model = FakeChat(script)
    async with MCPToolClient(server, settings=settings) as tools:
        return await GraphInvestigator(model, tools, settings).investigate(context), model


def second_look_steps(result: InvestigationResult) -> list[str | None]:
    return [s.tool for s in result.steps if s.reason == LOGS_REASON]


async def test_unread_logs_are_read_before_the_report(fake_server: MCPServer, context: AlertContext) -> None:
    changed = diagnosis([CHECKOUT_LOG_ID, DEPLOY_ID])
    script = [*SEARCHES, step("final_answer"), answer(diagnosis()), answer(changed)]
    result, model = await run(fake_server, script, context)
    assert result.status == "diagnosed" and result.diagnosis is not None
    assert result.diagnosis.evidence == [CHECKOUT_LOG_ID, DEPLOY_ID]  # the second answer, citing the new logs
    assert result.first_answer == diagnosis()
    assert "search_logs" in second_look_steps(result)
    assert result.tool_calls == len([s for s in result.steps if s.kind == "tool_call"])
    logs = [m for m in model.requests[-1].messages if m["role"] == "tool"][-1]
    assert 'trust="untrusted"' in logs["content"]


async def test_no_second_look_when_the_logs_were_read(fake_server: MCPServer, context: AlertContext) -> None:
    script = [*SEARCHES, step("search_logs", {"service": "checkout"}), step("final_answer"), answer(diagnosis())]
    result, model = await run(fake_server, script, context)
    assert result.status == "diagnosed" and second_look_steps(result) == []
    assert len(model.requests) == len(script)


async def test_no_second_look_for_no_incident(fake_server: MCPServer, context: AlertContext) -> None:
    healthy = diagnosis(
        [ALERT_ID],
        status="no_incident",
        root_cause={"service": "none", "category": "none", "summary": "nothing is wrong"},
        proposed_fix={"action": "none", "target": "none", "params": {}},
    )
    result, _ = await run(fake_server, [*SEARCHES, step("final_answer"), answer(healthy)], context)
    assert result.status == "diagnosed" and second_look_steps(result) == []


@pytest.mark.parametrize("second", [answer(diagnosis(["log:made-up:t1:0", "x"])), ModelError("timeout")])
async def test_the_first_answer_stands_when_the_second_is_unusable(
    fake_server: MCPServer, context: AlertContext, second: Any
) -> None:
    script = [*SEARCHES, step("final_answer"), answer(diagnosis()), second]
    result, _ = await run(fake_server, script, context)
    assert result.status == "diagnosed" and result.diagnosis is not None
    assert result.diagnosis.evidence == diagnosis()["evidence"]


async def test_the_second_look_stays_inside_the_tool_budget(fake_server: MCPServer, context: AlertContext) -> None:
    settings = Settings(agent="graph", first_look=False, max_tool_calls=SECOND_LOOK_CALLS + 1)
    result, _ = await run(
        fake_server,
        [step("get_alerts"), answer(diagnosis([ALERT_ID, "alert:checkout:latency_high:t89"]))] * 2,
        context,
        settings,
    )
    assert result.stopped_by == "tool_budget"  # the model planned one call, the rest was kept back
    assert 1 < result.tool_calls <= settings.max_tool_calls


async def test_nothing_is_traced_to_langsmith(
    fake_server: MCPServer, context: AlertContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    seen: list[Any] = []
    original = GraphInvestigator._plan

    async def spy(self: GraphInvestigator, *args: Any) -> Any:
        seen.append(tracing_is_enabled())
        return await original(self, *args)

    monkeypatch.setattr(GraphInvestigator, "_plan", spy)
    await run(fake_server, [*SEARCHES, step("final_answer"), answer(diagnosis()), answer(diagnosis())], context)
    assert seen and not any(seen)


def test_the_version_is_a_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    assert investigator_class(Settings()) is Investigator
    monkeypatch.setenv("NIGHTSHIFT_AGENT", "graph")
    monkeypatch.setenv("NIGHTSHIFT_SECOND_LOOK", "false")
    settings = Settings.from_env()
    assert investigator_class(settings) is GraphInvestigator and settings.second_look is False
    monkeypatch.setenv("NIGHTSHIFT_AGENT", "magic")
    with pytest.raises(ConfigError, match="NIGHTSHIFT_AGENT"):
        Settings.from_env()
