"""Labelled alerts from the simulator.

One example is what a pager shows when the first alert fires: the firing alerts and four warning or error
lines of the last ten minutes, from any service and in no order. Labels come from the simulator, not from
the text: the type of the fault, and how bad it gets when nobody acts.

Splits are made by (fault, service) pairs, so the tests hold services that a type was never seen on. A
cache outage and a provider timeout have one possible service; there the seeds differ.
"""

from __future__ import annotations

import random
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Literal

from evals.triage.wording import ALERT_LINES, reworded
from nightshift.contracts import FAULT_CATEGORY, FAULT_PARAMS, FAULT_TARGETS, Alert, LogLine, Scenario
from nightshift.sim import Simulator

Split = Literal["train", "dev", "test"]
CUSTOMER_FACING = ("web", "auth", "catalog", "search", "cart", "checkout")
LINES = 4
LOOK_BACK = 10
LATER = 20
CRITICAL_ERROR_RATE = 0.10
CRITICAL_BACKLOG = 1000
MAX_WAIT = 60
SEEDS: dict[Split, int] = {"train": 10_000_000, "dev": 20_000_000, "test": 30_000_000}


@dataclass(frozen=True)
class Example:
    split: Split
    fault: str
    service: str
    text: str
    reworded: str
    type: str
    severity: Literal["warning", "critical"]
    alert_severity: str  # what the alert rules say, a baseline


def pairs(split: Split) -> list[tuple[str, str]]:
    """Every third service of a fault is kept for the test."""
    out = []
    for n, (fault, targets) in enumerate(sorted(FAULT_TARGETS.items())):
        for i, target in enumerate(sorted(targets)):
            held_out = len(targets) > 1 and (i + n) % 3 == 0
            if len(targets) == 1 or held_out == (split == "test"):
                out.append((fault, target))
    return out


def _noise(r: random.Random, tick: int) -> list[dict[str, Any]]:
    services = ("web", "auth", "catalog", "search", "cart")
    some: list[dict[str, Any]] = [
        {"type": "noisy_warnings", "target": r.choice(services), "params": {"every": r.randint(1, 3)}},
        {"type": "brief_blip", "target": r.choice(services), "tick": tick - r.randint(0, 4)},
    ]
    return [n for n in some if r.random() < 0.5]


def _critical(sim: Simulator) -> bool:
    """After 20 more minutes: does a customer-facing service fail one request in ten, or do orders pile up?"""
    now = sim.tick
    failing = max(sum(sim.series(s, "error_rate", now - 4, now)) / 5 for s in CUSTOMER_FACING)
    return failing >= CRITICAL_ERROR_RATE or sim.series("orders-queue", "queue_depth", now, now)[0] >= CRITICAL_BACKLOG


def _text(alerts: list[str], lines: list[str]) -> str:
    return "alerts: " + "; ".join(alerts) + "\nlogs: " + "; ".join(lines)


def make(split: Split, fault: str, target: str, n: int) -> Example | None:
    """One example, or None when the fault is too small to fire an alert."""
    r = random.Random(f"{split}/{fault}/{target}/{n}")  # noqa: S311  # nosec B311 - test data, not a secret
    seed = SEEDS[split] + r.randrange(9_000_000)
    start = r.randint(15, 40)
    params: dict[str, Any] = {
        p.name: round(r.uniform(p.min or 0.0, p.max or 0.0), 3) for p in FAULT_PARAMS[fault] if p.type == "number"
    }
    scenario = {
        "id": "triage",
        "title": "Triage example",
        "description": "Made for the alert classifier.",
        "split": "dev",
        "seed": seed,
        "alert_tick": start,
        "trigger": {"kind": "alert"},
        "faults": [{"type": fault, "target": target, "start_tick": start, "params": params}],
        "noise": _noise(r, start),
        "truth": {"incident": False},
    }
    sim = Simulator.from_scenario(Scenario.model_validate(scenario))
    for _ in range(MAX_WAIT):
        if sim.alerts():
            break
        sim.advance(1)
    alerts: list[Alert] = sim.alerts()
    if not alerts:
        return None
    logs: list[LogLine] = [
        x for x in sim.logs(max(0, sim.tick - LOOK_BACK + 1), sim.tick) if x.level in ("WARN", "ERROR")
    ]
    lines = r.sample(logs, min(LINES, len(logs)))
    plain = _text([a.summary for a in alerts], [f"{x.service} {x.message}" for x in lines])
    other = _text(
        [ALERT_LINES[a.rule].format(node=a.service, value=a.value, threshold=a.threshold) for a in alerts],
        [f"{x.service} {reworded(x.template, x.message)}" for x in lines],
    )
    rule_severity = "critical" if any(a.severity == "critical" for a in alerts) else "warning"
    sim.advance(LATER)
    severity: Literal["warning", "critical"] = "critical" if _critical(sim) else "warning"
    return Example(split, fault, target, plain, other, FAULT_CATEGORY[fault], severity, rule_severity)


def examples(split: Split, per_fault: int) -> Iterator[Example]:
    """The same number of tries for every fault, spread over its services."""
    chosen = pairs(split)
    for fault in sorted(FAULT_TARGETS):
        targets = [t for f, t in chosen if f == fault]
        for n in range(per_fault):
            example = make(split, fault, targets[n % len(targets)], n)
            if example is not None:
                yield example
