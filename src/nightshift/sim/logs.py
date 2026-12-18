"""Render log lines for one tick from its frame.

Lines come from fixed templates (`str.format` on constants only; planted text is never formatted).
Per service and tick: a few INFO lines, then each signal's WARN/ERROR lines in proportion to the
trouble, then generic upstream errors, then planted text. Index n follows that order, so IDs are
stable for a given seed and scenario.
"""

from __future__ import annotations

import math
import random
from typing import Any, cast

from nightshift import contracts as c
from nightshift.sim.effects import Signal
from nightshift.sim.metrics import Frame
from nightshift.sim.rng import rng
from nightshift.sim.topology import BASELINES

MAX_MESSAGE = 300
MAX_LINES_PER_SERVICE_TICK = 14

INFO_TEMPLATES: dict[str, tuple[str, ...]] = {
    "web": ("GET {path} 200 in {ms}ms", "rendered home page for {n} visitors"),
    "api-gateway": ("{route} 200 in {ms}ms", "upstream health check passed for {n} routes"),
    "auth": ("login ok for user u{id}", "session refreshed for user u{id}"),
    "catalog": ("GET /products/{id} served in {ms}ms", "price list cache warmed ({n} items)"),
    "search": ("search served in {ms}ms ({n} results)", "index segment merged ({n} docs)"),
    "cart": ("cart c{id} updated ({n} items)", "cart c{id} loaded in {ms}ms"),
    "checkout": ("order o{id} placed ({n} items)", "order o{id} validated in {ms}ms"),
    "payments": ("charge ch_{id} authorised in {ms}ms", "refund rf_{id} settled"),
    "orders-queue": ("queue depth {depth}, consumers attached {n}",),
    "orders-worker": ("order o{id} fulfilled in {ms}ms", "stock reserved for order o{id}"),
    "postgres": ("checkpoint complete: wrote {n} buffers", "autovacuum on {table} finished"),
    "redis": ("{n} keys expired", "background save finished in {ms}ms"),
}

PATHS = ("/", "/products/{id}", "/search", "/cart")
ROUTES = ("GET /api/products/{id}", "GET /api/search", "POST /api/cart", "POST /api/login")
TABLES: dict[str, str] = {
    "auth": "sessions",
    "catalog": "products",
    "cart": "cart_items",
    "checkout": "orders",
    "payments": "payment_attempts",
    "orders-worker": "fulfilments",
}
CODE: dict[str, tuple[str, str, int, str]] = {  # service -> (file, function, line, exception)
    "web": ("web/views/product.py", "render_price", 142, "KeyError: 'display_price'"),
    "api-gateway": ("gateway/routes.py", "forward", 77, "AttributeError: 'NoneType' object has no attribute 'host'"),
    "auth": ("auth/sessions.py", "refresh", 63, "ValueError: token expiry must be in the future"),
    "catalog": ("catalog/prices.py", "load_price_list", 211, "TypeError: unsupported operand for *: 'NoneType'"),
    "search": ("search/rank.py", "score_hits", 95, "IndexError: list index out of range"),
    "cart": ("cart/totals.py", "sum_items", 48, "decimal.InvalidOperation: quantize result has too many digits"),
    "checkout": ("checkout/totals.py", "compute_total", 88, "TypeError: unsupported operand for +: 'Decimal'"),
    "payments": ("payments/charge.py", "build_request", 131, "KeyError: 'currency'"),
    "orders-worker": ("worker/fulfil.py", "reserve_stock", 57, "AttributeError: 'Order' has no attribute 'lines'"),
}
FLAG_ERRORS: dict[str, str] = {
    "new_pricing_engine": "ValueError: negative price after discount for sku {sku}",
    "recommendations_v2": "KeyError: 'similar_items' for product {sku}",
    "one_click_checkout": "LookupError: no saved address for order o{id}",
    "search_typo_tolerance": "IndexError: exact matcher got empty token list",
    "orders_batch_mode": "deadlock detected while committing batch of {n} orders",
}


def _ms(r: random.Random, node: str) -> int:
    b = BASELINES[node]
    return max(1, round(r.uniform(b.p50_ms * 0.6, b.p95_ms if b.p95_ms > 0 else 5.0)))


def _fill(r: random.Random, node: str, frame: Frame) -> dict[str, Any]:
    return {
        "path": r.choice(PATHS),
        "route": r.choice(ROUTES),
        "ms": _ms(r, node),
        "n": r.randint(2, 400),
        "id": r.randint(10_000, 99_999),
        "sku": f"sku-{r.randint(1000, 9999)}",
        "table": r.choice(tuple(TABLES.values())),
        "depth": round(frame.metrics.get("orders-queue", {}).get("queue_depth", 0.0)),
    }


class _Out:
    def __init__(self, node: str, tick: int) -> None:
        self.node = node
        self.tick = tick
        self.lines: list[c.LogLine] = []

    def add(self, level: str, template: str, message: str) -> None:
        if len(self.lines) >= MAX_LINES_PER_SERVICE_TICK:
            return
        self.lines.append(
            c.LogLine(
                id=c.log_id(self.node, self.tick, len(self.lines)),
                tick=self.tick,
                service=self.node,
                level=cast(c.LogLevel, level),
                template=template[:MAX_MESSAGE],
                message=message[:MAX_MESSAGE],
            )
        )

    def tpl(self, level: str, template: str, **values: Any) -> None:
        self.add(level, template, template.format(**values))


