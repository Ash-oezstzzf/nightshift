"""Two baselines without a model (SPEC section 13), scored exactly like the agent.

They read the shop through the same tool registry as the agent, so they have the same information and
no more. They show what a simple rule already achieves, which is what the agent has to beat.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any, Literal

from nightshift.config import Settings
from nightshift.contracts import (
    SERVICES,
    AlertContext,
    Diagnosis,
    InvestigationResult,
    ProposedFix,
    RootCause,
    ValidationReport,
    collect_evidence_ids,
    metrics_for,
)
from nightshift.tools import ToolRegistry

CHANGE_WINDOW = 120
ERROR_FLOOR = 0.02  # below this, top_errors says nothing is wrong

BaselineName = Literal["recent_change", "top_errors"]
Baseline = Callable[[AlertContext, "_Recorder"], Diagnosis]


class _Recorder:
    """Calls tools and remembers which evidence IDs came back, as the agent loop does."""

    def __init__(self, registry: ToolRegistry) -> None:
        self._registry = registry
        self.returned: set[str] = set()
        self.calls = 0

    def items(self, tool: str, **arguments: Any) -> list[dict[str, Any]]:
        result = self._registry.call(tool, arguments)
        self.calls += 1
        self.returned |= collect_evidence_ids(result)
        items: list[dict[str, Any]] = result["items"]
        return items


def _no_incident(evidence: list[str], why: str) -> Diagnosis:
    return Diagnosis(
        status="no_incident",
        root_cause=RootCause(service="none", category="none", summary=why),
        evidence=evidence,
        proposed_fix=ProposedFix(action="none", target="none"),
        confidence=0.5,
    )


def _undo(change: dict[str, Any]) -> tuple[str, ProposedFix]:
    """(category, fix) that takes a change back. A config change has no category of its own, so it counts
    as a bad deploy; like every other kind it gets a restart."""
    service = str(change["service"])
    details = change["details"]
    if change["kind"] == "deploy":
        return "bad_deploy", ProposedFix(
            action="rollback_deploy", target=service, params={"to_version": details["from_version"]}
        )
    if change["kind"] == "flag":
        return "bad_flag", ProposedFix(
            action="set_flag", target=service, params={"flag": details["flag"], "value": details["old"]}
        )
    return "bad_deploy", ProposedFix(action="restart_service", target=service)


def recent_change(context: AlertContext, tools: _Recorder) -> Diagnosis:
    """Blame the newest change made before the first firing alert started (or before now, for a report)."""
    alerts = [str(a["id"]) for a in tools.items("get_alerts")]
    cutoff = min((a.started_tick for a in context.alerts), default=context.tick)
    changes = [c for c in tools.items("list_changes", window=CHANGE_WINDOW) if c["tick"] <= cutoff and c["service"]]
    if not changes:
        return _no_incident(alerts, "No change was made before the alert.")
    change = changes[0]  # newest first
    category, fix = _undo(change)
    return Diagnosis(
        status="incident",
        root_cause=RootCause(
            service=str(change["service"]), category=category, summary="The most recent change before the alert."
        ),
        evidence=[str(change["id"]), *alerts],
        proposed_fix=fix,
        confidence=0.5,
    )


def top_errors(context: AlertContext, tools: _Recorder) -> Diagnosis:
    """Blame the service with the highest error rate now, and restart it."""
    alerts = tools.items("get_alerts")
    rates = [
        tools.items("query_metrics", service=service, metric="error_rate")[0]
        for service in SERVICES
        if "error_rate" in metrics_for(service)
    ]
    worst = max(rates, key=lambda item: float(item["current"]))  # ties: SERVICES order
    service = str(worst["service"])
    if float(worst["current"]) < ERROR_FLOOR:
        return _no_incident([str(worst["id"])], "No service has a raised error rate.")
    return Diagnosis(
        status="incident",
        root_cause=RootCause(service=service, category="bad_deploy", summary="The highest error rate right now."),
        evidence=[str(worst["id"]), *(str(a["id"]) for a in alerts if a["service"] == service)],
        proposed_fix=ProposedFix(action="restart_service", target=service),
        confidence=0.5,
    )


BASELINES: dict[BaselineName, Baseline] = {"recent_change": recent_change, "top_errors": top_errors}


def run_baseline(
    name: BaselineName, context: AlertContext, registry: ToolRegistry, settings: Settings
) -> InvestigationResult:
    """The baseline's answer in the agent's result format, so one scorer handles both."""
    started = time.monotonic()
    tools = _Recorder(registry)
    diagnosis = BASELINES[name](context, tools)
    return InvestigationResult(
        status="diagnosed",
        diagnosis=diagnosis,
        first_answer=diagnosis.model_dump(mode="json"),
        validation=ValidationReport(ok=True, retried=False),
        steps=[],
        returned_ids=sorted(tools.returned),
        tool_calls=tools.calls,
        model_calls=0,
        prompt_tokens=0,
        completion_tokens=0,
        wall_ms=round((time.monotonic() - started) * 1000, 1),
        model=name,
        think=False,
        step_mode=settings.step_mode,
    )
