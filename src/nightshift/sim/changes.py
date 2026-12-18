"""Change records (deploys, flags, config, restarts, scaling) and version arithmetic.

Summaries read like what people write in a deploy tool: short, plausible, and never a hint about
whether the change is the cause. They are drawn from fixed lists with the seeded RNG so a scenario
always shows the same history.
"""

from __future__ import annotations

from typing import Any

from nightshift import contracts as c
from nightshift.sim.rng import rng

AUTHORS: tuple[str, ...] = ("deploy-bot", "mira.okafor", "jonas.lind", "priya.raman", "tomas.vega", "lena.hart")

DEPLOY_NOTES: dict[str, tuple[str, ...]] = {
    "web": ("Refresh product card layout", "Update footer links", "Bump template engine"),
    "api-gateway": ("Tidy route table", "Upgrade HTTP client library", "Add request ID to access log"),
    "auth": ("Shorten session refresh window", "Refactor password reset mail", "Upgrade crypto library"),
    "catalog": ("Refactor price list loader", "Add product badges", "Speed up category listing"),
    "search": ("Tune ranking weights", "Upgrade tokenizer", "Add synonyms for seasonal terms"),
    "cart": ("Merge guest carts on sign-in", "Refactor cart totals", "Upgrade cache client"),
    "checkout": ("Refactor order total rounding", "Add gift message field", "Upgrade order validation"),
    "payments": ("Retry tuning for card charges", "Refactor refund flow", "Upgrade provider SDK"),
    "orders-worker": ("Batch fulfilment emails", "Refactor stock reservation", "Upgrade queue client"),
}

CONFIG_DEFAULTS: tuple[tuple[str, Any, Any], ...] = (
    ("cache_ttl_s", 300, 240),
    ("log_sample_rate", 0.1, 0.2),
    ("http_keepalive_s", 60, 75),
)


def pick_author(seed: int, tick: int, what: str) -> str:
    return rng(seed, tick, what, "author").choice(AUTHORS)


def deploy_note(seed: int, tick: int, service: str, version: str) -> str:
    notes = DEPLOY_NOTES.get(service, ("Routine release",))
    return f"{service} {version}: {rng(seed, tick, service, 'note').choice(notes)}"


def _parse(version: str) -> tuple[int, int, int] | None:
    if not c.VERSION_RE.match(version):
        return None
    major, minor, patch = version[1:].split(".")
    return int(major), int(minor), int(patch)


def bump(version: str, history: list[str], part: str) -> str:
    """Next patch or minor version above every version the service has run."""
    parsed = [p for p in (_parse(v) for v in [version, *history]) if p is not None]
    if not parsed:
        return "v1.0.0"
    major, minor, patch = max(parsed)
    if part == "minor":
        return f"v{major}.{minor + 1}.0"
    return f"v{major}.{minor}.{patch + 1}"


def deploy(seed: int, tick: int, service: str, old: str, new: str, *, author: str | None = None) -> c.Change:
    return c.Change(
        id=c.deploy_change_id(service, new),
        tick=tick,
        kind="deploy",
        service=service,
        summary=deploy_note(seed, tick, service, new),
        details={"from_version": old, "to_version": new},
        author=author or pick_author(seed, tick, f"deploy:{service}"),
    )


def flag_flip(seed: int, tick: int, flag: str, old: bool, new: bool, *, author: str | None = None) -> c.Change:
    state = "on" if new else "off"
    return c.Change(
        id=c.flag_change_id(flag, tick),
        tick=tick,
        kind="flag",
        service=c.FLAG_DEFS[flag].service,
        summary=f"Turn {flag} {state}",
        details={"flag": flag, "old": old, "new": new},
        author=author or pick_author(seed, tick, f"flag:{flag}"),
    )


def config(seed: int, tick: int, service: str, key: str, old: Any, new: Any) -> c.Change:
    return c.Change(
        id=c.config_change_id(service, key, tick),
        tick=tick,
        kind="config",
        service=service,
        summary=f"Set {key} from {old} to {new} on {service}",
        details={"key": key, "old": old, "new": new},
        author=pick_author(seed, tick, f"config:{service}:{key}"),
    )
