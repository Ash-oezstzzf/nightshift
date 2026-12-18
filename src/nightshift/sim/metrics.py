"""Turn one tick's effects into metric values for every node.

Nodes are evaluated callees first, so a caller sees part of each callee's extra errors and latency,
weighted by how much of its traffic touches that callee. Noise is drawn from a per-node, per-tick
RNG after the model values are fixed, so it never changes what propagates.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from nightshift import contracts as c
from nightshift.sim.effects import Effect, Signal, World
from nightshift.sim.rng import rng
from nightshift.sim.topology import (
    BASELINES,
    ERROR_BUBBLE,
    EVAL_ORDER,
    LATENCY_BUBBLE,
    QUEUE_DRAIN_PER_TICK,
    QUEUE_INFLOW_PER_TICK,
    TOUCH,
    callees,
    daily_factor,
    edge_kind,
)

PERCENTILE_SHARE = {"p50_ms": 0.4, "p95_ms": 0.8, "p99_ms": 1.0}


@dataclass
class Frame:
    """Everything the renderers need about one tick. Internal to the simulator."""

    tick: int
    metrics: dict[str, dict[str, float]]
    own_err: dict[str, float]  # error caused at the node itself (without its baseline)
    upstream_err: dict[str, dict[str, float]]  # caller -> callee -> error share seen from that callee
    signals: dict[str, list[Signal]]
    versions: dict[str, str]
    planted: list[tuple[str, str, str]] = field(default_factory=list)  # (channel, target, text)


def _clip(value: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return min(hi, max(lo, value))


def compute_frame(tick: int, world: World, fx: dict[str, Effect]) -> Frame:
    err_total: dict[str, float] = {}
    p99_extra: dict[str, float] = {}
    upstream: dict[str, dict[str, float]] = {}
    metrics: dict[str, dict[str, float]] = {}
    day = daily_factor(tick)
    for node in EVAL_ORDER:
        if node in c.EXTERNAL_NODES:
            continue
        e = fx[node]
        b = BASELINES[node]
        dep_err = 0.0
        lat_extra = 0.0
        upstream[node] = {}
        for callee in callees(node):
            if callee in c.EXTERNAL_NODES:
                continue
            kind = edge_kind(node, callee)
            share = TOUCH[(node, callee)] * ERROR_BUBBLE[kind] * err_total.get(callee, 0.0)
            dep_err += share
            if share > 0:
                upstream[node][callee] = share
            lat_extra += TOUCH[(node, callee)] * LATENCY_BUBBLE[kind] * p99_extra.get(callee, 0.0)
        total = 1.0 - (1.0 - e.err) * (1.0 - _clip(dep_err))
        err_total[node] = total
        r = rng(world.seed, tick, node, "metrics")
        values: dict[str, float] = {}
        values["rps"] = max(0.0, b.rps * day * e.rps_mult * (1.0 + 0.03 * r.gauss(0.0, 1.0)))
        if node == "orders-queue":
            values["queue_depth"] = _queue(world, tick, fx)
            metrics[node] = values
            p99_extra[node] = 0.0
            continue
        base_err = b.error_rate * max(0.0, 1.0 + 0.3 * r.gauss(0.0, 1.0))
        values["error_rate"] = _clip(1.0 - (1.0 - base_err) * (1.0 - total))
        lat_noise = 1.0 + 0.05 * r.gauss(0.0, 1.0)
        model_p99 = b.p99_ms * e.lat_mult + lat_extra
        for pct, share in PERCENTILE_SHARE.items():
            base_pct: float = getattr(b, pct)
            model = base_pct * (1.0 + (e.lat_mult - 1.0) * share) + lat_extra * share
            value = model * lat_noise
            floor = e.floors.get(pct)
            if floor is not None:
                value = max(value, floor * (0.985 + 0.015 * r.random()))
            values[pct] = value
        values["p95_ms"] = min(values["p95_ms"], values["p99_ms"])
        values["p50_ms"] = min(values["p50_ms"], values["p95_ms"])
        p99_extra[node] = max(0.0, max(model_p99, e.floors.get("p99_ms", 0.0)) - b.p99_ms)
        if "pool_util" in c.metrics_for(node):
            pool = b.pool_util * (1.0 + 0.05 * r.gauss(0.0, 1.0)) + e.pool_add
            values["pool_util"] = _clip(max(pool, e.pool_min))
        values["restarts"] = float(e.restarts)
        metrics[node] = {m: values[m] for m in c.metrics_for(node)}
    return Frame(
        tick=tick,
        metrics=metrics,
        own_err={n: fx[n].err for n in fx},
        upstream_err=upstream,
        signals={n: list(fx[n].signals) for n in fx},
        versions=dict(world.versions),
    )


def _queue(world: World, tick: int, fx: dict[str, Effect]) -> float:
    """Queue depth carries over between ticks: it grows while the worker cannot keep up."""
    worker = fx["orders-worker"]
    throughput = worker.rps_mult * (1.0 - worker.err)
    inflow = QUEUE_INFLOW_PER_TICK * daily_factor(tick) * (1.0 - fx["checkout"].err)
    floor = BASELINES["orders-queue"].queue_depth + rng(world.seed, tick, "orders-queue", "depth").uniform(-3.0, 3.0)
    world.queue_depth = max(floor, world.queue_depth + inflow - QUEUE_DRAIN_PER_TICK * min(1.0, throughput))
    return world.queue_depth
