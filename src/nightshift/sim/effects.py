"""What a fault, a blip or an action does to one node during one tick.

Faults never write metrics directly. They add up `Effect`s (extra errors, latency multipliers,
floors, pool use, restarts) plus `Signal`s, which the log and trace renderers turn into the fault's
recognisable lines. Keeping the two apart means metrics, logs and traces always agree with each
other, and the signals stay inside the simulator: tools only ever see rendered text.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Signal:
    """Something a renderer should show for a node at a tick (internal; never returned by tools)."""

    kind: str
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class Effect:
    err: float = 0.0  # extra error rate caused here (0-1)
    lat_mult: float = 1.0  # latency multiplier for this node's own work
    floors: dict[str, float] = field(default_factory=dict)  # minimum p50/p95/p99 (e.g. a timeout)
    rps_mult: float = 1.0
    pool_add: float = 0.0
    pool_min: float = 0.0  # pool use cannot be lower than this (a leak)
    restarts: int = 0
    signals: list[Signal] = field(default_factory=list)

    def add_err(self, value: float) -> None:
        """Independent failure causes combine as 1 - product of the success rates."""
        value = min(1.0, max(0.0, value))
        self.err = 1.0 - (1.0 - self.err) * (1.0 - value)

    def floor(self, metric: str, value: float) -> None:
        self.floors[metric] = max(self.floors.get(metric, 0.0), value)

    def signal(self, kind: str, **data: Any) -> None:
        self.signals.append(Signal(kind, data))


@dataclass
class World:
    """The mutable facts about the shop that faults and actions read and change."""

    seed: int
    versions: dict[str, str]
    version_history: dict[str, list[str]]
    flags: dict[str, bool]
    replicas: dict[str, int]
    replicas_t0: dict[str, int]
    queue_depth: float = 8.0
    blips: dict[int, list[str]] = field(default_factory=dict)  # tick -> services restarted the tick before
