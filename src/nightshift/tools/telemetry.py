"""The seven telemetry tools. Each reads only the simulator's public telemetry methods (services,
alerts, metrics, logs, traces, changes), never its faults, noise, injection specs or scenario truth
(C-21), and never data after now. Results are capped and rounded so twelve of them fit in a small
model's context.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from nightshift import contracts as c
from nightshift.tools.errors import ToolError

MAX_STR = 300
MAX_POINTS = 16
MAX_PATTERNS = 8
MAX_ALERTS = 20
MAX_CHANGES = 20
RATIO_METRICS = ("error_rate", "pool_util")
MS_METRICS = ("p50_ms", "p95_ms", "p99_ms")
ALERT_METRIC = {
    "error_rate_high": "error_rate",
    "latency_high": "p99_ms",
    "queue_backlog": "queue_depth",
    "crash_looping": "restarts",
    "pool_saturated": "pool_util",
}


def cap(text: str | None, limit: int = MAX_STR) -> str | None:
    return None if text is None else text[:limit]


def round_metric(metric: str, value: float) -> float:
    if metric in RATIO_METRICS:
        return round(value, 3)
    if metric == "restarts":
        return float(round(value))
    return round(value, 1)


def window_start(now: int, window: int) -> int:
    return max(0, now - window + 1)


def need_service_with_metrics(service: str) -> None:
    if service in c.EXTERNAL_NODES:
        raise ToolError(f"{service} is external and has no metrics or logs of its own; look at payments instead")


def list_services(sim: c.SimulatorProtocol, args: dict[str, Any]) -> tuple[list[dict[str, Any]], bool, str | None]:
    return [s.model_dump(mode="json") for s in sim.services()], False, None


def get_dependencies(sim: c.SimulatorProtocol, args: dict[str, Any]) -> tuple[list[dict[str, Any]], bool, str | None]:
    svc = args["service"]
    edges = [e for e in sim.dependencies() if svc is None or svc in (e.caller, e.callee)]
    return [e.model_dump(mode="json") for e in edges], False, None


def _alert_item(a: c.Alert) -> dict[str, Any]:
    item = a.model_dump(mode="json")
    metric = ALERT_METRIC[a.rule]
    item["value"] = round_metric(metric, a.value)
    item["threshold"] = round_metric(metric, a.threshold)
    item["summary"] = cap(a.summary)
    return item


def get_alerts(sim: c.SimulatorProtocol, args: dict[str, Any]) -> tuple[list[dict[str, Any]], bool, str | None]:
    alerts = sorted(sim.alerts(include_resolved=bool(args["include_resolved"])), key=lambda a: -a.started_tick)
    note = None if alerts else "no alerts" + (" firing now" if not args["include_resolved"] else "")
    return [_alert_item(a) for a in alerts[:MAX_ALERTS]], len(alerts) > MAX_ALERTS, note


def healthy_band(sim: c.SimulatorProtocol, service: str, metric: str) -> tuple[float, float]:
    """The range a healthy value stays in; leaving it sets `change_tick`."""
    base = sim.baseline(service, metric)
    if metric == "error_rate":
        return 0.0, max(0.02, 3.0 * base)
    if metric in MS_METRICS:
        return 0.0, 2.0 * base
    if metric == "rps":
        return 0.5 * base, 1.6 * base
    if metric == "pool_util":
        return 0.0, max(0.75, base + 0.25)
    if metric == "queue_depth":
        return 0.0, 100.0
    return 0.0, 0.0  # restarts: any restart leaves the band


def downsample(ticks: list[int]) -> list[int]:
    """At most 16 evenly spread ticks; the first and the last (now) are always kept."""
    n = len(ticks)
    if n <= MAX_POINTS:
        return ticks
    return [ticks[round(k * (n - 1) / (MAX_POINTS - 1))] for k in range(MAX_POINTS)]


def query_metrics(sim: c.SimulatorProtocol, args: dict[str, Any]) -> tuple[list[dict[str, Any]], bool, str | None]:
    svc = args["service"]
    need_service_with_metrics(svc)
    available = c.metrics_for(svc)
    metric = args["metric"]
    if metric is not None and metric not in available:
        raise ToolError(f"{svc} has no metric {metric!r}; its metrics: {', '.join(available)}")
    now = sim.tick
    start = window_start(now, args["window"])
    ticks = list(range(start, now + 1))
    items: list[dict[str, Any]] = []
    for m in [metric] if metric is not None else list(available):
        values = sim.series(svc, m, start, now)
        lo, hi = healthy_band(sim, svc, m)
        change = next((t for t, v in zip(ticks, values, strict=True) if not lo <= v <= hi), None)
        keep = downsample(ticks)
        items.append(
            {
                "id": c.metric_id(svc, m, start, now),
                "service": svc,
                "metric": m,
                "unit": c.METRIC_UNITS[m],
                "start_tick": start,
                "end_tick": now,
                "points": [[t, round_metric(m, values[t - start])] for t in keep],
                "baseline": round_metric(m, sim.baseline(svc, m)),
                "current": round_metric(m, values[-1]),
                "min": round_metric(m, min(values)),
                "max": round_metric(m, max(values)),
                "change_tick": change,
            }
        )
    return items, False, None


def _words(query: str | None) -> list[str]:
    return query.lower().split() if query else []


def _matches(text: str, words: list[str]) -> bool:
    """Plain containment: every word must appear, case-insensitively. No regular expressions."""
    low = text.lower()
    return all(w in low for w in words)


def search_logs(
    sim: c.SimulatorProtocol, args: dict[str, Any]
) -> tuple[list[dict[str, Any]], bool, str | None, dict[str, Any]]:
    svc = args["service"]
    if svc is not None:
        need_service_with_metrics(svc)
    now = sim.tick
    words = _words(args["query"])
    lines = [
        ln
        for ln in sim.logs(window_start(now, args["window"]), now, svc)
        if (args["level"] is None or ln.level == args["level"]) and _matches(ln.message, words)
    ]
    lines.sort(key=lambda ln: -ln.tick)  # stable: keeps service order and line index within a tick
    limit = args["limit"]
    items = [
        {"id": ln.id, "tick": ln.tick, "service": ln.service, "level": ln.level, "message": cap(ln.message)}
        for ln in lines[:limit]
    ]
    counts: Counter[tuple[str, str]] = Counter((ln.template, ln.level) for ln in lines)
    patterns: list[dict[str, Any]] = []
    for (template, level), count in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0][0], kv[0][1]))[:MAX_PATTERNS]:
        group = [ln for ln in lines if ln.template == template and ln.level == level]
        services = {ln.service for ln in group}
        patterns.append(
            {
                "template": cap(template),
                "level": level,
                "count": count,
                "first_tick": min(ln.tick for ln in group),
                "last_tick": max(ln.tick for ln in group),
                "services": [s for s in c.SERVICES if s in services],
                "example_id": group[0].id,
            }
        )
    note = None if lines else "no matching log lines; try fewer words, another level or a wider window"
    return items, len(lines) > limit, note, {"patterns": patterns, "total": len(lines)}


def _slowest(trace: c.Trace) -> str:
    """The deepest span on the critical path: the last span (in call order) taking at least half
    of the trace's time. Spans are listed parent before children, so that is the bottleneck."""
    slowest = trace.root
    for span in trace.spans:
        if span.duration_ms >= 0.5 * trace.duration_ms:
            slowest = span.service
    return slowest


