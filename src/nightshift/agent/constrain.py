"""Narrows what the model can say next, using JSON schemas built during the run.

Why: a 4B model repeats calls, answers before it has looked at changes or logs, and invents evidence
IDs and version numbers. Ollama turns a schema into a grammar, so what the schema leaves out cannot be
generated. This guides the model but is not the safety check: the checker (C-27) and the executor (C-28)
still validate every answer on their own, and "native" step mode does not use these schemas.
Everything offered here comes from this run's tool results or fixed lists, never from scenario labels.
"""

from __future__ import annotations

import copy
from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import Any

from nightshift.contracts import (
    CATEGORIES,
    DIAGNOSIS_SCHEMA,
    FINAL_ANSWER_TOOL,
    FLAGS,
    MAX_REPLICAS,
    SERVICES,
    VERSION_RE,
    evidence_kind,
    step_schema,
)

# An answer needs a look at each of these: how it behaves, what changed, and what it logs.
REQUIRED_TOOLS: tuple[str, ...] = ("query_metrics", "list_changes", "search_logs")
MAX_ID_CHOICES = 150
ANALYSIS_KEY = "analysis"  # free text the model writes before deciding; removed before the answer is checked


def next_step_schema(
    tool_names: Sequence[str], *, used: Collection[str], repeated: Collection[str], steps_left: int
) -> dict[str, Any]:
    """The step schema, narrowed. `final_answer` is offered only once the required tools were used. Tools
    whose calls were repeated since something new was learned are left out. When few steps are left,
    only the missing required tools remain."""
    missing = [t for t in REQUIRED_TOOLS if t in tool_names and t not in used]
    if missing and steps_left <= len(missing) + 1:
        allowed = missing
    else:
        allowed = [t for t in tool_names if t not in repeated] or list(tool_names)
    schema = step_schema(allowed)
    schema["properties"]["tool"]["enum"] = allowed if missing else [*allowed, FINAL_ANSWER_TOOL]
    return schema


def versions_in_changes(payload: object) -> dict[str, list[str]]:
    """Versions named per service in a `list_changes` result. Only structured fields are read, never
    free text."""
    items = payload.get("items") if isinstance(payload, dict) else None
    found: dict[str, list[str]] = {}
    for item in items if isinstance(items, list) else []:
        details = item.get("details") if isinstance(item, dict) else None
        if not isinstance(details, dict) or item.get("service") not in SERVICES:
            continue
        for key in ("from_version", "to_version"):
            value = details.get(key)
            if isinstance(value, str) and VERSION_RE.fullmatch(value) and not value.endswith("\n"):
                known = found.setdefault(item["service"], [])
                if value not in known:
                    known.append(value)
    return found


def _fix(action: str, targets: Iterable[str], params: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": [action]},
            "target": {"type": "string", "enum": list(targets)},
            "params": {
                "type": "object",
                "properties": params,
                "required": list(params),
                "additionalProperties": False,
            },
        },
        "required": ["action", "target", "params"],
        "additionalProperties": False,
    }


def possible_categories(evidence_ids: Iterable[str], changes_read: bool) -> list[str]:
    """Categories that fit the changes this run saw: `bad_deploy` and `slow_query` mean a new version, and
    `bad_flag` a flag change, so without one they cannot be the cause. All, if the changes are unknown."""
    if not changes_read:
        return list(CATEGORIES)
    kinds = {evidence_kind(i) for i in evidence_ids}
    needs = {"bad_deploy": "deploy", "slow_query": "deploy", "bad_flag": "flag"}
    return [c for c in CATEGORIES if c not in needs or needs[c] in kinds]


def diagnosis_schema(
    evidence_ids: Sequence[str], versions: Mapping[str, Sequence[str]], categories: Sequence[str] = CATEGORIES
) -> dict[str, Any]:
    """`DIAGNOSIS_SCHEMA` with evidence limited to returned IDs and each fix tied to its own parameters.
    A rollback is offered only for services whose versions the run saw, and only to those versions."""
    schema = copy.deepcopy(DIAGNOSIS_SCHEMA)
    # Properties are generated in this order: a short analysis first, so the category follows from it.
    schema["properties"] = {ANALYSIS_KEY: {"type": "string", "maxLength": 600}, **schema["properties"]}
    schema["required"] = [ANALYSIS_KEY, *schema["required"]]
    ids = list(evidence_ids)[:MAX_ID_CHOICES]
    if ids:
        schema["properties"]["evidence"]["items"] = {"type": "string", "enum": ids}
        schema["properties"]["evidence"]["minItems"] = min(2, len(ids))
    schema["properties"]["root_cause"]["properties"]["category"]["enum"] = [*categories, "none"]
    fixes = [
        _fix("restart_service", SERVICES, {}),
        _fix("set_flag", SERVICES, {"flag": {"type": "string", "enum": list(FLAGS)}, "value": {"type": "boolean"}}),
        _fix("scale_service", SERVICES, {"replicas": {"type": "integer", "minimum": 1, "maximum": MAX_REPLICAS}}),
        _fix("none", ["none"], {}),
    ]
    rollbacks = [
        _fix("rollback_deploy", [service], {"to_version": {"type": "string", "enum": list(seen)}})
        for service, seen in versions.items()
        if seen
    ]
    schema["properties"]["proposed_fix"] = {"anyOf": [*rollbacks, *fixes]}
    return schema


__all__ = [
    "ANALYSIS_KEY",
    "MAX_ID_CHOICES",
    "REQUIRED_TOOLS",
    "diagnosis_schema",
    "next_step_schema",
    "possible_categories",
    "versions_in_changes",
]
