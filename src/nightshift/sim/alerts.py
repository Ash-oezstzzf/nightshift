"""Alert rules (SPEC section 4): fire after 3 consecutive ticks, resolve after 3 clear ticks.

Thresholds are relative to each node's healthy baseline where the SPEC says so (latency), so a
slow-by-design service such as payments does not alert all day.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, cast

from nightshift import contracts as c
from nightshift.sim.topology import baseline_value

HOLD_TICKS = 3
CRASH_WINDOW = 5


@dataclass
class RuleState:
    holding: int = 0
    clear: int = 0
    firing: c.Alert | None = None


@dataclass
class AlertBook:
    states: dict[tuple[str, str], RuleState] = field(default_factory=dict)
    history: list[c.Alert] = field(default_factory=list)  # every alert ever fired, in firing order


def conditions(node: str, metrics: dict[str, float], recent_restarts: float) -> dict[str, tuple[bool, float, float]]:
    """rule -> (holds now, value, threshold) for the rules that apply to this node's metrics."""
    out: dict[str, tuple[bool, float, float]] = {}
    if "error_rate" in metrics:
        out["error_rate_high"] = (metrics["error_rate"] > 0.05, metrics["error_rate"], 0.05)
    if "p99_ms" in metrics:
        limit = 3.0 * baseline_value(node, "p99_ms")
        out["latency_high"] = (metrics["p99_ms"] > limit, metrics["p99_ms"], limit)
    if "queue_depth" in metrics:
        out["queue_backlog"] = (metrics["queue_depth"] > 500, metrics["queue_depth"], 500.0)
    if "restarts" in metrics:
        out["crash_looping"] = (recent_restarts >= 3, recent_restarts, 3.0)
    if "pool_util" in metrics:
        out["pool_saturated"] = (metrics["pool_util"] > 0.9, metrics["pool_util"], 0.9)
    return out


def _severity(rule: str, value: float) -> Literal["warning", "critical"]:
    if rule == "error_rate_high":
        return "critical" if value > 0.2 else "warning"
    if rule == "queue_backlog":
        return "critical" if value > 2000 else "warning"
    if rule in ("crash_looping", "pool_saturated"):
        return "critical"
    return "warning"


def _summary(node: str, rule: str, value: float, threshold: float) -> str:
    if rule == "error_rate_high":
        return f"{node} error rate {value * 100:.1f}% is above {threshold * 100:.0f}%"
    if rule == "latency_high":
        return f"{node} p99 latency {value:.0f} ms is above {threshold:.0f} ms (3x baseline)"
    if rule == "queue_backlog":
        return f"{node} depth {value:.0f} messages is above {threshold:.0f}"
    if rule == "crash_looping":
        return f"{node} restarted {value:.0f} times in the last {CRASH_WINDOW} minutes"
    return f"{node} connection pool {value * 100:.0f}% used, above {threshold * 100:.0f}%"


def evaluate(book: AlertBook, tick: int, node: str, metrics: dict[str, float], recent_restarts: float) -> bool:
    """Update the rules for one node at one tick. Returns True if any rule's condition holds now."""
    any_holds = False
    for rule, (holds, value, threshold) in conditions(node, metrics, recent_restarts).items():
        any_holds = any_holds or holds
        st = book.states.setdefault((node, rule), RuleState())
        if holds:
            st.holding += 1
            st.clear = 0
        else:
            st.clear += 1
            st.holding = 0
        if st.firing is None and st.holding >= HOLD_TICKS:
            st.firing = c.Alert(
                id=c.alert_id(node, rule, tick),
                service=node,
                rule=cast(c.AlertRule, rule),
                severity=_severity(rule, value),
                started_tick=tick,
                value=value,
                threshold=threshold,
                summary=_summary(node, rule, value, threshold),
            )
            book.history.append(st.firing)
        elif st.firing is not None:
            if holds:
                st.firing.value = value
                st.firing.summary = _summary(node, rule, value, threshold)
                if _severity(rule, value) == "critical":
                    st.firing.severity = "critical"
            elif st.clear >= HOLD_TICKS:
                st.firing.ended_tick = tick
                st.firing = None
    return any_holds
