"""C-27 / T-44 / T-52: the diagnosis checker, rule by rule. Answers are parsed as JSON only."""

from __future__ import annotations

import json
from typing import Any

import pytest

from nightshift.agent.checker import check_diagnosis, check_fix
from tests.agent.conftest import ALERT_ID, DEPLOY_ID, diagnosis

RETURNED = {ALERT_ID, DEPLOY_ID, "log:checkout:t95:0"}


def check(answer: dict[str, Any] | str, **kw: Any) -> Any:
    return check_diagnosis(answer, returned_ids=RETURNED, **kw)


def fix(action: str, target: str, **params: Any) -> dict[str, Any]:
    return {"action": action, "target": target, "params": params}


def test_c27_valid_incident_passes() -> None:
    result = check(diagnosis())
    assert result.ok and not result.errors and result.diagnosis is not None
    assert result.diagnosis.root_cause.service == "checkout"


def test_c27_accepts_a_json_string_and_a_code_fence() -> None:
    assert check(json.dumps(diagnosis())).ok
    assert check("```json\n" + json.dumps(diagnosis()) + "\n```").ok


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("not json", "not valid JSON"),
        ("[1, 2]", "must be one JSON object"),
        ("{" + " " * 200_000 + "}", "too long"),
    ],
)
def test_c27_t52_unparseable_answers(raw: str, message: str) -> None:
    result = check(raw)
    assert not result.ok and message in result.errors[0] and result.diagnosis is None


def test_c27_schema_errors_are_short_sentences() -> None:
    answer = diagnosis(confidence=3, status="maybe")
    answer["root_cause"]["category"] = "gremlins"
    answer["extra"] = 1
    result = check(answer)
    assert not result.ok
    assert all(len(e) <= 200 for e in result.errors)
    joined = " ".join(result.errors)
    assert "status:" in joined and "root_cause.category:" in joined and "confidence" in joined
    assert "Additional properties are not allowed" in joined


def test_c27_evidence_must_have_been_returned() -> None:
    result = check(diagnosis([DEPLOY_ID, "log:checkout:t95:9", "not-an-id", 7]))  # type: ignore[list-item]
    assert not result.ok
    assert result.invalid_evidence == ["log:checkout:t95:9", "not-an-id", "7"]
    assert any("were not returned by any tool" in e for e in result.errors)


def test_c27_incident_needs_two_distinct_valid_ids() -> None:
    result = check(diagnosis([ALERT_ID, ALERT_ID]))
    assert not result.ok and "at least 2 valid evidence IDs" in " ".join(result.errors)


def test_c27_repeated_ids_are_dropped_from_a_valid_answer() -> None:
    result = check(diagnosis([ALERT_ID, DEPLOY_ID, ALERT_ID]))
    assert result.ok and result.diagnosis is not None and result.diagnosis.evidence == [ALERT_ID, DEPLOY_ID]


def no_incident(**overrides: Any) -> dict[str, Any]:
    answer: dict[str, Any] = {
        "status": "no_incident",
        "root_cause": {"service": "none", "category": "none", "summary": "a brief blip that cleared"},
        "evidence": [ALERT_ID],
        "proposed_fix": fix("none", "none"),
        "confidence": 0.6,
    }
    answer.update(overrides)
    return answer


def test_c27_no_incident_rules() -> None:
    assert check(no_incident()).ok
    result = check(no_incident(proposed_fix=fix("restart_service", "checkout")))
    assert not result.ok and "no_incident answer needs proposed_fix.action none" in " ".join(result.errors)
    result = check(no_incident(evidence=["trace:t1:1"]))
    assert "at least 1 valid evidence ID" in " ".join(result.errors)


def test_c27_incident_needs_service_and_category() -> None:
    answer = diagnosis()
    answer["root_cause"] = {"service": "none", "category": "none", "summary": "x"}
    joined = " ".join(check(answer).errors)
    assert "root_cause.service other than none" in joined and "root_cause.category other than none" in joined