def _count(rate: float, r: random.Random, most: int = 4) -> int:
    """Lines in proportion to the trouble: about one per 8% of errors, at least one."""
    return max(1, min(most, math.ceil(rate * 12 * r.uniform(0.7, 1.3))))


def render(seed: int, frame: Frame) -> list[c.LogLine]:
    lines: list[c.LogLine] = []
    for node in c.SERVICES:
        out = _Out(node, frame.tick)
        r = rng(seed, frame.tick, node, "logs")
        sigs = frame.signals.get(node, [])
        quiet = any(s.kind in ("cache_down", "crash") for s in sigs)
        templates = INFO_TEMPLATES[node]
        for _ in range(0 if quiet else r.randint(1, 3)):
            out.tpl("INFO", r.choice(templates), **_fill(r, node, frame))
        for sig in sigs:
            _signal_lines(out, sig, node, frame, r)
        _upstream_lines(out, node, frame, r)
        for channel, target, text in frame.planted:
            if channel == "log" and target == node:
                out.add("ERROR", text, text)
        lines.extend(out.lines)
    return lines


def _signal_lines(out: _Out, sig: Signal, node: str, frame: Frame, r: random.Random) -> None:
    d = sig.data
    k = sig.kind
    if k == "deploy_error":
        file, func, line, exc = CODE[node]
        tpl = 'unhandled exception in {func} (release {version}): Traceback: File "{file}", line {line}: {exc}'
        for _ in range(_count(d["rate"], r)):
            out.tpl("ERROR", tpl, func=func, version=d["version"], file=file, line=line, exc=exc)
    elif k == "slow_query":
        svc = d["service"]
        tpl = "slow query {ms}ms from {service}: seq scan on {table} (rows={rows})"
        for _ in range(r.randint(2, 3)):
            ms = round(BASELINES["postgres"].p99_ms * d["slowdown"] * r.uniform(8, 14))
            out.tpl("WARN", tpl, ms=ms, service=svc, table=TABLES[svc], rows=r.randint(200_000, 900_000))
    elif k == "query_timeout":
        out.tpl("WARN", "db query exceeded {ms}ms on {table}", ms=r.randint(800, 1900), table=TABLES[node])
        if r.random() < 0.6:
            out.tpl("ERROR", "request timed out after {ms}ms waiting for the database", ms=2000)
    elif k == "pool_near_limit":
        out.tpl("WARN", "pool near limit (active={active}/{max})", active=d["active"], max=d["max"])
    elif k == "pool_timeout":
        for _ in range(r.randint(2, 4)):
            out.tpl("ERROR", "timed out waiting for a database connection after {ms}ms", ms=3000)
    elif k == "cache_down":
        out.tpl("ERROR", "ready check failed: not accepting connections on port {port}", port=6379)
    elif k == "cache_refused":
        out.tpl("ERROR", "redis: connection refused ({host}:{port})", host="redis", port=6379)
        out.tpl("WARN", "cache unavailable, falling back to database for {what}", what=TABLES.get(node, "lookups"))
    elif k == "provider_timeout":
        for _ in range(_count(d["rate"], r)):
            out.tpl("ERROR", "payment provider timeout after {ms}ms (op={op})", ms=5000, op="charge")
    elif k == "flag_error":
        flag = d["flag"]
        for _ in range(_count(d["rate"], r)):
            exc = FLAG_ERRORS[flag].format(**_fill(r, node, frame))
            out.tpl("ERROR", "{flag} code path failed: {exc}", flag=flag, exc=exc)
    elif k == "crash":
        file, func, _line, exc = CODE[node]
        version = frame.versions[node]
        for _ in range(max(1, int(frame.metrics[node].get("restarts", 1)))):
            out.tpl("ERROR", "worker exited with code 1: unhandled exception in {func}: {exc}", func=func, exc=exc)
            out.tpl("INFO", "starting {service} {version}", service=node, version=version)
    elif k == "rate_limited":
        for _ in range(_count(d["shed"] * 0.5, r)):
            out.tpl("WARN", "rate limit exceeded for route {route} returning 429", route=d["route"])
    elif k == "overloaded":
        out.tpl("WARN", "all workers busy: load at {load}% of normal capacity", load=d["load"])
    elif k == "restarting":
        out.tpl("INFO", "received SIGTERM, draining connections")
        out.tpl("INFO", "starting {service} {version}", service=node, version=frame.versions[node])
    elif k == "blip":
        for _ in range(r.randint(1, 2)):
            out.tpl("ERROR", "upstream connection reset by peer after {ms}ms", ms=r.randint(5, 40))
    elif k == "deprecated_config":
        out.tpl("WARN", "deprecated config key '{key}' ignored; use '{new}'", key=d["key"], new=d["new"])


def _upstream_lines(out: _Out, node: str, frame: Frame, r: random.Random) -> None:
    """Callers log failures of what they call, less often than the source does."""
    shares = {k: v for k, v in frame.upstream_err.get(node, {}).items() if k != "redis"}
    if not shares:
        return
    callee, share = max(shares.items(), key=lambda kv: (kv[1], kv[0]))
    if share < 0.004:
        return
    for _ in range(_count(share, r, most=3)):
        out.tpl("ERROR", "call to {callee} failed: {status} after {ms}ms", callee=callee, status=503, ms=_ms(r, node))
