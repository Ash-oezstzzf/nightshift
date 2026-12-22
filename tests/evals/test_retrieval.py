"""The retrieval comparison: its measures, its labels and the query made by code."""

from __future__ import annotations

from evals.retrieval.queries import alert_queries
from evals.retrieval.run import questions, recall_at, reciprocal_rank, unique
from nightshift.agent.recall import MAX_QUERY_CHARS, recall_query
from nightshift.config import Settings
from nightshift.sim.scenarios import list_scenarios
from nightshift.tools import args
from nightshift.tools.knowledge import load_past_incidents, load_runbooks


def test_measures() -> None:
    ranked = unique(["a", "b", "a", "c", "d"])
    assert ranked == ["a", "b", "c", "d"]
    assert recall_at(ranked, frozenset("bd"), 3) == 0.5
    assert recall_at(ranked, frozenset("abcd"), 1) == 1.0  # at most one can be in the first place
    assert reciprocal_rank(ranked, frozenset("c")) == 1 / 3
    assert reciprocal_rank(ranked, frozenset("x")) == 0.0


def test_labels_name_real_documents_and_splits_are_even() -> None:
    known = {b.runbook for b in load_runbooks()} | {p.slug for p in load_past_incidents()}
    rows = questions()
    assert all(names <= known for q in rows for names in q.relevant.values())
    assert [q.split for q in rows].count("dev") == [q.split for q in rows].count("heldout") == 24
    assert len({q.text for q in rows}) == len(rows)


def test_query_from_alerts_and_error_lines() -> None:
    alerts = [{"service": "cart", "rule": "latency_high"}, {"service": "cart", "rule": "latency_high"}]
    patterns = [{"level": "INFO", "template": "hello"}, {"level": "ERROR", "template": "pool full"}]
    assert recall_query(alerts, patterns) == "cart latency high. pool full"
    assert recall_query([], []) == ""
    assert MAX_QUERY_CHARS == args.MAX_QUERY_CHARS
    assert len(recall_query([], [{"level": "ERROR", "template": "x" * 999}])) == MAX_QUERY_CHARS


def test_scenario_queries_skip_healthy_runs() -> None:
    scenarios = list_scenarios()
    found = {s.id for s, _ in alert_queries(scenarios, Settings())}
    assert found and found <= {s.id for s in scenarios if s.truth.incident}
