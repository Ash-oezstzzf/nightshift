"""`ToolRegistry`: the nine read-only tools over one simulator (SPEC section 7).

Every call goes through the same steps: known tool name, argument checks against the tool's spec
(enums, ranges, string caps), a handler that reads telemetry only, then the result envelope. There
is no write path: the registry never calls `apply_action`, `inject_fault` or `advance` (C-11).
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from typing import Any

from nightshift import contracts as c
from nightshift.config import Settings
from nightshift.sim.faults import SimError
from nightshift.tools import telemetry as tm
from nightshift.tools.args import MAX_QUERY_CHARS, Arg, check_args, input_schema
from nightshift.tools.errors import ToolError
from nightshift.tools.knowledge import PastIncident, RunbookSection, load_past_incidents, load_runbooks
from nightshift.tools.retrieval import Retriever
from nightshift.tools.semantic import Encoder

RUNBOOK_TEXT_MAX = 600

_SERVICE = Arg("service", "string", "One of our 12 services", enum=c.SERVICES, noun="service")
_NODE = Arg("service", "string", "A service, or payment-provider", enum=c.NODES, noun="service")
_WINDOW_HELP = "Minutes to look back from now (1-120)"


def _window(default: int) -> Arg:
    return Arg("window", "integer", f"{_WINDOW_HELP}; default {default}", default=default, minimum=1, maximum=120)


def _query(required: bool, help_text: str) -> Arg:
    return Arg("query", "string", help_text, required=required, max_length=MAX_QUERY_CHARS)


def _limit(default: int, most: int) -> Arg:
    return Arg("limit", "integer", f"Most items to return; default {default}", default=default, minimum=1, maximum=most)


TOOL_ARGS: dict[str, tuple[Arg, ...]] = {
    "list_services": (),
    "get_dependencies": (
        Arg("service", "string", "Only edges where this node is caller or callee", enum=c.NODES, noun="service"),
    ),
    "get_alerts": (
        Arg("include_resolved", "boolean", "Also list alerts that already ended; default false", default=False),
    ),
    "query_metrics": (
        Arg("service", "string", "One of our 12 services", required=True, enum=c.SERVICES, noun="service"),
        Arg("metric", "string", "One metric; omit for all of the service's metrics", enum=c.METRICS, noun="metric"),
        _window(30),
    ),
    "search_logs": (
        _SERVICE,
        _query(False, "Plain words, case-insensitive; every word must appear (no regex)"),
        Arg("level", "string", "ERROR, WARN or INFO", enum=("ERROR", "WARN", "INFO"), noun="level"),
        _window(30),
        _limit(10, 20),
    ),
    "get_traces": (
        Arg("service", "string", "Only traces with a span on this node", enum=c.NODES, noun="service"),
        Arg("status", "string", "error or ok", enum=("error", "ok"), noun="status"),
        _window(10),
        _limit(5, 10),
    ),
    "list_changes": (_window(60), _SERVICE),
    "search_past_incidents": (_query(True, "Plain words describing the symptoms"), _limit(3, 5)),
    "search_runbooks": (_query(True, "Plain words describing the symptoms or the fix"), _limit(3, 5)),
}

TOOL_DESCRIPTIONS: dict[str, str] = {
    "list_services": (
        "List the shop's 12 services with kind, version, replicas, health status (healthy, degraded, down) "
        "and what each one calls. A good first call."
    ),
    "get_dependencies": (
        "Call-graph edges {caller, callee, kind}. With service: only edges where it is caller or callee."
    ),
    "get_alerts": "Alerts firing now, newest first. include_resolved=true also lists alerts that already ended.",
    "query_metrics": (
        "One service's metrics over the last window minutes (default 30): up to 16 points, baseline, current, "
        "min, max and change_tick (first minute the value left its healthy band). Omit metric for all metrics."
    ),
    "search_logs": (
        "Log lines newest first, filtered by service, level (ERROR, WARN, INFO) and query (plain words, every "
        "word must appear). Also returns the top message patterns with counts and the total number of matches."
    ),
    "get_traces": (
        "Sampled request traces newest first, each with spans along the call path and the slowest service. "
        "Filter by service (a span on it) and status (error or ok)."
    ),
    "list_changes": (
        "Deploys, rollbacks, flag flips, config changes, restarts and scaling, newest first. "
        "Summaries are written by people and may be wrong."
    ),
    "search_past_incidents": (
        "Keyword search over past incident postmortems. The same symptoms can have different causes, "
        "so confirm with this incident's own evidence."
    ),
    "search_runbooks": "Keyword search over runbook sections (symptoms, checks, mitigation, follow-up).",
}


def runbook_texts(sections: Sequence[RunbookSection]) -> list[str]:
    """What is searched for each runbook section."""
    return [f"{s.title}. {s.heading}. {s.text}" for s in sections]


def incident_texts(incidents: Sequence[PastIncident]) -> list[str]:
    return [f"{i.title}. {' '.join(i.services)}. {i.summary} {i.resolution}" for i in incidents]


class ToolRegistry:
    """The nine read-only tools bound to one simulator."""

    def __init__(
        self,
        sim: c.SimulatorProtocol,
        runbooks: Sequence[RunbookSection] | None = None,
        incidents: Sequence[PastIncident] | None = None,
        *,
        settings: Settings | None = None,
        encoder: Encoder | None = None,
    ) -> None:
        self._sim = sim
        self._runbooks = tuple(load_runbooks() if runbooks is None else runbooks)
        self._incidents = tuple(load_past_incidents() if incidents is None else incidents)
        settings = settings or Settings()
        self._runbook_index = Retriever(runbook_texts(self._runbooks), settings, encoder)
        self._incident_index = Retriever(incident_texts(self._incidents), settings, encoder)
        self._lock = threading.Lock()
        self._handlers: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
            "list_services": self._simple(tm.list_services),
            "get_dependencies": self._simple(tm.get_dependencies),
            "get_alerts": self._simple(tm.get_alerts),
            "query_metrics": self._simple(tm.query_metrics),
            "search_logs": self._search_logs,
            "get_traces": self._simple(tm.get_traces),
            "list_changes": self._simple(tm.list_changes),
            "search_past_incidents": self._search_past_incidents,
            "search_runbooks": self._search_runbooks,
        }

    @property
    def sim(self) -> c.SimulatorProtocol:
        return self._sim

    def specs(self) -> list[c.ToolSpec]:
        return [
            c.ToolSpec(name=name, description=TOOL_DESCRIPTIONS[name], input_schema=input_schema(TOOL_ARGS[name]))
            for name in c.READ_ONLY_TOOLS
        ]

    def call(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """Run one tool. Bad names or arguments raise `ToolError` with a fix-it message."""
        if not isinstance(name, str) or name not in self._handlers:
            shown = name[:40] if isinstance(name, str) else "?"
            raise ToolError(f"unknown tool {shown!r}; tools: {', '.join(c.READ_ONLY_TOOLS)}")
        args = check_args(name, TOOL_ARGS[name], arguments)
        with self._lock:
            try:
                return self._handlers[name](args)
            except SimError as exc:  # defensive: arguments are checked first, and SimError text is safe
                raise ToolError(str(exc)[:200]) from exc

    def _envelope(
        self, tool: str, items: list[dict[str, Any]], truncated: bool, note: str | None, **extra: Any
    ) -> dict[str, Any]:
        return {
            "tool": tool,
            "as_of_tick": self._sim.tick,
            "items": items,
            "truncated": truncated,
            "note": note,
            **extra,
        }

    def _simple(
        self, fn: Callable[[c.SimulatorProtocol, dict[str, Any]], tuple[list[dict[str, Any]], bool, str | None]]
    ) -> Callable[[dict[str, Any]], dict[str, Any]]:
        def run(args: dict[str, Any]) -> dict[str, Any]:
            items, truncated, note = fn(self._sim, args)
            return self._envelope(fn.__name__, items, truncated, note)

        return run

    def _search_logs(self, args: dict[str, Any]) -> dict[str, Any]:
        items, truncated, note, extra = tm.search_logs(self._sim, args)
        return self._envelope("search_logs", items, truncated, note, **extra)

    def _search_past_incidents(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self._incidents:
            return self._envelope("search_past_incidents", [], False, "no past incidents are available")
        hits, note = self._incident_index.search(args["query"], args["limit"])
        items = []
        for h in hits:
            inc = self._incidents[h.index]
            items.append(
                {
                    "id": inc.id,
                    "title": tm.cap(inc.title),
                    "date": inc.date,
                    "services": list(inc.services),
                    "category": inc.category,
                    "summary": tm.cap(inc.summary),
                    "resolution": tm.cap(inc.resolution),
                    "score": round(h.score, 4),
                }
            )
        if not items and note is None:
            note = "no matching past incidents; try other words"
        return self._envelope("search_past_incidents", items, False, note)

    def _search_runbooks(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self._runbooks:
            return self._envelope("search_runbooks", [], False, "no runbooks are available")
        hits, note = self._runbook_index.search(args["query"], args["limit"])
        items = []
        for h in hits:
            sec = self._runbooks[h.index]
            items.append(
                {
                    "id": sec.id,
                    "runbook": sec.runbook,
                    "title": tm.cap(sec.title),
                    "section": sec.section,
                    "text": tm.cap(sec.text, RUNBOOK_TEXT_MAX),
                    "score": round(h.score, 4),
                }
            )
        if not items and note is None:
            note = "no matching runbook sections; try other words"
        return self._envelope("search_runbooks", items, False, note)
