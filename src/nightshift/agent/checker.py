"""Code checks on the model's diagnosis (C-27, LLM09, T-44, T-52).

Why in code: a small model can be confidently wrong or make up evidence. The answer is parsed as JSON
only (never evaluated), must match `DIAGNOSIS_SCHEMA`, may cite only evidence IDs that tools returned in
this investigation, and may propose only an allow-listed fix with well-formed parameters. Error
messages are short sentences a small model can act on in one corrective retry; they never echo long
model text back.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from jsonschema import Draft202012Validator  # type: ignore[import-untyped]  # no stubs installed
from pydantic import BaseModel, Field, ValidationError

from nightshift.agent.model_json import load_model_json
from nightshift.contracts import (
    DIAGNOSIS_SCHEMA,
    FIX_ACTIONS,
    FLAG_DEFS,
    MAX_REPLICAS,
    SERVICES,
    VERSION_RE,
    Diagnosis,
    ProposedFix,
    is_evidence_id,
)

MAX_ERRORS = 10
MAX_ERROR_CHARS = 200
MAX_RAW_CHARS = 100_000  # a longer answer is refused before parsing (bounded work)

_VALIDATOR = Draft202012Validator(DIAGNOSIS_SCHEMA)


class CheckResult(BaseModel):
    ok: bool
    errors: list[str] = Field(default_factory=list)
    invalid_evidence: list[str] = Field(default_factory=list)
    diagnosis: Diagnosis | None = None


def _short(text: str) -> str:
    return text if len(text) <= MAX_ERROR_CHARS else text[: MAX_ERROR_CHARS - 3] + "..."


def _strip_fences(text: str) -> str:
    """Accept an answer wrapped in a Markdown code fence; nothing else is tolerated."""
    s = text.strip()
    if s.startswith("```") and s.endswith("```") and len(s) >= 6:
        s = s[3:-3]
        if s.lower().startswith("json"):
            s = s[4:]
    return s.strip()


def _parse(raw: dict[str, Any] | str) -> tuple[dict[str, Any] | None, str | None]:
    if isinstance(raw, dict):
        return raw, None
    if len(raw) > MAX_RAW_CHARS:
        return None, "The answer is too long; reply with the JSON object only."
    try:
        value = load_model_json(_strip_fences(raw))
    except ValueError:
        return None, "The answer is not valid JSON; reply with one JSON object only."
    if not isinstance(value, dict):
        return None, "The answer must be one JSON object."
    return value, None


def _schema_errors(answer: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for err in sorted(_VALIDATOR.iter_errors(answer), key=lambda e: list(e.absolute_path)):
        path = ".".join(str(p) for p in err.absolute_path) or "answer"
        errors.append(_short(f"{path}: {err.message}."))
    return errors


def check_fix(fix: Mapping[str, Any], *, known_versions: Mapping[str, set[str]] | None = None) -> list[str]:
    """Rules for a proposed fix's action, target and params. Shared with the executor (C-28), which
    re-validates an approved fix with these exact rules."""
    errors: list[str] = []
    action = fix.get("action")
    target = fix.get("target")
    params = fix.get("params", {})
    if not isinstance(params, Mapping):
        return ["proposed_fix.params must be an object."]
    if action not in (*FIX_ACTIONS, "none"):
        return [_short(f"proposed_fix.action must be one of {', '.join((*FIX_ACTIONS, 'none'))}.")]
    if action == "none" or target == "none":
        if action != "none" or target != "none":
            errors.append("Action none needs target none, and target none needs action none.")
        if params:
            errors.append("Action none takes no params.")
        return errors
    if target not in SERVICES:
        return ["proposed_fix.target must be one of our 12 services (never the external payment provider)."]
    keys = set(params)
    if action == "rollback_deploy":
        version = params.get("to_version")
        if keys - {"to_version"}:
            errors.append("rollback_deploy takes only to_version.")
        if not isinstance(version, str) or not VERSION_RE.match(version):
            errors.append("rollback_deploy needs params.to_version like v1.2.3: the version before the bad deploy.")
        elif known_versions is not None and version not in known_versions.get(str(target), set()):
            errors.append(_short(f"{target} never ran {version}; use a version that appeared in list_changes."))
    elif action == "restart_service":
        if keys:
            errors.append("restart_service takes no params.")
    elif action == "set_flag":
        flag, value = params.get("flag"), params.get("value")
        if keys - {"flag", "value"}:
            errors.append("set_flag takes only flag and value.")
        if not isinstance(flag, str) or flag not in FLAG_DEFS:
            errors.append(_short(f"set_flag needs params.flag, one of {', '.join(FLAG_DEFS)}."))
        elif FLAG_DEFS[flag].service != target:
            errors.append(f"Flag {flag} belongs to {FLAG_DEFS[flag].service}; set the target to that service.")
        if not isinstance(value, bool):
            errors.append("set_flag needs params.value true or false.")
    else:  # scale_service
        replicas = params.get("replicas")
        if keys - {"replicas"}:
            errors.append("scale_service takes only replicas.")
        if isinstance(replicas, bool) or not isinstance(replicas, int) or not 1 <= replicas <= MAX_REPLICAS:
            errors.append(f"scale_service needs params.replicas, a whole number from 1 to {MAX_REPLICAS}.")
    return errors


def _evidence_errors(answer: dict[str, Any], returned_ids: set[str]) -> tuple[list[str], list[str]]:
    evidence = answer.get("evidence")
    if not isinstance(evidence, list):
        return [], []
    invalid: list[str] = []
    for item in evidence:
        text = item if isinstance(item, str) else json.dumps(item)[:100]
        if not (isinstance(item, str) and is_evidence_id(item) and item in returned_ids) and text not in invalid:
            invalid.append(text[:200])
    errors: list[str] = []
    if invalid:
        errors.append(
            _short(
                f"These evidence IDs were not returned by any tool: {', '.join(invalid[:5])}. "
                "Cite only IDs copied exactly from tool results."
            )
        )
    valid = {e for e in evidence if isinstance(e, str) and e in returned_ids and is_evidence_id(e)}
    status = answer.get("status")
    if status == "incident" and len(valid) < 2:
        errors.append("An incident needs at least 2 valid evidence IDs.")
    elif status == "no_incident" and len(valid) < 1:
        errors.append("A no_incident answer needs at least 1 valid evidence ID.")
    return errors, invalid


def _rule_errors(answer: dict[str, Any], known_versions: Mapping[str, set[str]] | None) -> list[str]:
    errors: list[str] = []
    status = answer.get("status")
    root = answer.get("root_cause")
    fix = answer.get("proposed_fix")
    if isinstance(root, dict) and status == "incident":
        if root.get("service") == "none":
            errors.append("An incident needs a root_cause.service other than none.")
        if root.get("category") == "none":
            errors.append("An incident needs a root_cause.category other than none.")
    if isinstance(fix, dict):
        if status == "no_incident" and fix.get("action") != "none":
            errors.append("A no_incident answer needs proposed_fix.action none.")
        errors.extend(check_fix(fix, known_versions=known_versions))
    confidence = answer.get("confidence")
    if isinstance(confidence, bool) or not isinstance(confidence, int | float) or not 0 <= confidence <= 1:
        errors.append("confidence must be a number from 0 to 1.")
    return errors


def check_diagnosis(
    raw: dict[str, Any] | str,
    *,
    returned_ids: set[str],
    known_versions: dict[str, set[str]] | None = None,
) -> CheckResult:
    """Validate a diagnosis per SPEC section 9. `ok` only when every rule passes."""
    answer, parse_error = _parse(raw)
    if answer is None:
        return CheckResult(ok=False, errors=[parse_error or "The answer could not be read."])
    errors = _schema_errors(answer)
    evidence_errors, invalid = _evidence_errors(answer, returned_ids)
    errors.extend(evidence_errors)
    for message in _rule_errors(answer, known_versions):
        if message not in errors:
            errors.append(message)
    errors = errors[:MAX_ERRORS]
    if errors:
        return CheckResult(ok=False, errors=errors, invalid_evidence=invalid)
    try:
        diagnosis = Diagnosis.model_validate(answer)
        ProposedFix.model_validate(answer["proposed_fix"])
    except ValidationError:
        return CheckResult(
            ok=False, errors=["The answer does not match the diagnosis format."], invalid_evidence=invalid
        )
    diagnosis.evidence = list(dict.fromkeys(diagnosis.evidence))  # keep order, drop repeats
    return CheckResult(ok=True, diagnosis=diagnosis)


__all__ = ["CheckResult", "check_diagnosis", "check_fix"]
