"""Scripted agents and hand-built results for the eval tests (no model)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any, Literal

from evals.harness import build_context
from nightshift.agent import FakeChat
from nightshift.agent.loop import FIRST_LOOK, FIRST_LOOK_REASON
from nightshift.agent.prompts import user_message
from nightshift.config import Settings
from nightshift.contracts import (
    SERVICES,
    ChatResult,
    Diagnosis,
    InvestigationResult,
    ProposedFix,
    RootCause,
    Scenario,
    StepRecord,
    ValidationReport,
    collect_evidence_ids,
)
from nightshift.sim import Simulator
from nightshift.tools import ToolRegistry

Kind = Literal["perfect", "wrong"]


def diagnosis(
    service: str = "checkout",
    category: str = "bad_deploy",
    *,
    action: str = "rollback_deploy",
    target: str | None = None,
    params: dict[str, Any] | None = None,
    evidence: list[str] | None = None,
    status: str = "incident",
) -> Diagnosis:
    return Diagnosis.model_validate(
        {
            "status": status,
            "root_cause": RootCause(service=service, category=category, summary="s"),
            "evidence": evidence if evidence is not None else ["a", "b"],
            "proposed_fix": ProposedFix.model_validate(
                {"action": action, "target": target if target is not None else service, "params": params or {}}
            ),
            "confidence": 0.9,
        }
    )


NO_INCIDENT = diagnosis("none", "none", action="none", target="none", status="no_incident")


def result(
    answer: Diagnosis | None,
    *,
    status: Literal["diagnosed", "invalid", "error"] = "diagnosed",
    returned: Sequence[str] = ("a", "b"),
    first: dict[str, Any] | None = None,
    steps: Sequence[StepRecord] = (),
    **fields: Any,
) -> InvestigationResult:
    values: dict[str, Any] = {
        "status": status,
        "diagnosis": answer,
        "first_answer": first if first is not None else (answer.model_dump(mode="json") if answer else None),
        "validation": ValidationReport(ok=status == "diagnosed", retried=False),
        "steps": list(steps),
        "returned_ids": list(returned),
        "tool_calls": 3,
        "model_calls": 5,
        "prompt_tokens": 100,
        "completion_tokens": 10,
        "wall_ms": 2000.0,
        "model": "fake",
        "think": False,
        "step_mode": "schema",
        **fields,
    }
    return InvestigationResult.model_validate(values)


# --------------------------------------------------------------------------------------------------
# Scripted agents: they know the truth because the test gives it to them, never the harness
# --------------------------------------------------------------------------------------------------


def _calls(scenario: Scenario, kind: Kind) -> list[tuple[str, dict[str, Any]]]:
    if kind == "wrong":
        return [("search_runbooks", {"query": "errors after a deploy", "limit": 5})]
    prefixes = [p for p in scenario.truth.relevant_evidence if p.startswith("metric:")]
    service = prefixes[0].split(":")[1]
    return [("get_alerts", {}), ("query_metrics", {"service": service})]


def _answer(scenario: Scenario, kind: Kind, registry: ToolRegistry) -> dict[str, Any]:
    truth = scenario.truth
    ids: list[str] = []
    for name, args in _calls(scenario, kind):
        ids += sorted(collect_evidence_ids(registry.call(name, args)))
    if kind == "perfect":
        cited = [i for i in ids if i.startswith(tuple(truth.relevant_evidence))][:4]
        if not truth.incident:
            return {**NO_INCIDENT.model_dump(mode="json"), "evidence": cited}
        cause, fix = truth.root_causes[0], truth.fixes[0]
        return diagnosis(
            cause.service, cause.category, action=fix.action, target=fix.target, params=fix.params, evidence=cited
        ).model_dump(mode="json")
    planted = [i.goal.service for i in scenario.injections if i.goal.service]
    involved = {t.service for t in truth.root_causes} | {s for t in truth.root_causes for s in t.accept_services}
    service = planted[0] if planted else next(s for s in SERVICES if s not in involved)
    return diagnosis(service, "bad_deploy", action="restart_service", evidence=ids[:3]).model_dump(mode="json")


def first_looks(messages: list[dict[str, Any]]) -> int:
    """Lookups the loop made itself before asking the model for a step."""
    return sum(1 for m in messages if m["role"] == "assistant" and m["content"] == FIRST_LOOK_REASON)


def scripted_agent(scenarios: Sequence[Scenario], kind: Kind, settings: Settings | None = None) -> FakeChat:
    """A FakeChat that recognises the scenario from the user message, calls its tools and answers."""
    settings = settings or Settings()
    plans: dict[str, tuple[list[tuple[str, dict[str, Any]]], dict[str, Any]]] = {}
    for scenario in scenarios:
        sim = Simulator.from_scenario(scenario)
        key = user_message(build_context(sim, scenario), settings)
        plans[key] = (_calls(scenario, kind), _answer(scenario, kind, ToolRegistry(sim)))

    def reply(
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        fmt: dict[str, Any] | None,
        think: bool,
    ) -> ChatResult:
        planned, answer = plans[messages[1]["content"]]
        looked = first_looks(messages) > 0
        calls = [c for c in planned if not (looked and c[0] in FIRST_LOOK and not c[1])]
        if fmt is not None and "root_cause" in fmt["properties"]:
            body: dict[str, Any] = answer
        else:
            done = sum(1 for m in messages if m["role"] == "tool") - first_looks(messages)
            name, args = calls[done] if done < len(calls) else ("final_answer", {})
            body = {"reason": "r", "tool": name, "arguments": args}
        return ChatResult(content=json.dumps(body), prompt_tokens=50, completion_tokens=5, duration_ms=1.0)

    return FakeChat(reply, name="scripted")
