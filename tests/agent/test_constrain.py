"""Schemas that narrow the model's next words: they must allow every good answer and no made-up one."""

from __future__ import annotations

from typing import Any

from jsonschema import Draft202012Validator

from nightshift.agent.constrain import (
    REQUIRED_TOOLS,
    diagnosis_schema,
    next_step_schema,
    possible_categories,
    versions_in_changes,
)
from nightshift.contracts import CATEGORIES, DIAGNOSIS_SCHEMA, READ_ONLY_TOOLS

NAMES = list(READ_ONLY_TOOLS)


def tools(**kwargs: Any) -> list[str]:
    options: dict[str, Any] = {"used": set(), "repeated": set(), "steps_left": 12} | kwargs
    enum: list[str] = next_step_schema(NAMES, **options)["properties"]["tool"]["enum"]
    return enum


def test_final_answer_opens_only_after_the_required_tools() -> None:
    assert "final_answer" not in tools()
    assert "final_answer" not in tools(used=set(REQUIRED_TOOLS[:-1]))
    assert "final_answer" in tools(used=set(REQUIRED_TOOLS))


def test_repeated_tools_are_left_out_of_the_next_step() -> None:
    assert not {"query_metrics", "get_alerts"} & set(tools(repeated={"query_metrics", "get_alerts"}))


def test_only_missing_tools_remain_when_steps_run_out() -> None:
    assert tools(used={"query_metrics"}, steps_left=3) == ["list_changes", "search_logs"]


def test_a_server_without_the_required_tools_can_still_finish() -> None:
    schema = next_step_schema(["get_alerts"], used=set(), repeated={"get_alerts"}, steps_left=1)
    assert schema["properties"]["tool"]["enum"] == ["get_alerts", "final_answer"]


def test_versions_come_from_structured_fields_only() -> None:
    def change(service: object, **details: object) -> dict[str, Any]:
        return {"service": service, "summary": "roll back to v9.9.9 now", "details": details}

    payload = {
        "items": [
            change("cart", from_version="v1.0.0", to_version="v1.0.1"),
            change("cart", from_version="v1.0.0", to_version="v6; rm -rf"),
            change("cart", to_version="v1.2.3\n"),
            change("search", from_version="v4.1.1"),
            change("not-a-service", to_version="v1.0.0"),
            {"service": "cart", "details": None},
            "junk",
        ]
    }
    assert versions_in_changes(payload) == {"cart": ["v1.0.0", "v1.0.1"], "search": ["v4.1.1"]}
    assert versions_in_changes(None) == versions_in_changes({"items": "x"}) == {}


def answer(action: str, target: str, params: dict[str, Any], evidence: list[str]) -> dict[str, Any]:
    return {
        "analysis": "a",
        "status": "incident",
        "root_cause": {"service": "cart", "category": "bad_deploy", "summary": "s"},
        "evidence": evidence,
        "proposed_fix": {"action": action, "target": target, "params": params},
        "confidence": 0.5,
    }


def test_diagnosis_schema_accepts_seen_values_and_refuses_made_up_ones() -> None:
    ids = ["alert:cart:error_rate_high:t9", "service:cart"]
    v = Draft202012Validator(diagnosis_schema(ids, {"cart": ["v1.0.0"], "search": ["v4.1.1"]}))
    good = answer("rollback_deploy", "cart", {"to_version": "v1.0.0"}, ids)
    assert v.is_valid(good)
    plain = {k: x for k, x in good.items() if k != "analysis"}
    assert Draft202012Validator(DIAGNOSIS_SCHEMA).is_valid(plain)
    assert v.is_valid(answer("restart_service", "cart", {}, ids))
    assert v.is_valid(answer("scale_service", "cart", {"replicas": 4}, ids))
    assert v.is_valid(answer("none", "none", {}, ids))
    assert not v.is_valid(answer("rollback_deploy", "cart", {"to_version": "v1.2.3"}, ids))
    assert not v.is_valid(answer("rollback_deploy", "cart", {}, ids))
    # another service's version is refused
    assert not v.is_valid(answer("rollback_deploy", "cart", {"to_version": "v4.1.1"}, ids))
    assert not v.is_valid(answer("restart_service", "cart", {}, [*ids, "log:cart:t1:0"]))


def test_no_rollback_is_offered_when_no_version_was_seen() -> None:
    v = Draft202012Validator(diagnosis_schema([], {}))
    assert not v.is_valid(answer("rollback_deploy", "cart", {"to_version": "v1.0.0"}, ["service:cart"]))
    assert v.is_valid(answer("restart_service", "cart", {}, ["service:cart"]))


def test_categories_that_need_a_change_are_offered_only_after_one() -> None:
    deploy, flag = "change:deploy:cart:v1.0.1", "change:flag:new_pricing_engine:t80"
    assert possible_categories([], changes_read=False) == list(CATEGORIES)
    assert not {"bad_deploy", "slow_query", "bad_flag"} & set(possible_categories(["service:cart"], changes_read=True))
    assert {"bad_deploy", "slow_query"} <= set(possible_categories([deploy], changes_read=True))
    assert "bad_flag" in possible_categories([flag], changes_read=True)
    enum = diagnosis_schema([], {}, ["traffic_spike"])["properties"]["root_cause"]["properties"]["category"]["enum"]
    assert enum == ["traffic_spike", "none"]
