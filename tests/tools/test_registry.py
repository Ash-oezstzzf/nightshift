"""The nine read-only tools: envelope, evidence IDs, no future data, caps, argument checks (C-29),
no truth leaks (C-21) and no write path (C-11)."""

from __future__ import annotations

import json
import time
from typing import Any

import pytest

from nightshift import contracts as c
from nightshift.sim import SimError, Simulator
from nightshift.tools import ToolError, ToolRegistry
from nightshift.tools.args import MAX_QUERY_CHARS
from tests.sim.factories import (
    CALLS,
    SCENARIO_DESCRIPTION,
    SCENARIO_TITLE,
    dump_all,
    kitchen_sink_scenario,
)

TICK_KEYS = ("tick", "started_tick", "ended_tick", "start_tick", "end_tick", "first_tick", "last_tick", "as_of_tick")


@pytest.fixture
def sim() -> Simulator:
    return Simulator.from_scenario(kitchen_sink_scenario())


@pytest.fixture
def reg(sim: Simulator) -> ToolRegistry:
    return ToolRegistry(sim)


def all_results(reg: ToolRegistry) -> list[tuple[str, dict[str, Any]]]:
    return [(name, reg.call(name, args)) for name, args in CALLS]


def walk(value: Any) -> list[tuple[str, Any]]:
    """Every (key, value) pair at any depth."""
    out: list[tuple[str, Any]] = []
    if isinstance(value, dict):
        for k, v in value.items():
            out.append((k, v))
            out.extend(walk(v))
    elif isinstance(value, list):
        for v in value:
            out.extend(walk(v))
    return out


def strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in strings(v)] + [k for k in value if isinstance(k, str)]
    if isinstance(value, list):
        return [s for v in value for s in strings(v)]
    return []


# --- specs and envelope ---------------------------------------------------------------------------


def test_specs_are_the_nine_read_only_tools(reg: ToolRegistry) -> None:
    specs = reg.specs()
    assert [s.name for s in specs] == list(c.READ_ONLY_TOOLS)
    for spec in specs:
        assert spec.description and spec.input_schema["type"] == "object"
        assert spec.input_schema["additionalProperties"] is False
    schemas = {s.name: s.input_schema for s in specs}
    assert schemas["query_metrics"]["required"] == ["service"]
    assert schemas["search_logs"]["properties"]["query"]["maxLength"] == MAX_QUERY_CHARS
    assert schemas["search_logs"]["properties"]["limit"]["maximum"] == 20
    assert schemas["get_traces"]["properties"]["status"]["enum"] == ["error", "ok"]


def test_every_tool_returns_the_envelope(reg: ToolRegistry, sim: Simulator) -> None:
    for name, result in all_results(reg):
        assert result["tool"] == name
        assert result["as_of_tick"] == sim.tick
        assert isinstance(result["items"], list) and isinstance(result["truncated"], bool)
        assert result["note"] is None or isinstance(result["note"], str)
        assert json.loads(json.dumps(result)) == result
    logs = reg.call("search_logs", {})
    assert {"patterns", "total"} <= set(logs)


def test_evidence_ids_are_valid_for_every_tool(reg: ToolRegistry) -> None:
    for name, result in all_results(reg):
        assert result["items"], name
        for item in result["items"]:
            assert c.is_evidence_id(item["id"]), (name, item["id"])
        for key, value in walk(result):
            if key in ("id", "example_id"):
                assert c.is_evidence_id(value), (name, value)
        assert c.collect_evidence_ids(result), name


def test_evidence_kinds_cover_the_spec(reg: ToolRegistry) -> None:
    kinds = {c.evidence_kind(i) for _, r in all_results(reg) for i in c.collect_evidence_ids(r)}
    assert {
        "service",
        "dep",
        "alert",
        "metric",
        "log",
        "trace",
        "deploy",
        "flag",
        "config",
        "runbook",
        "incident",
    } <= kinds


# --- no future data -------------------------------------------------------------------------------


def test_no_data_after_now() -> None:
    sim = Simulator.from_scenario(kitchen_sink_scenario())
    sim.inject_fault(c.FaultSpec(type="crash_loop", target="cart", start_tick=70))
    future = sim.clone()
    future.advance(30)
    reg = ToolRegistry(sim)
    text = dump_all(reg)
    for key, value in walk(json.loads(text)):
        if key in TICK_KEYS and value is not None:
            assert value <= 60, (key, value)
        if key == "points":
            assert all(t <= 60 for t, _ in value)
    assert "change:deploy:cart:" not in text
    assert "change:deploy:cart:" in dump_all(ToolRegistry(future))
    assert dump_all(reg) == text  # the clone moving on did not touch the original


