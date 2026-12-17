from __future__ import annotations

import jsonschema

from nightshift import contracts as c


def test_topology_is_consistent() -> None:
    assert len(c.SERVICES) == 12
    assert c.EXTERNAL_NODES == ("payment-provider",)
    for d in c.SERVICE_DEFS.values():
        for dep in d.depends_on:
            assert dep in c.SERVICE_DEFS, (d.name, dep)
        if d.deployable:
            assert c.VERSION_RE.match(d.version), d.name


def test_evidence_ids_round_trip() -> None:
    ids = [
        c.service_id("checkout"),
        c.dep_id("checkout", "payments"),
        c.alert_id("checkout", "error_rate_high", 88),
        c.metric_id("checkout", "error_rate", 66, 95),
        c.log_id("checkout", 95, 3),
        c.trace_id(95, 2),
        c.deploy_change_id("checkout", "v2.3.1"),
        c.rollback_change_id("checkout", "v2.3.0", 97),
        c.flag_change_id("new_pricing_engine", 80),
        c.config_change_id("search", "cache_ttl_s", 70),
        c.restart_change_id("redis", 99),
        c.scale_change_id("search", 99),
        c.runbook_id("redis-outage", "mitigation"),
        c.incident_id("pm-007"),
    ]
    for eid in ids:
        assert c.is_evidence_id(eid), eid
        assert c.evidence_kind(eid) is not None
    assert not c.is_evidence_id("log:checkout:t95")
    assert not c.is_evidence_id("made-up")
    assert c.evidence_service("change:flag:new_pricing_engine:t80") == "catalog"
    result = {"items": [{"id": "trace:t1:0", "x": {"example_id": "log:web:t1:0"}}, {"id": "nope"}]}
    assert c.collect_evidence_ids(result) == {"trace:t1:0", "log:web:t1:0"}


def test_schemas_are_valid_json_schema() -> None:
    jsonschema.Draft202012Validator.check_schema(c.DIAGNOSIS_SCHEMA)
    jsonschema.Draft202012Validator.check_schema(c.step_schema(list(c.READ_ONLY_TOOLS)))
    jsonschema.Draft202012Validator.check_schema(c.POSTMORTEM_NARRATIVE_SCHEMA)
    jsonschema.validate(
        {
            "status": "incident",
            "root_cause": {"service": "checkout", "category": "bad_deploy", "summary": "v2.3.1 fails"},
            "evidence": ["change:deploy:checkout:v2.3.1", "log:checkout:t95:3"],
            "proposed_fix": {"action": "rollback_deploy", "target": "checkout", "params": {"to_version": "v2.3.0"}},
            "confidence": 0.8,
        },
        c.DIAGNOSIS_SCHEMA,
    )


def test_fault_tables_cover_every_type() -> None:
    assert set(c.FAULT_CATEGORY) == set(c.FAULT_TYPES) == set(c.FAULT_TARGETS) == set(c.FAULT_PARAMS)
    assert set(c.FAULT_CATEGORY.values()) == set(c.CATEGORIES)
