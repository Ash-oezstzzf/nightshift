"""Healthy reference numbers for the shop and the shape of its call graph.

The values are invented but consistent: callers are slower than what they call, the database and
cache carry the most requests, checkout is slow because it waits for the payment provider. Keeping
them in one table makes the fault maths in `faults.py` readable and lets `baseline()` answer from
the same source the simulator draws from.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from nightshift.contracts import SERVICE_DEFS, dependency_kind

MAX_TICK = 1440  # one simulated day; bounds memory and keeps every query cheap


@dataclass(frozen=True)
class Baseline:
    rps: float
    error_rate: float
    p50_ms: float
    p95_ms: float
    p99_ms: float
    pool_util: float = 0.0
    queue_depth: float = 0.0


BASELINES: dict[str, Baseline] = {
    "web": Baseline(rps=120.0, error_rate=0.003, p50_ms=45.0, p95_ms=120.0, p99_ms=220.0),
    "api-gateway": Baseline(rps=200.0, error_rate=0.002, p50_ms=30.0, p95_ms=90.0, p99_ms=180.0),
    "auth": Baseline(rps=30.0, error_rate=0.002, p50_ms=12.0, p95_ms=35.0, p99_ms=70.0, pool_util=0.30),
    "catalog": Baseline(rps=90.0, error_rate=0.002, p50_ms=18.0, p95_ms=50.0, p99_ms=100.0, pool_util=0.40),
    "search": Baseline(rps=40.0, error_rate=0.003, p50_ms=25.0, p95_ms=70.0, p99_ms=140.0),
    "cart": Baseline(rps=35.0, error_rate=0.002, p50_ms=10.0, p95_ms=30.0, p99_ms=60.0, pool_util=0.30),
    "checkout": Baseline(rps=12.0, error_rate=0.004, p50_ms=120.0, p95_ms=300.0, p99_ms=520.0, pool_util=0.35),
    "payments": Baseline(rps=12.0, error_rate=0.004, p50_ms=250.0, p95_ms=600.0, p99_ms=900.0, pool_util=0.30),
    "orders-queue": Baseline(rps=12.0, error_rate=0.0, p50_ms=0.0, p95_ms=0.0, p99_ms=0.0, queue_depth=8.0),
    "orders-worker": Baseline(rps=12.0, error_rate=0.002, p50_ms=40.0, p95_ms=110.0, p99_ms=200.0, pool_util=0.25),
    "postgres": Baseline(rps=400.0, error_rate=0.001, p50_ms=3.0, p95_ms=9.0, p99_ms=18.0, pool_util=0.35),
    "redis": Baseline(rps=600.0, error_rate=0.0005, p50_ms=0.6, p95_ms=1.5, p99_ms=3.0),
}

# Share of a caller's requests that touch each callee. Drives how much of a callee's trouble a
# caller sees ("callers see some errors and latency too, but less than the source").
TOUCH: dict[tuple[str, str], float] = {
    ("web", "api-gateway"): 0.9,
    ("api-gateway", "auth"): 0.15,
    ("api-gateway", "catalog"): 0.45,
    ("api-gateway", "search"): 0.2,
    ("api-gateway", "cart"): 0.15,
    ("api-gateway", "checkout"): 0.06,
    ("auth", "postgres"): 0.6,
    ("auth", "redis"): 0.9,
    ("catalog", "postgres"): 0.4,
    ("catalog", "redis"): 0.9,
    ("search", "catalog"): 0.5,
    ("search", "redis"): 0.6,
    ("cart", "redis"): 0.9,
    ("cart", "postgres"): 0.4,
    ("checkout", "cart"): 0.8,
    ("checkout", "payments"): 0.9,
    ("checkout", "postgres"): 1.0,
    ("checkout", "orders-queue"): 0.9,
    ("payments", "payment-provider"): 1.0,
    ("payments", "postgres"): 0.8,
    ("orders-worker", "orders-queue"): 1.0,
    ("orders-worker", "postgres"): 1.0,
}

# How much of a callee's error rate bubbles up to the caller, by kind of dependency. A cache
# failure mostly falls back to the database; queue and provider effects are modelled explicitly.
ERROR_BUBBLE: dict[str, float] = {"http": 0.5, "db": 0.5, "cache": 0.03, "queue": 0.0, "external": 0.0}
LATENCY_BUBBLE: dict[str, float] = {"http": 0.6, "db": 0.3, "cache": 0.0, "queue": 0.0, "external": 0.0}

# Callees before callers, so one pass can propagate trouble upwards.
EVAL_ORDER: tuple[str, ...] = (
    "postgres",
    "redis",
    "payment-provider",
    "orders-queue",
    "orders-worker",
    "payments",
    "cart",
    "auth",
    "catalog",
    "search",
    "checkout",
    "api-gateway",
    "web",
)

REDIS_CALLERS: tuple[str, ...] = tuple(n for n, d in SERVICE_DEFS.items() if "redis" in d.depends_on)

# Pool size per replica; "pool near limit (active=a/max)" uses it.
POOL_PER_REPLICA = 20
PROVIDER_TIMEOUT_MS = 5000.0
QUEUE_INFLOW_PER_TICK = 72.0  # orders arriving per minute, in queue messages
QUEUE_DRAIN_PER_TICK = 600.0  # what a healthy worker fleet clears per minute


def callees(node: str) -> tuple[str, ...]:
    return SERVICE_DEFS[node].depends_on


def edge_kind(caller: str, callee: str) -> str:
    return dependency_kind(caller, callee)


def daily_factor(tick: int) -> float:
    """A gentle traffic curve over the simulated day (about +-12%)."""
    return 1.0 + 0.12 * math.sin(2.0 * math.pi * (tick + 240) / 1440.0)


def baseline_value(node: str, metric: str) -> float:
    """The healthy reference value of a metric, without noise or the daily curve."""
    b = BASELINES[node]
    if metric == "restarts":
        return 0.0
    value: float = getattr(b, metric)
    return value