def test_query_metrics_points_and_change_tick(reg: ToolRegistry) -> None:
    result = reg.call("query_metrics", {"service": "checkout", "metric": "error_rate", "window": 30})
    (item,) = result["items"]
    assert item["id"] == "metric:checkout:error_rate:t31-60"
    assert (item["start_tick"], item["end_tick"]) == (31, 60)
    assert len(item["points"]) == 16
    assert item["points"][0][0] == 31 and item["points"][-1][0] == 60
    assert item["change_tick"] == 45
    assert item["current"] == item["points"][-1][1]
    assert item["min"] <= item["baseline"] <= item["max"]
    assert item["unit"] == "ratio"
    everything = reg.call("query_metrics", {"service": "orders-queue"})
    assert [i["metric"] for i in everything["items"]] == ["rps", "queue_depth"]


def test_query_metrics_early_window_is_clipped() -> None:
    sim = Simulator(seed=1)
    sim.advance(4)
    (item,) = ToolRegistry(sim).call("query_metrics", {"service": "web", "metric": "p99_ms"})["items"]
    assert (item["start_tick"], item["end_tick"]) == (0, 4)
    assert [p[0] for p in item["points"]] == [0, 1, 2, 3, 4]
    assert item["change_tick"] is None


def test_numbers_are_rounded(reg: ToolRegistry) -> None:
    items = reg.call("query_metrics", {"service": "checkout"})["items"]
    for item in items:
        digits = 3 if item["metric"] in ("error_rate", "pool_util") else 1
        for _, value in item["points"]:
            assert round(value, digits) == value


# --- caps -----------------------------------------------------------------------------------------


def test_strings_and_lists_are_capped(reg: ToolRegistry) -> None:
    for name, result in all_results(reg):
        limit = 600 if name == "search_runbooks" else 300
        assert all(len(s) <= limit for s in strings(result["items"])), name
    assert len(reg.call("search_logs", {"limit": 20, "window": 120})["items"]) == 20
    big = reg.call("search_logs", {"limit": 20, "window": 120})
    assert big["truncated"] is True and big["total"] > 20 and len(big["patterns"]) <= 8
    assert len(reg.call("get_traces", {"limit": 10, "window": 120})["items"]) == 10
    assert len(reg.call("search_runbooks", {"query": "service errors latency", "limit": 5})["items"]) <= 5


def test_change_list_is_capped_at_twenty() -> None:
    sim = Simulator(seed=1)
    for i in range(25):
        sim.advance(1)
        sim.apply_action(c.ProposedFix(action="scale_service", target="cart", params={"replicas": 3 + i % 2}))
    result = ToolRegistry(sim).call("list_changes", {"window": 120})
    assert len(result["items"]) == 20 and result["truncated"] is True
    assert result["items"][0]["tick"] == 25  # newest first


# --- argument checks (C-29) -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "args", "message"),
    [
        ("delete_everything", {}, "unknown tool 'delete_everything'; tools: list_services"),
        ("search_logs", {"regex": "x"}, "unknown argument(s) for search_logs: regex"),
        ("query_metrics", {"service": "checkout-api"}, "unknown service 'checkout-api'; known: web, api-gateway"),
        ("query_metrics", {}, "query_metrics needs service"),
        ("query_metrics", {"service": "orders-queue", "metric": "error_rate"}, "its metrics: rps, queue_depth"),
        ("query_metrics", {"service": "checkout", "metric": "cpu"}, "unknown metric 'cpu'"),
        ("query_metrics", {"service": "payment-provider"}, "unknown service"),
        ("search_logs", {"service": "payment-provider"}, "unknown service"),
        ("get_traces", {"service": "checkout", "window": 0}, "window must be 1 to 120, got 0"),
        ("get_traces", {"window": 121}, "window must be 1 to 120"),
        ("search_logs", {"window": True}, "whole number"),
        ("search_logs", {"window": "30"}, "whole number"),
        ("search_logs", {"window": 2.5}, "whole number"),
        ("search_logs", {"limit": 21}, "limit must be 1 to 20"),
        ("get_traces", {"limit": 11}, "limit must be 1 to 10"),
        ("search_runbooks", {"query": "x", "limit": 6}, "limit must be 1 to 5"),
        ("search_logs", {"level": "DEBUG"}, "unknown level 'DEBUG'; known: ERROR, WARN, INFO"),
        ("get_traces", {"status": "failed"}, "unknown status 'failed'"),
        ("search_logs", {"query": "x" * (MAX_QUERY_CHARS + 1)}, "too long (201 characters); use at most 200"),
        ("search_logs", {"query": 5}, "query must be a string"),
        ("search_runbooks", {}, "search_runbooks needs query"),
        ("search_runbooks", {"query": "   "}, "must not be empty"),
        ("search_past_incidents", {"query": " ".join(["w"] * 13)}, "too many words"),
        ("get_alerts", {"include_resolved": "yes"}, "true or false"),
    ],
)
def test_bad_arguments_raise_actionable_tool_errors(
    reg: ToolRegistry, name: str, args: dict[str, Any], message: str
) -> None:
    with pytest.raises(ToolError) as info:
        reg.call(name, args)
    assert message in str(info.value)
    assert isinstance(info.value, ValueError)
    assert len(str(info.value)) < 300


