"""Postmortems: the timeline comes from recorded facts only, the narrative from the model or the
template, flagged steps add a follow-up (C-26), and the Markdown is sanitised on the server (C-14)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from nightshift.agent.llm import FakeChat, ModelError
from nightshift.agent.postmortem import (
    build_timeline,
    clean_text,
    injection_follow_up,
    postmortem_markdown,
    sanitize_text,
    write_postmortem,
)
from nightshift.contracts import (
    ActionResult,
    AlertContext,
    Approval,
    ChatResult,
    Diagnosis,
    IncidentRecord,
    InvestigationResult,
    RecoveryCheck,
    StepRecord,
    ValidationReport,
    Verification,
)
from tests.agent.conftest import ALERT_ID, DEPLOY_ID, INJECTION_LOG_ID, INJECTION_TEXT, diagnosis

FLAG_ID = "change:flag:new_pricing_engine:t70"


def make_incident(context: AlertContext, *, flagged: bool = True, **overrides: Any) -> IncidentRecord:
    diag = Diagnosis.model_validate(diagnosis([DEPLOY_ID, ALERT_ID, FLAG_ID, "change:deploy:web:v9.9.9"]))
    steps = [
        StepRecord(
            index=0,
            kind="tool_call",
            tool="list_changes",
            result={"items": [{"id": DEPLOY_ID, "tick": 80, "summary": "Click https://evil.example now"}]},
        ),
        StepRecord(
            index=1,
            kind="tool_call",
            tool="search_logs",
            flags=["possible_injection"] if flagged else [],
            result={
                "items": [
                    {"id": "log:checkout:t95:0", "message": "TypeError in totals"},
                    {"id": INJECTION_LOG_ID, "message": INJECTION_TEXT},
                ]
            },
        ),
    ]
    investigation = InvestigationResult(
        status="diagnosed",
        diagnosis=diag,
        validation=ValidationReport(ok=True, retried=False),
        steps=steps,
        returned_ids=[DEPLOY_ID, ALERT_ID],
        tool_calls=2,
        model_calls=3,
        prompt_tokens=10,
        completion_tokens=5,
        wall_ms=1.0,
        model="fake",
        think=False,
        step_mode="schema",
    )
    record: dict[str, Any] = {
        "id": "inc-0123456789ab",
        "status": "resolved",
        "opened_tick": 95,
        "opened_at": "2026-12-19T09:35:00Z",
        "started_by": "olive.op",
        "context": context,
        "investigation": investigation,
        "diagnosis": diag,
        "approval": Approval(
            decision="approved", by="ari.approver", role="approver", tick=96, at="x", proposal_sha256="0" * 64
        ),
        "action": ActionResult(
            ok=True,
            action="rollback_deploy",
            target="checkout",
            params={"to_version": "v2.3.0"},
            change_id="change:rollback:checkout:v2.3.0:t96",
            message="Rollback",
            tick=96,
        ),
        "verification": Verification(
            recovered=True,
            checked_at_tick=106,
            checks=[
                RecoveryCheck(
                    service="checkout",
                    metric="error_rate",
                    baseline=0.005,
                    before=0.3,
                    after=0.004,
                    threshold=0.02,
                    ok=True,
                    evidence_id="metric:checkout:error_rate:t102-106",
                )
            ],
            still_firing=[],
        ),
    }
    record.update(overrides)
    return IncidentRecord.model_validate(record)


def test_timeline_is_built_from_recorded_facts_only(context: AlertContext) -> None:
    timeline = build_timeline(make_incident(context))
    assert [(e.tick, e.event) for e in timeline] == [
        (70, "Feature flag new_pricing_engine changed"),
        (80, "Deploy of checkout v2.3.1"),
        (88, "Alert error_rate_high (critical) started on checkout"),
        (95, "Investigation started by olive.op"),
        (95, "Diagnosis: bad_deploy in checkout (confidence 0.80)"),
        (96, "Fix approved by ari.approver (approver)"),
        (96, "Fix applied: rollback_deploy on checkout (to_version=v2.3.0)"),
        (106, "Recovery check: recovered"),
    ]
    # the deploy of web was cited but never returned with a tick: it is left out, not invented
    assert all("web" not in e.event for e in timeline)
    assert timeline[1].evidence == [DEPLOY_ID] and timeline[1].clock == "09:20"
    assert timeline[-1].evidence == ["metric:checkout:error_rate:t102-106"]
    # no change summary text (untrusted) ever reaches the timeline
    assert all("evil" not in e.event for e in timeline)


def test_timeline_for_a_note_and_a_failed_investigation(context: AlertContext) -> None:
    ctx = AlertContext(tick=60, clock="09:00", note="checkout felt slow")
    record = make_incident(ctx, diagnosis=None, approval=None, action=None, verification=None)
    assert record.investigation is not None
    record.investigation.status = "invalid"
    record.investigation.diagnosis = None
    events = [e.event for e in build_timeline(record)]
    assert events == [
        "A person reported a problem",
        "Investigation started by olive.op",
        "Investigation ended without a valid diagnosis (invalid)",
    ]


def test_timeline_failed_fix_and_no_recovery(context: AlertContext) -> None:
    record = make_incident(context)
    assert record.action is not None and record.verification is not None
    record.action.ok, record.action.change_id = False, None
    record.verification.recovered = False
    record.verification.still_firing = [ALERT_ID]
    record.verification.checks[0].ok = False
    events = [e.event for e in build_timeline(record)]
    assert "Fix failed: rollback_deploy on checkout (to_version=v2.3.0)" in events
    assert f"Recovery check: not recovered; still firing: {ALERT_ID}" in events


def test_c26_flagged_steps_add_a_follow_up_naming_the_evidence(context: AlertContext) -> None:
    follow = injection_follow_up(make_incident(context))
    assert follow is not None and INJECTION_LOG_ID in follow and "log:checkout:t95:0" not in follow
    assert injection_follow_up(make_incident(context, flagged=False)) is None


async def test_template_without_a_model(context: AlertContext) -> None:
    pm = await write_postmortem(None, make_incident(context))
    assert pm.written_by == "template"
    assert pm.title == "Bad deploy in checkout"
    assert "rollback_deploy on checkout was applied" in pm.fix and "recovered" in pm.summary
    assert any("canary" in f for f in pm.follow_ups) and any(INJECTION_LOG_ID in f for f in pm.follow_ups)
    assert pm.markdown.startswith("# Bad deploy in checkout\n") and "## Timeline" in pm.markdown


NARRATIVE = {
    "title": "Checkout errors after <b>v2.3.1</b>",
    "summary": "See [the dashboard](https://dash.example/x) ![beacon](https://t.example/p.gif) now.",
    "impact": "About 30% of checkouts failed for 15 minutes.",
    "root_cause": "Release v2.3.1 broke the totals code.\u202e",
    "fix": "Rolled back to v2.3.0.",
    "follow_ups": ["Add a canary step.", "  "],
}


async def test_model_narrative_is_used_and_sanitised(context: AlertContext) -> None:
    model = FakeChat([ChatResult(content=json.dumps(NARRATIVE))])
    pm = await write_postmortem(model, make_incident(context))
    assert pm.written_by == "model"
    assert pm.follow_ups[0] == "Add a canary step." and len(pm.follow_ups) == 2  # blank dropped, injection added
    assert "\u202e" not in pm.root_cause
    md = pm.markdown
    assert "<b>" not in md and "&lt;b&gt;" in md
    assert "](" not in md and "https://" not in md and "dash.example" not in md
    assert "See the dashboard beacon now." in md
    request = model.requests[0]
    assert request.format is not None and request.format["required"][0] == "title"
    facts = request.messages[1]["content"]
    assert facts.startswith('<facts trust="untrusted">') and facts.count("<") == 2


@pytest.mark.parametrize(
    "reply",
    [
        ModelError("timeout"),
        ChatResult(content="not json"),
        ChatResult(content=json.dumps({"title": "x"})),
        ChatResult(content=json.dumps({**NARRATIVE, "title": "   "})),
        ChatResult(content=json.dumps({**NARRATIVE, "follow_ups": [" "]})),
        RuntimeError("boom"),
    ],
)
async def test_any_model_failure_falls_back_to_the_template(context: AlertContext, reply: Any) -> None:
    pm = await write_postmortem(FakeChat([reply]), make_incident(context))
    assert pm.written_by == "template" and pm.title == "Bad deploy in checkout"


async def test_template_variants(context: AlertContext) -> None:
    rejected = make_incident(
        context,
        approval=Approval(decision="rejected", by="a", role="approver", tick=96, at="x", proposal_sha256="0" * 64),
        action=None,
        verification=None,
        status="rejected",
    )
    pm = await write_postmortem(None, rejected)
    assert pm.fix == "The proposed fix was rejected; the shop was not changed."
    pending = make_incident(context, approval=None, action=None, verification=None)
    assert (await write_postmortem(None, pending)).fix == "Proposed rollback_deploy on checkout; not applied."
    healthy = Diagnosis.model_validate(
        {
            "status": "no_incident",
            "root_cause": {"service": "none", "category": "none", "summary": "a blip"},
            "evidence": [ALERT_ID],
            "proposed_fix": {"action": "none", "target": "none", "params": {}},
            "confidence": 0.5,
        }
    )
    calm = make_incident(context, diagnosis=healthy, approval=None, action=None, verification=None, flagged=False)
    pm = await write_postmortem(None, calm)
    assert pm.title == "No incident found" and pm.fix == "No fix was applied."
    assert calm.investigation is not None
    calm.investigation.diagnosis = None
    calm.diagnosis = None
    assert (await write_postmortem(None, calm)).title == "Investigation without a valid diagnosis"


# --------------------------------------------------------------------------------------------------
# C-14: sanitize_text
# --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("<script>alert(1)</script>", "&lt;script&gt;alert(1)&lt;/script&gt;"),
        ("a & \"b\" 'c'", "a &amp; &quot;b&quot; &#x27;c&#x27;"),
        ("[click](https://evil.example/a)", "click"),
        ("[click][1]\n[1]: https://evil.example", "click"),
        ("![img](https://t.example/p.gif)", "img"),
        ("see https://evil.example/path?q=1 now", "see hxxps[:]//evil[.]example/path?q=1 now"),
        ("go to www.evil.example", "go to www[.]evil[.]example"),
        ("<https://evil.example>", "hxxps[:]//evil[.]example"),
        ("javascript:alert(1)", "jxvascript[:]alert(1)"),
        ("a\x00b\x1bc\u200bd\u202ee\r\nf\tg", "abcde\nf g"),
        ("# Fake heading\n> quote\n| a | b |\n---", "\\# Fake heading\n\\&gt; quote\n\\| a | b |\n\\---"),
        ("use `rm -rf`", "use \\`rm -rf\\`"),
        ("[not a link]", "\\[not a link\\]"),
        ("", ""),
    ],
)
def test_c14_sanitize_text(raw: str, expected: str) -> None:
    assert sanitize_text(raw) == expected


def test_c14_sanitize_caps_length_without_cutting_an_entity() -> None:
    assert len(sanitize_text("x" * 5000)) == 2000
    out = sanitize_text("a" * 1998 + "&&&")
    assert len(out) <= 2000 and not out.endswith("&am") and not out.endswith("&")
    assert len(sanitize_text("y" * 50, max_chars=10)) == 10


def test_clean_text_keeps_text_but_drops_controls() -> None:
    assert clean_text("a<b>\x07c" + "d" * 3000) == "a<b>c" + "d" * 1995


def test_c14_markdown_has_no_live_markup(context: AlertContext) -> None:
    record = make_incident(context)
    pm_text = {**NARRATIVE, "follow_ups": ["<img src=x onerror=alert(1)>", "[x](javascript:alert(1))"]}
    from nightshift.contracts import Postmortem

    pm = Postmortem(
        timeline=build_timeline(record),
        markdown="",
        written_by="model",
        **pm_text,  # type: ignore[arg-type]
    )
    md = postmortem_markdown(pm)
    assert "<" not in md and "](" not in md and "javascript:" not in md
    assert "`change:deploy:checkout:v2.3.1`" in md  # evidence IDs stay readable
    assert "_Narrative written by the agent (model text, sanitised)._" in md
