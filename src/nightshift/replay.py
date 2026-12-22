"""Recording investigations as replay JSON for the web app's Replay mode (SPEC section 11).

Why it runs the real flow: a replay must show what the system really does, so a recording goes
through the same `IncidentManager` the API uses (in-process MCP, the real investigator, checker,
executor, verification and postmortem), with only the approval click automated: the recorder approves
the proposal it was shown, quoting its hash, as `by: "replay-recorder"`, `role: "approver"`. The
shop, audit log and incident live in a throwaway directory for the run.

Replay files hold synthetic telemetry, events and evidence only: no sessions, secrets, keys or real
names. File names come from a checked replay ID (`^[a-z0-9-]{1,64}$`), never from free text (C-19).
"""

from __future__ import annotations

import asyncio
import json
import re
import tempfile
from datetime import date
from pathlib import Path
from typing import Any

from nightshift.api.incidents import Actor, IncidentManager
from nightshift.api.shop import Shop
from nightshift.config import Settings
from nightshift.contracts import ChatModel, Event, Scenario, is_evidence_id
from nightshift.mcp_server import build_mcp_server
from nightshift.security.audit import AuditLog
from nightshift.security.errors import ApiError
from nightshift.sim import Simulator

REPLAY_FORMAT = "nightshift-replay/1"
RECORDER = "replay-recorder"
RECORDER_NOTE = "Recorded run: the replay recorder approved the proposed fix."
REPLAY_ID_RE = re.compile(r"^[a-z0-9-]{1,64}\Z")
MAX_EVIDENCE = 500


class ReplayError(RuntimeError):
    """A replay could not be recorded (the message is safe to print)."""


def replay_id_for(scenario: Scenario) -> str:
    """`s01-bad-deploy-checkout` -> `bad-deploy-checkout`."""
    rid = re.sub(r"^s\d{2}-", "", scenario.id)
    if not REPLAY_ID_RE.fullmatch(rid):
        raise ReplayError("the scenario ID does not make a valid replay ID")
    return rid


def collect_evidence(events: list[Event]) -> dict[str, dict[str, Any]]:
    """Every item a tool returned in this run, keyed by its evidence ID, exactly as returned. A log
    line known only as the example of a pattern maps to that pattern item, since it can be cited too."""
    found: dict[str, dict[str, Any]] = {}
    examples: dict[str, dict[str, Any]] = {}

    def walk(value: Any) -> None:
        if len(found) >= MAX_EVIDENCE:
            return
        if isinstance(value, dict):
            eid = value.get("id")
            if is_evidence_id(eid) and isinstance(eid, str):
                found.setdefault(eid, value)
            example = value.get("example_id")
            if is_evidence_id(example) and isinstance(example, str):
                examples.setdefault(example, value)
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    for event in events:
        if event.type == "step.finished":
            walk(event.data.get("result"))
    return {**examples, **found}


async def record_replay(
    scenario: Scenario,
    model: ChatModel,
    settings: Settings,
    *,
    replay_id: str | None = None,
    recorded_at: str | None = None,
    timeout_s: float | None = None,
) -> dict[str, Any]:
    """Run one scenario through the API flow and return the replay document."""
    rid = replay_id if replay_id is not None else replay_id_for(scenario)
    if not REPLAY_ID_RE.fullmatch(rid):
        raise ReplayError("replay IDs are 1-64 characters of a-z, 0-9 and -")
    limit = timeout_s if timeout_s is not None else float(settings.max_wall_s * 2 + 300)
    actor = Actor(RECORDER, "approver")
    with tempfile.TemporaryDirectory(prefix="nightshift-replay-") as tmp:
        shop = Shop(settings, Simulator.from_scenario(scenario))
        manager = IncidentManager(
            settings, shop, model, build_mcp_server(shop.registry), AuditLog(Path(tmp) / "a.jsonl")
        )
        manager.attach_loop()
        state_before = shop.sim.state()
        note = scenario.trigger.note if scenario.trigger.kind == "report" else None
        try:
            async with asyncio.timeout(limit):
                incident_id = await manager.start_investigation(actor, alert_id=None, note=note)
                if manager.task is not None:
                    await manager.task
                inc = manager.require(incident_id)
                if inc.record.status == "awaiting_approval" and inc.record.proposal_sha256 is not None:
                    await manager.decide(
                        incident_id,
                        decision="approved",
                        sha256=inc.record.proposal_sha256,
                        note=RECORDER_NOTE,
                        actor=actor,
                    )
                    if manager.task is not None:
                        await manager.task
        except ApiError as exc:
            raise ReplayError(f"the scenario could not be investigated: {exc.message}") from None
        except TimeoutError:
            manager.begin_shutdown()
            raise ReplayError("the recording took too long") from None
        finally:
            await manager.shutdown()
        inc = manager.require(incident_id)
        state_after = shop.sim.state() if inc.record.action is not None else None
    record = inc.record
    investigation = record.investigation
    return {
        "format": REPLAY_FORMAT,
        "id": rid,
        "title": scenario.title,
        "description": scenario.description,
        "recorded_at": recorded_at or date.today().isoformat(),
        "model": model.name,
        "think": settings.think,
        "step_mode": investigation.step_mode if investigation is not None else settings.step_mode,
        "scenario_id": scenario.id,
        "outcome": record.status,
        "state_before": state_before.model_dump(mode="json"),
        "state_after": state_after.model_dump(mode="json") if state_after is not None else None,
        "events": [e.model_dump(mode="json") for e in inc.events],
        "evidence": collect_evidence(inc.events),
    }


def index_entry(replay: dict[str, Any]) -> dict[str, Any]:
    keys = ("id", "title", "description", "model", "think", "recorded_at", "outcome")
    return {k: replay[k] for k in keys}


def write_replay(replay: dict[str, Any], out_dir: Path) -> Path:
    """Write `{id}.json` and add or replace its entry in `index.json` (other entries, including the
    UI team's samples, are kept)."""
    rid = replay.get("id")
    if not isinstance(rid, str) or not REPLAY_ID_RE.fullmatch(rid):
        raise ReplayError("the replay has no valid ID")
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{rid}.json"
    path.write_text(json.dumps(replay, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    index_path = out_dir / "index.json"
    entries: list[dict[str, Any]] = []
    if index_path.is_file():
        try:
            loaded = json.loads(index_path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise ReplayError("index.json is not valid JSON; fix or remove it first") from exc
        if not isinstance(loaded, list):
            raise ReplayError("index.json must hold a list")
        entries = [e for e in loaded if isinstance(e, dict) and e.get("id") != rid]
    entries.append(index_entry(replay))
    entries.sort(key=lambda e: str(e.get("id", "")))
    index_path.write_text(json.dumps(entries, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


__all__ = [
    "RECORDER",
    "REPLAY_FORMAT",
    "ReplayError",
    "collect_evidence",
    "index_entry",
    "record_replay",
    "replay_id_for",
    "write_replay",
]
