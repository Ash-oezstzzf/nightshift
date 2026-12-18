"""The fault library (SPEC section 5): validation, start events, per-tick effects and fixes.

Each fault keeps a little runtime state (has it started, was it fixed, how much has leaked). Which
action fixes which fault is decided here and nowhere else, so the table in the SPEC maps to one
function, `resolve_by_action`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from nightshift import contracts as c
from nightshift.sim import changes
from nightshift.sim.effects import Effect, World
from nightshift.sim.rng import rng
from nightshift.sim.topology import BASELINES, POOL_PER_REPLICA, PROVIDER_TIMEOUT_MS, REDIS_CALLERS, TOUCH

MAX_FAULTS = 10
FALLBACK_FLAG = "payment_provider_fallback"
DEPLOY_FAULTS = ("bad_deploy", "slow_query", "crash_loop")

# Redis callers fall back to the database when the cache is gone: slower, a few more errors.
CACHE_FALLBACK_SLOWDOWN = {"auth": 2.6, "catalog": 3.4, "search": 2.8, "cart": 3.2}

ROUTES: dict[str, str] = {
    "auth": "POST /api/login",
    "catalog": "GET /api/products/{id}",
    "search": "GET /api/search",
    "cart": "POST /api/cart",
    "checkout": "POST /api/checkout",
}


class SimError(ValueError):
    """A request the simulator refuses (bad fault, noise, injection, scenario or query)."""


@dataclass
class FaultState:
    type: str
    target: str
    start_tick: int
    params: dict[str, Any]
    started: bool = False
    resolved_tick: int | None = None
    previous_version: str | None = None
    version: str | None = None
    flag: str | None = None
    leaked: float = 0.0
    saturated_ticks: int = 0


def _number(fault_type: str, name: str, value: Any) -> float:
    pdef = next(p for p in c.FAULT_PARAMS[fault_type] if p.name == name)
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise SimError(f"{fault_type}.{name} must be a number")
    lo = pdef.min if pdef.min is not None else -math.inf
    hi = pdef.max if pdef.max is not None else math.inf
    if not lo <= float(value) <= hi:
        raise SimError(f"{fault_type}.{name} must be between {pdef.min:g} and {pdef.max:g}")
    return float(value)


def validate_fault(spec: c.FaultSpec, world: World) -> dict[str, Any]:
    """Check target and params against the fault table; return params with defaults filled in."""
    if spec.target not in c.FAULT_TARGETS[spec.type]:
        allowed = ", ".join(c.FAULT_TARGETS[spec.type])
        raise SimError(f"{spec.type} cannot target {spec.target!r}; valid targets: {allowed}")
    known = {p.name for p in c.FAULT_PARAMS[spec.type]}
    unknown = sorted(set(spec.params) - known)
    if unknown:
        raise SimError(f"unknown parameter(s) for {spec.type}: {', '.join(unknown)}")
    params: dict[str, Any] = {}
    for pdef in c.FAULT_PARAMS[spec.type]:
        raw = spec.params.get(pdef.name)
        if pdef.type == "number":
            params[pdef.name] = _number(spec.type, pdef.name, pdef.default if raw is None else raw)
        elif pdef.type == "string":  # a version
            if raw is not None:
                if not isinstance(raw, str) or not c.VERSION_RE.match(raw):
                    raise SimError(f"{spec.type}.version must look like v1.2.3")
                if raw in world.version_history[spec.target]:
                    raise SimError(f"{spec.target} has already run {raw}; choose a new version")
            params[pdef.name] = raw
        else:  # a flag owned by the target
            flag = raw if raw is not None else default_fault_flag(spec.target)
            if not isinstance(flag, str) or flag not in c.FLAG_DEFS or c.FLAG_DEFS[flag].mitigation:
                raise SimError(f"{spec.type}.flag must be one of the feature flags of {spec.target}")
            if c.FLAG_DEFS[flag].service != spec.target:
                raise SimError(f"flag {flag} belongs to {c.FLAG_DEFS[flag].service}, not {spec.target}")
            params[pdef.name] = flag
    return params


def default_fault_flag(target: str) -> str | None:
    owned = sorted(f for f, d in c.FLAG_DEFS.items() if d.service == target and not d.mitigation)
    return owned[0] if owned else None


def start_fault(f: FaultState, tick: int, world: World) -> c.Change | None:
    """Make the fault's visible change (a deploy or a flag flip) and remember what to roll back to."""
    f.started = True
    if f.type in DEPLOY_FAULTS:
        old = world.versions[f.target]
        part = "minor" if f.type == "crash_loop" else "patch"
        new = f.params.get("version") or changes.bump(old, world.version_history[f.target], part)
        if new in world.version_history[f.target]:  # an explicit version that another change used meanwhile
            new = changes.bump(old, world.version_history[f.target], part)
        f.previous_version, f.version = old, new
        world.versions[f.target] = new
        world.version_history[f.target].append(new)
        return changes.deploy(world.seed, tick, f.target, old, new)
    if f.type == "bad_flag":
        flag = str(f.params["flag"])
        f.flag = flag
        default = c.FLAG_DEFS[flag].default
        old_value = world.flags[flag]
        world.flags[flag] = not default
        return changes.flag_flip(world.seed, tick, flag, old_value, not default)
    return None


def is_active(f: FaultState, world: World) -> bool:
    if not f.started or f.resolved_tick is not None:
        return False
    if f.type == "provider_timeout":
        return not world.flags[FALLBACK_FLAG]
    if f.type == "bad_flag" and f.flag is not None:
        return world.flags[f.flag] != c.FLAG_DEFS[f.flag].default
    return True


