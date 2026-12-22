"""Score floors (`evals/floors.json`): the CI eval fails when a score falls below them.

Fails closed: a floor for a measure that has no value, an unknown measure, or a run that covers none of
the floors' splits is a failure, never a silent pass.
"""

from __future__ import annotations

from pathlib import Path
from typing import get_args

from pydantic import BaseModel, ConfigDict, Field, model_validator

from evals.metrics import Metrics, Share, SplitReport
from evals.scenarios import SplitChoice

FLOORS_PATH = Path(__file__).resolve().parent / "floors.json"


class FloorsError(ValueError):
    """The floors file cannot be used (the message is safe to print)."""


class Bounds(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min: dict[str, float] = Field(default_factory=dict)
    max: dict[str, float] = Field(default_factory=dict)


class Floors(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str
    placeholder: bool  # true until the lead sets floors from a measured full run
    splits: dict[str, Bounds] = Field(min_length=1)

    @model_validator(mode="after")
    def _known_names(self) -> Floors:
        for split, bounds in self.splits.items():
            if split not in get_args(SplitChoice):
                raise ValueError(f"unknown split {split}")
            for name in (*bounds.min, *bounds.max):
                if name not in Metrics.model_fields or name == "scenarios":
                    raise ValueError(f"unknown measure {name}")
        return self


def load_floors(path: Path = FLOORS_PATH) -> Floors:
    try:
        return Floors.model_validate_json(path.read_bytes())
    except OSError:
        raise FloorsError(f"{path.name} cannot be read") from None
    except ValueError as exc:
        raise FloorsError(f"{path.name} is not a valid floors file") from exc


def _value(metrics: Metrics, name: str) -> float | None:
    value: object = getattr(metrics, name)
    if isinstance(value, Share):
        return value.value
    return float(value) if isinstance(value, int | float) else None


def check_floors(floors: Floors, splits: dict[str, SplitReport], covered: set[str]) -> list[str]:
    """Failures in words; empty means every floor holds. `covered` names the splits that ran in full."""
    checked = [s for s in floors.splits if s in covered and s in splits]
    if not checked:
        return [f"no floor applies: floors exist for {', '.join(floors.splits)}, and none of these ran in full"]
    failures: list[str] = []
    for split in checked:
        bounds, metrics = floors.splits[split], splits[split].overall
        for name, low in bounds.min.items():
            value = _value(metrics, name)
            if value is None or value < low:
                failures.append(f"{split} {name}: {_shown(value)} is below the floor {low:g}")
        for name, high in bounds.max.items():
            value = _value(metrics, name)
            if value is None or value > high:
                failures.append(f"{split} {name}: {_shown(value)} is above the limit {high:g}")
    return failures


def _shown(value: float | None) -> str:
    return "not measured" if value is None else f"{value:g}"
