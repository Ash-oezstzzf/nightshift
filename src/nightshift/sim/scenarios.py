"""Load scenario files from the fixed `scenarios/` folder (SPEC section 13).

IDs are checked against a strict pattern before they become file names, so a request can never
choose a path (C-19). Code that owns a file elsewhere (tests, tools) passes a `pathlib.Path`.
"""

from __future__ import annotations

import re
from pathlib import Path

from nightshift import config
from nightshift.contracts import Scenario
from nightshift.sim.faults import SimError

SCENARIO_ID_RE = re.compile(r"^s\d{2}-[a-z0-9-]{1,60}\Z")
MAX_SCENARIO_BYTES = 256 * 1024


def _read(path: Path) -> Scenario:
    if not path.is_file():
        raise SimError("scenario file not found")
    if path.stat().st_size > MAX_SCENARIO_BYTES:
        raise SimError("scenario file is too large")
    try:
        return Scenario.model_validate_json(path.read_bytes())
    except ValueError as exc:
        raise SimError(f"scenario file {path.name} is not a valid scenario") from exc


def load_scenario(path_or_id: str | Path) -> Scenario:
    """A scenario by ID (from `scenarios/`) or, for trusted callers, by `Path`."""
    if isinstance(path_or_id, Path):
        return _read(path_or_id)
    if not isinstance(path_or_id, str) or not SCENARIO_ID_RE.match(path_or_id):
        raise SimError("scenario IDs look like s01-short-name")
    scenario = _read(config.SCENARIOS_DIR / f"{path_or_id}.json")
    if scenario.id != path_or_id:
        raise SimError(f"scenario file {path_or_id}.json has a different id inside")
    return scenario


def list_scenarios() -> list[Scenario]:
    """Every scenario in `scenarios/`, sorted by ID. Files with other names are ignored."""
    folder = config.SCENARIOS_DIR
    if not folder.is_dir():
        return []
    ids = sorted(p.stem for p in folder.glob("*.json") if SCENARIO_ID_RE.match(p.stem))
    return [load_scenario(i) for i in ids]