def apply_effects(f: FaultState, tick: int, world: World, fx: dict[str, Effect]) -> None:
    """Add this fault's effects for one tick (and advance its own state, such as a leak)."""
    if not is_active(f, world):
        return
    t = f.target
    p = f.params
    if f.type == "bad_deploy":
        fx[t].add_err(p["error_rate"])
        fx[t].lat_mult *= 1.3
        fx[t].signal("deploy_error", version=f.version, rate=p["error_rate"])
    elif f.type == "slow_query":
        s = p["slowdown"]
        fx["postgres"].lat_mult *= s
        fx["postgres"].signal("slow_query", service=t, slowdown=s)
        fx[t].lat_mult *= 1.0 + 0.4 * s
        fx[t].pool_add += min(0.55, 0.06 * s)
        fx[t].add_err(0.03)
        fx[t].signal("query_timeout", slowdown=s)
    elif f.type == "pool_exhaustion":
        _pool_exhaustion(f, world, fx[t])
    elif f.type == "cache_outage":
        fx["redis"].add_err(0.98)
        fx["redis"].rps_mult *= 0.03
        fx["redis"].signal("cache_down")
        for caller in REDIS_CALLERS:
            fx[caller].lat_mult *= CACHE_FALLBACK_SLOWDOWN.get(caller, 2.0)
            fx[caller].add_err(0.01)
            fx[caller].signal("cache_refused")
        fx["postgres"].rps_mult *= 3.0
        fx["postgres"].lat_mult *= 2.5
        fx["postgres"].pool_add += 0.25
    elif f.type == "provider_timeout":
        rate = p["timeout_rate"]
        pay = fx["payments"]
        pay.add_err(rate)
        pay.floor("p99_ms", PROVIDER_TIMEOUT_MS)
        if rate >= 0.05:
            pay.floor("p95_ms", PROVIDER_TIMEOUT_MS)
        if rate >= 0.5:
            pay.floor("p50_ms", PROVIDER_TIMEOUT_MS)
        pay.pool_add += 0.3 * rate
        pay.signal("provider_timeout", rate=rate)
    elif f.type == "bad_flag":
        fx[t].add_err(p["error_rate"])
        fx[t].lat_mult *= 1.2
        fx[t].signal("flag_error", flag=f.flag, rate=p["error_rate"])
    elif f.type == "crash_loop":
        r = rng(world.seed, tick, t, "crash")
        fx[t].restarts += r.randint(1, 3)
        fx[t].rps_mult *= 0.05
        fx[t].add_err(0.6)
        fx[t].signal("crash", version=f.version)
    elif f.type == "traffic_spike":
        _traffic_spike(f, world, fx)


def _pool_exhaustion(f: FaultState, world: World, fx: Effect) -> None:
    base = BASELINES[f.target].pool_util
    f.leaked += float(f.params["leak_per_tick"])
    util = min(1.0, base + f.leaked)
    fx.pool_min = max(fx.pool_min, util)
    pool_max = POOL_PER_REPLICA * world.replicas[f.target]
    if util > 0.85:
        fx.lat_mult *= 1.0 + 12.0 * (util - 0.85)
    if util >= 0.8:
        fx.signal("pool_near_limit", active=min(pool_max, round(util * pool_max)), max=pool_max)
    if util >= 0.999:
        f.saturated_ticks += 1
        fx.add_err(min(0.6, 0.08 + 0.05 * f.saturated_ticks))
        fx.floor("p99_ms", 3000.0)
        fx.signal("pool_timeout")


def spike_required_replicas(f: FaultState, world: World) -> int:
    return math.ceil(world.replicas_t0[f.target] * float(f.params["multiplier"]) * 0.75)


def _traffic_spike(f: FaultState, world: World, fx: dict[str, Effect]) -> None:
    t = f.target
    m = float(f.params["multiplier"])
    for node in ("web", "api-gateway", t):
        fx[node].rps_mult *= m
    required = spike_required_replicas(f, world)
    have = world.replicas[t]
    if have >= required:
        fx[t].pool_add += 0.1
        fx[t].signal("busy_ok")
        return
    shed = 1.0 - have / required
    route_share = min(1.0, 0.25 + TOUCH[("api-gateway", t)])
    fx["api-gateway"].add_err(shed * route_share)
    fx["api-gateway"].signal("rate_limited", route=ROUTES[t], shed=shed)
    fx[t].lat_mult *= 3.5
    fx[t].pool_add += 0.3
    fx[t].signal("overloaded", load=round(100 * m * world.replicas_t0[t] / have))


def resolve_by_action(faults: list[FaultState], fix: c.ProposedFix, tick: int) -> list[FaultState]:
    """Mark the faults this action is the allow-listed fix for. Flag and scale fixes act through
    world state (see `is_active` and `_traffic_spike`), so only rollbacks and restarts resolve here."""
    resolved: list[FaultState] = []
    for f in faults:
        if not f.started or f.resolved_tick is not None or f.target != fix.target:
            continue
        if (
            fix.action == "rollback_deploy"
            and f.type in DEPLOY_FAULTS
            and fix.params.get("to_version") == f.previous_version
        ) or (fix.action == "restart_service" and f.type in ("pool_exhaustion", "cache_outage")):
            f.resolved_tick = tick
            f.leaked = 0.0
            resolved.append(f)
    return resolved
