"""C-22 / T-45 / T-27: every budget stops the loop with the right `stopped_by`, and a run out of
tokens or time ends with status error and no diagnosis call."""

from __future__ import annotations

import asyncio
import sys
from dataclasses import replace
from typing import Any

import pytest
from mcp.server.mcpserver import MCPServer

from nightshift.agent.graph import GraphInvestigator
from nightshift.agent.llm import FakeChat
from nightshift.agent.loop import Investigator
from nightshift.agent.mcp_client import MCPToolClient
from nightshift.config import Settings
from nightshift.contracts import AlertContext, ChatResult, ToolCallOutcome, ToolSpec
from tests.agent.conftest import TWO_ALERTS, answer, diagnosis, step


class Clock:
    """A fake monotonic clock the scripts move forward."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture(autouse=True, params=["loop", "graph"])
def both_versions(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test here runs against the plain loop and the graph, which must behave the same."""
    if request.param == "graph":
        monkeypatch.setattr(sys.modules[__name__], "Investigator", PlainGraph)


class PlainGraph(GraphInvestigator):
    """The graph without its second look."""

    def __init__(self, model: Any, tools: Any, settings: Settings | None = None, on_event: Any = None, **kw: Any):
        super().__init__(model, tools, replace(settings or Settings(), second_look=False), on_event, **kw)


async def investigate(server: MCPServer, model: Any, context: AlertContext, settings: Settings, **kw: Any) -> Any:
    async with MCPToolClient(server, settings=settings) as tools:
        return await Investigator(model, tools, settings, **kw).investigate(context)


async def test_c22_tool_budget(fake_server: MCPServer, context: AlertContext) -> None:
    settings = Settings(first_look=False, max_tool_calls=2)
    model = FakeChat([step("get_alerts"), step("list_changes"), answer(diagnosis())])
    result = await investigate(fake_server, model, context, settings)
    assert result.stopped_by == "tool_budget" and result.tool_calls == 2
    assert result.status == "diagnosed"  # a stopped loop still asks for the diagnosis once
    assert len(model.requests) == 3


async def test_c22_step_budget_counts_rejected_steps(fake_server: MCPServer, context: AlertContext) -> None:
    settings = Settings(first_look=False, max_steps=3)
    model = FakeChat([step("nope"), step("get_alerts"), step("get_alerts"), answer(diagnosis(TWO_ALERTS))])
    result = await investigate(fake_server, model, context, settings)
    assert result.stopped_by == "step_budget" and result.status == "diagnosed"
    assert [s.kind for s in result.steps] == ["invalid", "tool_call", "duplicate"]
    assert result.model_calls == 4  # 3 steps plus the diagnosis


async def test_c22_token_budget_ends_without_a_diagnosis(fake_server: MCPServer, context: AlertContext) -> None:
    settings = Settings(first_look=False, max_total_tokens=1000)
    model = FakeChat([step("get_alerts", prompt_tokens=900, completion_tokens=150), answer(diagnosis())])
    result = await investigate(fake_server, model, context, settings)
    assert result.stopped_by == "token_budget" and result.status == "error"
    assert result.diagnosis is None and len(model.requests) == 1
    assert result.error == "The investigation ran out of its token budget before a diagnosis."
    assert result.prompt_tokens + result.completion_tokens == 1050


async def test_c22_token_budget_skips_the_retry(fake_server: MCPServer, context: AlertContext) -> None:
    settings = Settings(first_look=False, max_total_tokens=1000)
    script = [step("get_alerts"), step("final_answer"), answer(diagnosis(["trace:t1:1"]), prompt_tokens=1000)]
    model = FakeChat(script)
    result = await investigate(fake_server, model, context, settings)
    assert result.status == "invalid" and result.stopped_by == "token_budget"
    assert not result.validation.retried and len(model.requests) == 3


async def test_c22_wall_time_budget_between_steps(fake_server: MCPServer, context: AlertContext) -> None:
    clock = Clock()

    def slow(messages: Any, tools: Any, fmt: Any, think: bool) -> ChatResult:
        clock.now += 400  # each model call takes 400 simulated seconds
        return step("get_alerts") if len(messages) == 2 else step("list_changes")

    settings = Settings(first_look=False, max_wall_s=600)
    model = FakeChat(slow)
    result = await investigate(fake_server, model, context, settings, clock=clock)
    assert result.stopped_by == "time_budget" and result.status == "error"
    assert result.error == "The investigation ran out of time before a diagnosis."
    assert len(model.requests) == 2 and result.wall_ms == 800_000.0


async def test_c22_t29_a_hung_model_call_is_cut_at_the_wall_time(fake_server: MCPServer, context: AlertContext) -> None:
    clock = Clock()
    calls = 0

    async def hang(messages: Any, tools: Any, fmt: Any, think: bool) -> ChatResult:
        nonlocal calls
        calls += 1
        if calls == 1:
            clock.now += 599.9  # the first step leaves 0.1 s; the second call hangs
            return step("get_alerts")
        await asyncio.sleep(30)
        return step("list_changes")

    settings = Settings(first_look=False, max_wall_s=600)
    result = await asyncio.wait_for(investigate(fake_server, FakeChat(hang), context, settings, clock=clock), 5)
    assert result.stopped_by == "time_budget" and result.status == "error" and result.model_calls == 2


async def test_c22_time_runs_out_during_the_diagnosis(fake_server: MCPServer, context: AlertContext) -> None:
    clock = Clock()

    async def script(messages: Any, tools: Any, fmt: Any, think: bool) -> ChatResult:
        if tools is not None:
            clock.now += 599.9  # the last step leaves 0.1 s for the diagnosis call
            return step("final_answer")
        await asyncio.sleep(30)
        return answer(diagnosis())

    settings = Settings(first_look=False, max_wall_s=600)
    result = await asyncio.wait_for(investigate(fake_server, FakeChat(script), context, settings, clock=clock), 5)
    assert result.status == "error" and result.stopped_by == "time_budget" and result.diagnosis is None


class SlowTools:
    def __init__(self, delay: float) -> None:
        self.delay = delay

    async def list_tools(self) -> list[ToolSpec]:
        return [ToolSpec(name="list_services", description="", input_schema={"type": "object", "properties": {}})]

    async def call(self, name: str, arguments: dict[str, Any]) -> ToolCallOutcome:
        await asyncio.sleep(self.delay)
        return ToolCallOutcome(ok=True, result={"items": []}, duration_ms=1.0)


async def test_c22_loop_guards_tool_calls_with_its_own_timeout(context: AlertContext) -> None:
    settings = Settings(first_look=False, tool_timeout_s=0.05)
    model = FakeChat([step("list_services"), step("final_answer"), answer(diagnosis()), answer(diagnosis())])
    result = await Investigator(model, SlowTools(10), settings).investigate(context)
    assert result.steps[0].kind == "tool_call" and result.steps[0].error == "the tool did not answer in time"


async def test_c22_time_runs_out_during_a_tool_call(context: AlertContext) -> None:
    clock = Clock()
    settings = Settings(first_look=False, max_wall_s=600, tool_timeout_s=60)

    def move(messages: Any, tools: Any, fmt: Any, think: bool) -> ChatResult:
        clock.now += 599.9  # the step itself leaves 0.1 s for the tool call
        return step("list_services")

    result = await Investigator(FakeChat(move), SlowTools(10), settings, clock=clock).investigate(context)
    assert result.stopped_by == "time_budget" and result.status == "error"
    assert (
        result.tool_calls == 1 and result.steps[0].error == "The investigation ran out of time during this tool call."
    )