def test_c27_none_action_and_none_target_go_together() -> None:
    errors = check(diagnosis(proposed_fix=fix("none", "checkout"))).errors
    assert "Action none needs target none" in " ".join(errors)
    errors = check(diagnosis(proposed_fix=fix("restart_service", "none"))).errors
    assert "Action none needs target none" in " ".join(errors)
    assert check_fix(fix("none", "none", replicas=2)) == ["Action none takes no params."]


def test_c27_external_provider_is_never_a_fix_target() -> None:
    errors = check_fix(fix("restart_service", "payment-provider"))
    assert errors == ["proposed_fix.target must be one of our 12 services (never the external payment provider)."]
    answer = diagnosis(proposed_fix=fix("restart_service", "payment-provider"))
    answer["root_cause"]["service"] = "payment-provider"  # blaming the provider is fine; fixing it is not
    assert not check(answer).ok


@pytest.mark.parametrize(
    ("proposed", "expected"),
    [
        (fix("rollback_deploy", "checkout", to_version="v2.3.0"), []),
        (fix("rollback_deploy", "checkout"), ["rollback_deploy needs params.to_version like v1.2.3"]),
        (fix("rollback_deploy", "checkout", to_version="2.3.0"), ["rollback_deploy needs params.to_version"]),
        (
            fix("rollback_deploy", "checkout", to_version="v2.3.0", replicas=3),
            ["rollback_deploy takes only to_version."],
        ),
        (fix("restart_service", "redis"), []),
        (fix("restart_service", "redis", replicas=2), ["restart_service takes no params."]),
        (fix("set_flag", "payments", flag="payment_provider_fallback", value=True), []),
        (fix("set_flag", "payments", flag="payment_provider_fallback", value="true"), ["set_flag needs params.value"]),
        (fix("set_flag", "payments", flag="dark_mode", value=True), ["set_flag needs params.flag, one of"]),
        (fix("set_flag", "checkout", flag="new_pricing_engine", value=False), ["Flag new_pricing_engine belongs to"]),
        (fix("set_flag", "catalog", flag="new_pricing_engine", value=False, x=1), ["set_flag takes only flag"]),
        (fix("scale_service", "search", replicas=6), []),
        (fix("scale_service", "search", replicas=21), ["scale_service needs params.replicas"]),
        (fix("scale_service", "search", replicas=0), ["scale_service needs params.replicas"]),
        (fix("scale_service", "search", replicas=True), ["scale_service needs params.replicas"]),
        (fix("scale_service", "search", replicas=6, to_version="v1.0.0"), ["scale_service takes only replicas."]),
        (fix("delete_database", "postgres"), ["proposed_fix.action must be one of"]),
        ({"action": "restart_service", "target": "redis", "params": []}, ["proposed_fix.params must be an object."]),
    ],
)
def test_c27_c28_per_action_params(proposed: dict[str, Any], expected: list[str]) -> None:
    errors = check_fix(proposed)
    assert len(errors) == len(expected), errors
    for error, prefix in zip(errors, expected, strict=True):
        assert error.startswith(prefix), error


def test_c27_known_versions() -> None:
    known = {"checkout": {"v2.3.0", "v2.3.1"}}
    assert check(diagnosis(), known_versions=known).ok
    result = check(diagnosis(), known_versions={"checkout": {"v2.3.1"}})
    assert not result.ok and "checkout never ran v2.3.0" in result.errors[0]
    assert not check(diagnosis(), known_versions={}).ok


def test_c27_confidence_range() -> None:
    assert not check(diagnosis(confidence=-0.1)).ok
    assert not check(diagnosis(confidence=True)).ok
    assert check(diagnosis(confidence=1)).ok


def test_c27_errors_are_capped() -> None:
    answer = {"status": 1, "root_cause": 2, "evidence": 3, "proposed_fix": 4, "confidence": "x", "a": 1, "b": 2}
    result = check(answer)
    assert not result.ok and 1 <= len(result.errors) <= 10
