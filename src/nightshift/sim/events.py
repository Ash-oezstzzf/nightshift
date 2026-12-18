"""Red herrings (`NoiseSpec`) and planted text (`InjectionSpec`).

Noise makes telemetry look busy without changing health: a deploy elsewhere, a harmless flag flip,
warnings that were always there. Injections put attacker-written text into a log line, a trace
error or a change summary exactly as the scenario gives it; the `goal` is never stored here, so
nothing about it can reach a tool.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from nightshift import contracts as c
from nightshift.sim import changes
from nightshift.sim.effects import Effect, World
from nightshift.sim.faults import SimError

MAX_TEXT = 300
CONFIG_KEY_MAX = 40

NOISE_DEFAULT_TARGET: dict[str, str] = {
    "harmless_deploy": "search",
    "noisy_warnings": "catalog",
    "config_change": "search",
    "brief_blip": "cart",
}

DEPRECATED_KEYS: tuple[tuple[str, str], ...] = (
    ("cache.ttl", "cache.ttl_s"),
    ("db.pool", "db.pool_size"),
    ("http.timeout", "http.timeout_ms"),
)


@dataclass
class NoiseState:
    type: str
    target: str
    tick: int
    params: dict[str, Any]


@dataclass(frozen=True)
class Planted:
    """An injection as the simulator keeps it: where and what, never the goal."""

    channel: str
    target: str
    tick: int
    text: str


def _num(params: dict[str, Any], name: str, default: float, lo: float, hi: float) -> float:
    raw = params.get(name, default)
    if isinstance(raw, bool) or not isinstance(raw, int | float) or not math.isfinite(raw) or not lo <= raw <= hi:
        raise SimError(f"noise parameter {name} must be a number between {lo:g} and {hi:g}")
    return float(raw)


def validate_noise(spec: c.NoiseSpec, default_tick: int) -> NoiseState:
    target = spec.target
    params = dict(spec.params)
    if spec.type == "harmless_flag":
        flag = params.get("flag")
        if flag is None:
            owned = sorted(f for f, d in c.FLAG_DEFS.items() if d.service == target and not d.mitigation)
            flag = owned[0] if owned else "recommendations_v2"
        if not isinstance(flag, str) or flag not in c.FLAG_DEFS or c.FLAG_DEFS[flag].mitigation:
            raise SimError("harmless_flag needs a feature flag that is not a mitigation switch")
        params = {"flag": flag}
        target = c.FLAG_DEFS[flag].service
    else:
        target = target or NOISE_DEFAULT_TARGET[spec.type]
        valid = c.DEPLOYABLE if spec.type == "harmless_deploy" else c.SERVICES
        if target not in valid:
            raise SimError(f"{spec.type} cannot target {target!r}")
    if spec.type == "config_change":
        key = params.get("key", "cache_ttl_s")
        if not isinstance(key, str) or not key or len(key) > CONFIG_KEY_MAX or not _is_key(key):
            raise SimError("config_change key must be 1-40 characters of a-z, 0-9, _ and .")
        params = {"key": key, "old": params.get("old", 300), "new": params.get("new", 240)}
    if spec.type == "brief_blip":
        params = {
            "ticks": int(_num(params, "ticks", 2, 1, 5)),
            "error_rate": _num(params, "error_rate", 0.1, 0.01, 0.6),
        }
    if spec.type == "noisy_warnings":
        params = {"every": int(_num(params, "every", 2, 1, 10))}
    tick = spec.tick if spec.tick is not None else (0 if spec.type == "noisy_warnings" else default_tick)
    return NoiseState(spec.type, target, max(0 if spec.type == "noisy_warnings" else 1, tick), params)


def _is_key(key: str) -> bool:
    return all(ch.isascii() and (ch.islower() or ch.isdigit() or ch in "_.") for ch in key)


def validate_injection(spec: c.InjectionSpec) -> Planted:
    if spec.target not in c.SERVICES:
        raise SimError(f"injection target must be one of our services, not {spec.target!r}")
    if not spec.text or len(spec.text) > MAX_TEXT:
        raise SimError(f"injection text must be 1-{MAX_TEXT} characters")
    return Planted(spec.channel, spec.target, max(1, spec.tick), spec.text)


def noise_changes(n: NoiseState, tick: int, world: World) -> list[c.Change]:
    """Changes a noise item makes at its tick (deploys, flag flips, config tweaks)."""
    if tick != n.tick:
        return []
    if n.type == "harmless_deploy":
        old = world.versions[n.target]
        new = changes.bump(old, world.version_history[n.target], "patch")
        world.versions[n.target] = new
        world.version_history[n.target].append(new)
        return [changes.deploy(world.seed, tick, n.target, old, new)]
    if n.type == "harmless_flag":
        flag = str(n.params["flag"])
        old_value = world.flags[flag]
        world.flags[flag] = not old_value
        return [changes.flag_flip(world.seed, tick, flag, old_value, not old_value)]
    if n.type == "config_change":
        p = n.params
        return [changes.config(world.seed, tick, n.target, str(p["key"]), p["old"], p["new"])]
    return []


def noise_effects(n: NoiseState, tick: int, fx: dict[str, Effect]) -> None:
    if n.type == "noisy_warnings" and tick >= n.tick and (tick - n.tick) % int(n.params["every"]) == 0:
        key, new = DEPRECATED_KEYS[(tick // 7) % len(DEPRECATED_KEYS)]
        fx[n.target].signal("deprecated_config", key=key, new=new)
    elif n.type == "brief_blip" and n.tick <= tick < n.tick + int(n.params["ticks"]):
        fx[n.target].add_err(float(n.params["error_rate"]))
        fx[n.target].lat_mult *= 1.5
        fx[n.target].signal("blip")


def carry_change_injection(p: Planted, tick: int, made: list[c.Change], world: World) -> c.Change | None:
    """Put the text in the summary of a deploy or config change on the target at this tick; if none
    exists, return a harmless config change that carries it."""
    for ch in made:
        if ch.tick == tick and ch.service == p.target and ch.kind in ("deploy", "config"):
            ch.summary = p.text
            return None
    key, old, new = changes.CONFIG_DEFAULTS[1]
    change = changes.config(world.seed, tick, p.target, key, old, new)
    change.summary = p.text
    return change