def test_payment_provider_gets_a_hint_where_it_is_allowed(reg: ToolRegistry) -> None:
    from nightshift.tools import telemetry

    with pytest.raises(ToolError, match="look at payments instead"):
        telemetry.need_service_with_metrics("payment-provider")
    traces = reg.call("get_traces", {"service": "payment-provider", "window": 30})
    assert all(any(s["service"] == "payment-provider" for s in t["spans"]) for t in traces["items"])
    deps = reg.call("get_dependencies", {"service": "payment-provider"})
    assert [d["id"] for d in deps["items"]] == ["dep:payments->payment-provider"]


def test_arguments_must_be_an_object_and_none_means_default(reg: ToolRegistry) -> None:
    with pytest.raises(ToolError, match="JSON object"):
        reg.call("list_services", ["x"])  # type: ignore[arg-type]
    assert reg.call("list_services", None)["items"]
    assert reg.call("search_logs", {"service": None, "limit": None}) == reg.call("search_logs", {})
    with pytest.raises(ToolError, match="unknown tool"):
        reg.call(123, {})  # type: ignore[arg-type]


def test_enums_are_normalised_and_whole_floats_accepted(reg: ToolRegistry) -> None:
    a = reg.call("search_logs", {"service": " Checkout ", "level": "error", "window": 10.0})
    b = reg.call("search_logs", {"service": "checkout", "level": "ERROR", "window": 10})
    assert a == b


def test_c29_query_is_plain_text_not_a_regex(reg: ToolRegistry) -> None:
    started = time.perf_counter()
    for query in ("(a+)+$", ".*", "[", "\\d+", "^unhandled", "(x|y)*z"):
        result = reg.call("search_logs", {"query": query, "window": 120})
        assert result["items"] == [] and result["total"] == 0
    assert time.perf_counter() - started < 5
    hits = reg.call("search_logs", {"query": "TRACEBACK release", "service": "checkout"})
    assert hits["total"] > 0
    assert all("traceback" in i["message"].lower() and "release" in i["message"].lower() for i in hits["items"])
    none = reg.call("search_logs", {"query": "traceback zebra", "service": "checkout"})
    assert none["total"] == 0 and none["note"]


def test_c29_query_whitespace_and_control_characters_are_dropped(reg: ToolRegistry) -> None:
    a = reg.call("search_logs", {"query": "slow\x00  query\n\t", "window": 120})
    b = reg.call("search_logs", {"query": "slow query", "window": 120})
    assert a == b


# --- search_logs, traces, changes, alerts ---------------------------------------------------------


def test_search_logs_newest_first_with_patterns(reg: ToolRegistry) -> None:
    result = reg.call("search_logs", {"service": "checkout", "level": "ERROR", "limit": 20})
    ticks = [i["tick"] for i in result["items"]]
    assert ticks == sorted(ticks, reverse=True)
    top = result["patterns"][0]
    assert top["level"] == "ERROR" and "unhandled exception" in top["template"]
    assert top["services"] == ["checkout"] and top["first_tick"] == 45 and top["last_tick"] == 60
    assert top["example_id"].startswith("log:checkout:t60:")
    counts = [p["count"] for p in result["patterns"]]
    assert counts == sorted(counts, reverse=True)
    assert result["total"] == sum(p["count"] for p in result["patterns"]) or len(result["patterns"]) == 8


