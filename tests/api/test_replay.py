"""SPEC section 11: recording runs the real incident flow (here with a scripted model), the document has
the agreed shape and holds no secrets, and the script fails cleanly without a model server."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from nightshift.agent.llm import ModelStatus
from nightshift.config import Settings
from nightshift.contracts import Event, Scenario, SimState, Trigger, is_evidence_id
from nightshift.replay import (
    RECORDER,
    ReplayError,
    collect_evidence,
    record_replay,
    replay_id_for,
    write_replay,
)
from scripts import record_replays
from tests.api.conftest import ScriptedModel
from tests.sim.factories import kitchen_sink_scenario


@pytest.fixture
def scenario() -> Scenario:
    return kitchen_sink_scenario()


async def test_recording_has_the_agreed_shape(scenario: Scenario, tmp_path: Path) -> None:
    replay = await record_replay(scenario, ScriptedModel().chat_model(), Settings(), recorded_at="2026-01-02")
    assert replay["format"] == "nightshift-replay/1" and replay["id"] == "kitchen-sink"
    assert replay["recorded_at"] == "2026-01-02" and replay["step_mode"] == "schema"
    assert replay["outcome"] == "resolved" and replay["scenario_id"] == scenario.id
    before, after = SimState.model_validate(replay["state_before"]), SimState.model_validate(replay["state_after"])
    assert before.tick == scenario.alert_tick and after.tick == before.tick + Settings().verify_ticks
    events = [Event.model_validate(e) for e in replay["events"]]
    assert [e.seq for e in events] == list(range(len(events))) and events[-1].type == "incident.closed"
    approval = next(e.data for e in events if e.type == "approval.decided")
    requested = next(e.data for e in events if e.type == "approval.requested")
    assert approval["by"] == RECORDER and approval["role"] == "approver"
    assert approval["proposal_sha256"] == requested["proposal_sha256"]
    cited = next(e.data["diagnosis"]["evidence"] for e in events if e.type == "diagnosis.ready")
    assert cited and set(cited) <= set(replay["evidence"])
    assert all(is_evidence_id(k) for k in replay["evidence"])
    text = json.dumps(replay)
    for leak in ("truth", "csrf", "nsk_", str(tmp_path), "relevant_evidence"):
        assert leak not in text


async def test_run_without_a_fix_has_no_state_after(scenario: Scenario) -> None:
    reported = scenario.model_copy(update={"trigger": Trigger(kind="report", note="checkout felt slow")})
    replay = await record_replay(reported, ScriptedModel(mode="no_incident").chat_model(), Settings(), replay_id="calm")
    assert replay["id"] == "calm" and replay["outcome"] == "no_incident" and replay["state_after"] is None
    assert replay["events"][0]["data"]["context"]["note"] == "checkout felt slow"


async def test_recording_that_takes_too_long_stops(scenario: Scenario) -> None:
    model = ScriptedModel(gate=asyncio.Event())
    with pytest.raises(ReplayError, match="too long"):
        await record_replay(scenario, model.chat_model(), Settings(), timeout_s=0.3)


async def test_nothing_to_investigate_is_an_error(scenario: Scenario) -> None:
    healthy = scenario.model_copy(update={"faults": [], "noise": [], "injections": []})
    with pytest.raises(ReplayError, match="could not be investigated"):
        await record_replay(healthy, ScriptedModel().chat_model(), Settings())


@pytest.mark.parametrize("bad", ["../escape", "Upper", "", "a" * 65, "name\n"])
async def test_c19_replay_ids_are_checked(scenario: Scenario, tmp_path: Path, bad: str) -> None:
    with pytest.raises(ReplayError):
        await record_replay(scenario, ScriptedModel().chat_model(), Settings(), replay_id=bad)
    with pytest.raises(ReplayError):
        write_replay({"id": bad}, tmp_path / "out")
    assert not (tmp_path / "out").exists()  # noqa: ASYNC240 - a quick look in a test


def test_replay_id_for(scenario: Scenario) -> None:
    assert replay_id_for(scenario) == "kitchen-sink"
    with pytest.raises(ReplayError):
        replay_id_for(scenario.model_copy(update={"id": "s01-Bad Name"}))


def test_evidence_prefers_full_items_over_pattern_examples() -> None:
    line = {"id": "log:web:t1:0", "message": "x"}
    patterns = [{"template": "x", "example_id": "log:web:t1:0"}, {"template": "y", "example_id": "log:web:t2:0"}]
    result = {"items": [line], "patterns": patterns}
    events = [Event(type="step.finished", incident_id="inc-0", seq=0, at_ms=0, data={"result": result})]
    assert collect_evidence(events) == {"log:web:t1:0": line, "log:web:t2:0": patterns[1]}


def entry(rid: str, **extra: Any) -> dict[str, Any]:
    keys = ("title", "description", "model", "think", "recorded_at", "outcome")
    return {"id": rid, **dict.fromkeys(keys, "x"), "events": [], **extra}


def test_write_replay_keeps_other_index_entries(tmp_path: Path) -> None:
    (tmp_path / "index.json").write_text(json.dumps([{"id": "sample-one", "sample": True}]), encoding="utf-8")
    write_replay(entry("b-run"), tmp_path)
    path = write_replay(entry("b-run", title="again"), tmp_path)
    assert json.loads(path.read_text(encoding="utf-8"))["title"] == "again"
    index = json.loads((tmp_path / "index.json").read_text(encoding="utf-8"))
    assert [e["id"] for e in index] == ["b-run", "sample-one"]
    assert index[0]["title"] == "again" and "events" not in index[0] and index[1]["sample"] is True


@pytest.mark.parametrize("content", ["{broken", "{}"])
def test_write_replay_refuses_a_damaged_index(tmp_path: Path, content: str) -> None:
    (tmp_path / "index.json").write_text(content, encoding="utf-8")
    with pytest.raises(ReplayError):
        write_replay(entry("b-run"), tmp_path)
    assert (tmp_path / "index.json").read_text(encoding="utf-8") == content


def model_is(monkeypatch: pytest.MonkeyPatch, status: str) -> None:
    async def probe(settings: Settings) -> ModelStatus:
        return ModelStatus(model=settings.model, available=status == "ok", status=status)  # type: ignore[arg-type]

    monkeypatch.setattr(record_replays, "check_model", probe)


@pytest.mark.parametrize(("status", "words"), [("unreachable", "is unreachable"), ("missing", "does not have")])
def test_script_stops_without_a_model(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path, status: str, words: str
) -> None:
    model_is(monkeypatch, status)
    assert record_replays.main(["--scenarios", "s01-x", "--out", str(tmp_path)]) == 2
    assert words in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []


def test_script_records(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, scenarios_dir: Path, scenario: Scenario
) -> None:
    model_is(monkeypatch, "ok")
    monkeypatch.setattr(record_replays, "OllamaChat", lambda settings: ScriptedModel().chat_model())
    out = tmp_path / "replays"
    args = ["--scenarios", scenario.id, "--out", str(out), "--think", "on", "--step-mode", "schema"]
    assert record_replays.main(args) == 0
    assert json.loads((out / "kitchen-sink.json").read_text(encoding="utf-8"))["think"] is True
    assert record_replays.main(["--scenarios", " , ", "--out", str(out)]) == 2
    assert record_replays.main(["--scenarios", "s01-not-there", "--out", str(out)]) == 2


def test_script_reports_configuration_and_recording_errors(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, scenarios_dir: Path, scenario: Scenario
) -> None:
    model_is(monkeypatch, "ok")

    async def fail(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise ReplayError("nope")

    monkeypatch.setattr(record_replays, "record_replay", fail)
    assert record_replays.main(["--scenarios", scenario.id, "--out", str(tmp_path / "o")]) == 1
    monkeypatch.setenv("NIGHTSHIFT_ENV", "nonsense")
    assert record_replays.main(["--scenarios", scenario.id]) == 2