def get_traces(sim: c.SimulatorProtocol, args: dict[str, Any]) -> tuple[list[dict[str, Any]], bool, str | None]:
    now = sim.tick
    svc, status = args["service"], args["status"]
    found = [
        t
        for t in sim.traces(window_start(now, args["window"]), now)
        if (svc is None or any(s.service == svc for s in t.spans)) and (status is None or t.status == status)
    ]
    found.sort(key=lambda t: -t.tick)
    limit = args["limit"]
    items = [
        {
            "id": t.id,
            "tick": t.tick,
            "root": t.root,
            "endpoint": t.endpoint,
            "duration_ms": round(t.duration_ms, 1),
            "status": t.status,
            "error": cap(t.error),
            "slowest_service": _slowest(t),
            "spans": [
                {
                    "service": s.service,
                    "operation": s.operation,
                    "duration_ms": round(s.duration_ms, 1),
                    "status": s.status,
                    "error": cap(s.error),
                }
                for s in t.spans
            ],
        }
        for t in found[:limit]
    ]
    note = None if found else "no matching traces; try a wider window or no status filter"
    return items, len(found) > limit, note


def _cap_details(details: dict[str, Any]) -> dict[str, Any]:
    return {str(k)[:40]: (v[:80] if isinstance(v, str) else v) for k, v in list(details.items())[:8]}


def list_changes(sim: c.SimulatorProtocol, args: dict[str, Any]) -> tuple[list[dict[str, Any]], bool, str | None]:
    svc = args["service"]
    now = sim.tick
    changes = list(reversed(sim.changes(window_start(now, args["window"]), now, svc)))
    items = []
    for ch in changes[:MAX_CHANGES]:
        item = ch.model_dump(mode="json")
        item["summary"] = cap(ch.summary)
        item["details"] = _cap_details(ch.details)
        items.append(item)
    note = None if changes else "no changes in this window"
    return items, len(changes) > MAX_CHANGES, note
