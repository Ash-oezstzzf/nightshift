"""The investigation as a LangGraph graph, with a second look before the report.

    first_look -> plan <-> gather
                   |
                diagnose -> check -> report
                   ^          |
                   +- second_look

Planning, gathering, budgets, injection flags and the answer checks are the methods of `Investigator`, so
every safety rule holds for both. The graph adds one thing, because the most common mistake of the plain
loop was to blame a service without reading its logs: `check` sends such a diagnosis back once, and
`second_look` reads those logs and looks for similar past incidents before the model answers again. Its
tool calls are kept free from the normal budget. When the second answer is not usable, the first stands.

LangGraph brings LangSmith, which can send traces to a server when an environment variable says so.
That is switched off here for every run.
"""

from __future__ import annotations

from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context

from nightshift.agent.loop import Investigator, StopReason, Validator, _Answer, _Planned, _Run, _Stop
from nightshift.agent.prompts import second_look_request
from nightshift.agent.recall import recall_query
from nightshift.contracts import InvestigationResult, ToolSpec, ValidationReport

SECOND_LOOK_CALLS = 3
LOGS_REASON = "Second look: read the logs of the suspected service."
PAST_REASON = "Second look: find similar past incidents."


class State(TypedDict, total=False):
    run: _Run
    specs: list[ToolSpec]
    validators: dict[str, Validator]
    planned: _Planned | None
    stopped_by: StopReason | None
    answer: _Answer
    suspect: str | None  # the blamed service whose logs nobody has read
    looked_twice: bool
    result: InvestigationResult


class GraphInvestigator(Investigator):
    """`Investigator` with its control flow in a graph."""

    @property
    def _planned_calls(self) -> int:
        reserve = SECOND_LOOK_CALLS if self.settings.second_look else 0
        return max(1, self.settings.max_tool_calls - reserve)

    async def _conduct(self, run: _Run, specs: list[ToolSpec], validators: dict[str, Validator]) -> InvestigationResult:
        start: State = {"run": run, "specs": specs, "validators": validators, "looked_twice": False}
        limit = 2 * self.settings.max_steps + 20  # the budgets stop a run long before this
        with tracing_context(enabled=False):
            end = await self._graph().ainvoke(start, config={"recursion_limit": limit})
        result: InvestigationResult = end["result"]
        return result

    def _graph(self) -> Any:
        graph = StateGraph(State)
        graph.add_node("first_look", self._first_look_node)
        graph.add_node("plan", self._plan_node)
        graph.add_node("gather", self._gather_node)
        graph.add_node("diagnose", self._diagnose_node)
        graph.add_node("check", self._check_node)
        graph.add_node("second_look", self._second_look_node)
        graph.add_node("report", self._report_node)
        graph.add_edge(START, "first_look")
        graph.add_edge("first_look", "plan")
        graph.add_conditional_edges("plan", self._after_plan, ["plan", "gather", "diagnose"])
        graph.add_edge("gather", "plan")
        graph.add_edge("diagnose", "check")
        graph.add_conditional_edges("check", self._after_check, ["second_look", "report"])
        graph.add_edge("second_look", "diagnose")
        graph.add_edge("report", END)
        return graph.compile()

    async def _first_look_node(self, state: State) -> State:
        if self.settings.first_look:
            await self._first_look(state["run"], state["validators"])
        return {"planned": None}

    async def _plan_node(self, state: State) -> State:
        planned = await self._plan(state["run"], state["specs"], state["validators"])
        if isinstance(planned, str):
            return {"planned": None, "stopped_by": planned}
        return {"planned": planned}

    @staticmethod
    def _after_plan(state: State) -> Literal["plan", "gather", "diagnose"]:
        if state.get("stopped_by"):
            return "diagnose"
        return "gather" if state.get("planned") else "plan"

    async def _gather_node(self, state: State) -> State:
        planned = state["planned"]
        assert planned is not None  # noqa: S101  # nosec B101 - the edge leads here only with a call
        await self._gather(state["run"], planned)
        return {"planned": None}

    async def _diagnose_node(self, state: State) -> State:
        run = state["run"]
        if not state["looked_twice"]:
            return {"answer": await self._answer(run)}
        first = state["answer"]
        try:
            second = await self._ask(run, second_look_request(state["suspect"] or ""))
        except _Stop:
            return {}
        if not second.ok:
            return {}
        report = first.report or ValidationReport(ok=True, retried=False)
        return {"answer": _Answer(report, second.diagnosis)}

    async def _check_node(self, state: State) -> State:
        if state["looked_twice"] or not self.settings.second_look:
            return {"suspect": None}
        return {"suspect": self._unread_suspect(state["run"], state["answer"], state["validators"])}

    @staticmethod
    def _unread_suspect(run: _Run, answer: _Answer, validators: dict[str, Validator]) -> str | None:
        """The blamed service, when the diagnosis stands without anybody having read its logs."""
        diagnosis, logs = answer.diagnosis, validators.get("search_logs")
        if diagnosis is None or diagnosis.status != "incident" or logs is None:
            return None
        service = diagnosis.root_cause.service
        if not logs.is_valid({"service": service}):
            return None  # for example the outside payment provider, which has no logs
        read = any(s.tool == "search_logs" and s.ok and s.arguments.get("service") == service for s in run.steps)
        return None if read else service

    @staticmethod
    def _after_check(state: State) -> Literal["second_look", "report"]:
        return "second_look" if state.get("suspect") else "report"

    async def _second_look_node(self, state: State) -> State:
        run, validators, service = state["run"], state["validators"], state["suspect"]
        patterns: list[dict[str, Any]] = []
        for level in ("ERROR", "WARN"):
            if patterns or run.tool_calls >= self.settings.max_tool_calls:
                break
            step = await self._look(run, "search_logs", {"service": service, "level": level}, LOGS_REASON)
            patterns = list((step.result or {}).get("patterns") or [])
        alerts: list[dict[str, Any]] = next(
            (s.result.get("items", []) for s in run.steps if s.tool == "get_alerts" and s.result), []
        )
        query = recall_query([a for a in alerts if a.get("service") == service], patterns)
        if query and "search_past_incidents" in validators and run.tool_calls < self.settings.max_tool_calls:
            await self._look(run, "search_past_incidents", {"query": query}, PAST_REASON)
        return {"looked_twice": True}

    async def _report_node(self, state: State) -> State:
        stopped_by: StopReason = state.get("stopped_by") or "answer"
        return {"result": await self._report(state["run"], stopped_by, state["answer"])}


__all__ = ["GraphInvestigator"]