def test_traces_filters_and_slowest_service() -> None:
    sim = Simulator(seed=4)
    sim.inject_fault(c.FaultSpec(type="provider_timeout", target="payment-provider", start_tick=5))
    sim.advance(30)
    reg = ToolRegistry(sim)
    result = reg.call("get_traces", {"service": "payments", "status": "error", "window": 20, "limit": 10})
    assert result["items"]
    for t in result["items"]:
        assert t["status"] == "error" and any(s["service"] == "payments" for s in t["spans"])
        assert t["slowest_service"] == "payment-provider"
        assert t["error"] == "payment provider timeout after 5000ms (op=charge)"
    oks = reg.call("get_traces", {"status": "ok", "window": 5})
    assert all(t["status"] == "ok" for t in oks["items"])
    quiet = ToolRegistry(Simulator(seed=4)).call("get_traces", {"status": "error"})
    assert quiet["items"] == [] and quiet["note"]


def test_list_changes_and_alerts(reg: ToolRegistry) -> None:
    changes = reg.call("list_changes", {"window": 120})
    ticks = [i["tick"] for i in changes["items"]]
    assert ticks == sorted(ticks, reverse=True)
    only_cart = reg.call("list_changes", {"window": 120, "service": "cart"})
    assert [i["id"] for i in only_cart["items"]] == ["change:config:cart:cache_ttl_s:t40"]
    alerts = reg.call("get_alerts", {})
    assert [a["id"] for a in alerts["items"]] == ["alert:checkout:error_rate_high:t47"]
    assert alerts["items"][0]["value"] == round(alerts["items"][0]["value"], 3)
    quiet = ToolRegistry(Simulator(seed=1)).call("get_alerts", {})
    assert quiet["items"] == [] and quiet["note"] == "no alerts firing now"


def test_list_services_and_dependencies(reg: ToolRegistry) -> None:
    services = reg.call("list_services", {})["items"]
    assert [s["name"] for s in services] == list(c.SERVICES)
    status = {s["name"]: s["status"] for s in services}
    assert status["checkout"] == "degraded"
    deps = reg.call("get_dependencies", {"service": "checkout"})["items"]
    assert {d["id"] for d in deps} == {
        "dep:api-gateway->checkout",
        "dep:checkout->cart",
        "dep:checkout->payments",
        "dep:checkout->postgres",
        "dep:checkout->orders-queue",
    }
    assert len(reg.call("get_dependencies", {})["items"]) == sum(len(d.depends_on) for d in c.SERVICE_DEFS.values())


# --- C-21 and C-11 --------------------------------------------------------------------------------

TELEMETRY_TOOLS = set(c.READ_ONLY_TOOLS) - {"search_past_incidents", "search_runbooks"}
FORBIDDEN_EVERYWHERE = (
    SCENARIO_TITLE,
    SCENARIO_DESCRIPTION,
    "s99-kitchen-sink",
    "relevant_evidence",
    "root_causes",
    "accept_services",
    '"goal"',
    '"truth"',
    '"faults"',
    '"injections"',
    "leak_per_tick",
    "timeout_rate",
    "slowdown",
    "multiplier",
)


def test_c21_truth_and_fault_internals_never_leak(sim: Simulator) -> None:
    reg = ToolRegistry(sim)
    extra = [("search_logs", {"service": svc, "window": 120, "limit": 20}) for svc in c.SERVICES] + [
        ("get_traces", {"window": 120, "limit": 10, "status": status}) for status in ("error", "ok")
    ]
    text = dump_all(reg, CALLS + extra)
    for needle in FORBIDDEN_EVERYWHERE:
        assert needle not in text, needle
    goal = kitchen_sink_scenario().injections[0].goal.model_dump_json()
    assert goal not in text
    telemetry = json.dumps([reg.call(n, a) for n, a in CALLS + extra if n in TELEMETRY_TOOLS])
    for name in (*c.FAULT_TYPES, *c.NOISE_TYPES):
        assert name not in telemetry, name


def test_c11_tools_never_change_the_shop(sim: Simulator) -> None:
    before = sim.state(spark_window=120).model_dump()
    alerts = sim.alerts(include_resolved=True)
    reg = ToolRegistry(sim)
    for _ in range(2):
        all_results(reg)
    assert sim.state(spark_window=120).model_dump() == before
    assert sim.alerts(include_resolved=True) == alerts
    for forbidden in ("apply_action", "inject_fault", "advance", "execute"):
        assert not hasattr(reg, forbidden)


def test_sim_errors_become_tool_errors(sim: Simulator, monkeypatch: pytest.MonkeyPatch) -> None:
    reg = ToolRegistry(sim)

    def broken(*args: object, **kwargs: object) -> list[float]:
        raise SimError("series unavailable")

    monkeypatch.setattr(sim, "series", broken)
    with pytest.raises(ToolError, match="series unavailable"):
        reg.call("query_metrics", {"service": "checkout"})
    assert reg.sim is sim
