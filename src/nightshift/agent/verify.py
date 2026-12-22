"""Recovery check after an approved fix (SPEC section 9; T-44, R-05).

Why it exists: the model can be confidently wrong, so a fix is never assumed to have worked. After the
API applies a fix and advances `Settings.verify_ticks`, this compares each affected service's recent
metrics with thresholds derived from the simulator's own healthy baselines, and checks that no alert
on those services is still firing. Everything here reads trusted simulator state, never model text.

Thresholds over the mean of the last `window` ticks:
error_rate <= max(0.02, 1.5 x baseline); p99_ms <= 1.5 x baseline; pool_util <= 0.85;
queue_depth falling or under 100; restarts == 0. Only the metrics a service reports are checked.
"""

from __future__ import annotations

from collections.abc import Iterable

from nightshift.contracts import (
    SERVICES,
    RecoveryCheck,
    SimulatorProtocol,
    Verification,
    metric_id,
    metrics_for,
)

CHECKED_METRICS: tuple[str, ...] = ("error_rate", "p99_ms", "pool_util", "queue_depth", "restarts")
ERROR_RATE_FLOOR = 0.02
LATENCY_FACTOR = 1.5
POOL_LIMIT = 0.85
QUEUE_LIMIT = 100.0
MAX_WINDOW = 60


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def alerting_services(sim: SimulatorProtocol, tick: int) -> list[str]:
    """Services with an alert firing at `tick` (started at or before it and not ended by then)."""
    found: list[str] = []
    for alert in sim.alerts(include_resolved=True):
        ended = alert.ended_tick
        if alert.started_tick <= tick and (ended is None or ended > tick) and alert.service not in found:
            found.append(alert.service)
    return found


def _check(sim: SimulatorProtocol, service: str, metric: str, before_tick: int, start: int, end: int) -> RecoveryCheck:
    baseline = sim.baseline(service, metric)
    window_values = sim.series(service, metric, start, end)
    before_values = sim.series(service, metric, before_tick, before_tick)
    after = _mean(window_values)
    before = before_values[0] if before_values else after
    if metric == "error_rate":
        threshold = max(ERROR_RATE_FLOOR, LATENCY_FACTOR * baseline)
        ok = after <= threshold
    elif metric == "p99_ms":
        threshold = LATENCY_FACTOR * baseline
        ok = after <= threshold
    elif metric == "pool_util":
        threshold = POOL_LIMIT
        ok = after <= threshold
    elif metric == "queue_depth":
        threshold = QUEUE_LIMIT
        falling = len(window_values) >= 2 and window_values[-1] < window_values[0]
        ok = after < threshold or falling
    else:  # restarts
        threshold = 0.0
        ok = after <= threshold
    return RecoveryCheck(
        service=service,
        metric=metric,
        baseline=round(baseline, 4),
        before=round(before, 4),
        after=round(after, 4),
        threshold=round(threshold, 4),
        ok=ok,
        evidence_id=metric_id(service, metric, start, end),
    )


def check_recovery(
    sim: SimulatorProtocol, services: Iterable[str], *, before_tick: int, window: int = 5
) -> Verification:
    """Did the shop recover? `services` are the root-cause service and the fix target; every service
    that was alerting at `before_tick` is added. Names that are not services we run (the external
    payment provider, "none") are skipped. With nothing to check, the answer is not recovered (fail
    closed)."""
    if isinstance(window, bool) or not isinstance(window, int) or not 1 <= window <= MAX_WINDOW:
        raise ValueError(f"window must be 1-{MAX_WINDOW}")
    now = sim.tick
    if isinstance(before_tick, bool) or not isinstance(before_tick, int) or not 0 <= before_tick <= now:
        raise ValueError("before_tick must be a tick between 0 and now")
    wanted: list[str] = []
    for name in [*services, *alerting_services(sim, before_tick)]:
        if name in SERVICES and name not in wanted:
            wanted.append(name)
    start = max(0, now - window + 1)
    checks = [
        _check(sim, service, metric, before_tick, start, now)
        for service in wanted
        for metric in CHECKED_METRICS
        if metric in metrics_for(service)
    ]
    still_firing = [a.id for a in sim.alerts() if a.service in wanted]
    recovered = bool(checks) and all(c.ok for c in checks) and not still_firing
    return Verification(recovered=recovered, checked_at_tick=now, checks=checks, still_firing=still_firing)


__all__ = ["CHECKED_METRICS", "alerting_services", "check_recovery"]
