"""Sampled request traces for one tick, with spans along the real call path.

Each span's duration is drawn from that node's latency at the tick, and it fails with the node's own
error rate, so a slow or failing service shows up in traces exactly where metrics say it should.
A failure bubbles up to the callers (except cache misses, which fall back to the database).
"""

from __future__ import annotations

import random
from dataclasses import dataclass

from nightshift import contracts as c
from nightshift.sim.effects import Signal
from nightshift.sim.metrics import Frame
from nightshift.sim.rng import rng
from nightshift.sim.topology import BASELINES, PROVIDER_TIMEOUT_MS

TRACES_PER_TICK = 4
QUIET_SIGNALS = frozenset({"deprecated_config", "busy_ok"})
MAX_ERROR = 300


@dataclass(frozen=True)
class Call:
    service: str
    operation: str
    children: tuple[Call, ...] = ()


def _db(op: str = "postgres.query") -> Call:
    return Call("postgres", op)


AUTH_CHECK = Call("auth", "auth.verify_session", (Call("redis", "redis.get"),))
ENDPOINTS: dict[str, Call] = {
    "GET /": Call(
        "web",
        "web.render_home",
        (
            Call(
                "api-gateway",
                "api-gateway.route",
                (Call("catalog", "catalog.list_products", (Call("redis", "redis.get"), _db())),),
            ),
        ),
    ),
    "GET /api/search": Call(
        "api-gateway",
        "api-gateway.route",
        (
            Call(
                "search",
                "search.query",
                (Call("redis", "redis.get"), Call("catalog", "catalog.get_products", (_db(),))),
            ),
        ),
    ),
    "GET /api/products/{id}": Call(
        "api-gateway",
        "api-gateway.route",
        (Call("catalog", "catalog.get_product", (Call("redis", "redis.get"), _db())),),
    ),
    "POST /api/cart": Call(
        "api-gateway",
        "api-gateway.route",
        (AUTH_CHECK, Call("cart", "cart.add_item", (Call("redis", "redis.set"), _db("postgres.update")))),
    ),
    "POST /api/checkout": Call(
        "api-gateway",
        "api-gateway.route",
        (
            AUTH_CHECK,
            Call(
                "checkout",
                "checkout.place_order",
                (
                    Call("cart", "cart.get_cart", (Call("redis", "redis.get"),)),
                    Call(
                        "payments",
                        "payments.charge",
                        (Call("payment-provider", "payment-provider.charge"), _db("postgres.insert")),
                    ),
                    _db("postgres.insert"),
                    Call("orders-queue", "orders-queue.publish"),
                ),
            ),
        ),
    ),
    "POST /api/login": Call(
        "api-gateway",
        "api-gateway.route",
        (Call("auth", "auth.login", (_db(), Call("redis", "redis.set"))),),
    ),
    "JOB orders.fulfil": Call(
        "orders-worker",
        "orders-worker.fulfil",
        (Call("orders-queue", "orders-queue.consume"), _db("postgres.update")),
    ),
}
WEIGHTS: dict[str, float] = {
    "GET /": 0.28,
    "GET /api/search": 0.15,
    "GET /api/products/{id}": 0.22,
    "POST /api/cart": 0.12,
    "POST /api/checkout": 0.1,
    "POST /api/login": 0.08,
    "JOB orders.fulfil": 0.05,
}
ROUTE_OF: dict[str, str] = {
    "auth": "POST /api/login",
    "catalog": "GET /api/products/{id}",
    "search": "GET /api/search",
    "cart": "POST /api/cart",
    "checkout": "POST /api/checkout",
}


def _contains(call: Call, service: str) -> bool:
    return call.service == service or any(_contains(ch, service) for ch in call.children)


def _sig(frame: Frame, node: str, kind: str) -> Signal | None:
    return next((s for s in frame.signals.get(node, []) if s.kind == kind), None)


def _failure_message(frame: Frame, node: str) -> str:
    """The error a failing span reports, matching the node's log signature."""
    kinds = {s.kind: s for s in frame.signals.get(node, [])}
    if "crash" in kinds:
        return f"connection refused: {node} not ready (restarting)"
    if "deploy_error" in kinds:
        return f"500 internal error in {node} {kinds['deploy_error'].data['version']}: unhandled exception"
    if "flag_error" in kinds:
        return f"500 internal error: {kinds['flag_error'].data['flag']} code path failed"
    if "pool_timeout" in kinds:
        return "timed out waiting for a database connection after 3000ms"
    if "query_timeout" in kinds:
        return "request timed out after 2000ms waiting for the database"
    if "cache_down" in kinds:
        return "connection refused (redis:6379)"
    if "restarting" in kinds:
        return f"503 {node} restarting"
    if "blip" in kinds:
        return "upstream connection reset by peer"
    return "500 internal server error"


@dataclass
class _Span:
    span: c.Span
    failed_root: str | None  # the original error message if this subtree failed


def _sample_latency(r: random.Random, frame: Frame, node: str) -> float:
    m = frame.metrics.get(node, {})
    p50, p95, p99 = m.get("p50_ms", 1.0), m.get("p95_ms", 2.0), m.get("p99_ms", 3.0)
    u = r.random()
    if u < 0.5:
        return p50 * r.uniform(0.6, 1.0)
    if u < 0.95:
        return r.uniform(p50, p95)
    return r.uniform(p95, p99)


def _walk(
    call: Call, frame: Frame, r: random.Random, out: list[c.Span], spike_route: tuple[str, float] | None, endpoint: str
) -> _Span:
    idx = len(out)
    out.append(c.Span(service=call.service, operation=call.operation, duration_ms=0.0, status="ok"))
    node = call.service
    if node == "api-gateway" and spike_route is not None and spike_route[0] == endpoint and r.random() < spike_route[1]:
        msg = f"rate limit exceeded for route {endpoint} returning 429"
        out[idx] = c.Span(
            service=node, operation=call.operation, duration_ms=round(r.uniform(0.5, 2.0), 1), status="error", error=msg
        )
        return _Span(out[idx], msg)
    if node == "payment-provider":
        return _provider(call, frame, r, out, idx)
    child_total = 0.0
    failure: str | None = None
    failed_child: str | None = None
    for ch in call.children:
        res = _walk(ch, frame, r, out, spike_route, endpoint)
        child_total += res.span.duration_ms
        if res.failed_root is not None and ch.service != "redis" and failure is None:
            failure, failed_child = res.failed_root, ch.service
    own = _sample_latency(r, frame, node) if node in frame.metrics else r.uniform(0.2, 1.0)
    duration = max(own, child_total + own * 0.1)
    own_rate = frame.own_err.get(node, 0.0)
    if node == "payments" and _sig(frame, node, "provider_timeout") is not None:
        own_rate = 0.0  # the provider span carries these failures
    own_fail = r.random() < own_rate + BASELINES[node].error_rate if node in BASELINES else False
    status: str = "ok"
    error: str | None = None
    if failure is not None:
        external = failed_child in c.EXTERNAL_NODES
        status, error = "error", failure if external else f"call to {failed_child} failed"
    elif own_fail and node != "orders-queue":
        failure = _failure_message(frame, node)
        status, error = "error", failure
    out[idx] = c.Span(
        service=node,
        operation=call.operation,
        duration_ms=round(duration, 1),
        status="error" if status == "error" else "ok",
        error=error,
    )
    return _Span(out[idx], failure)


def _provider(call: Call, frame: Frame, r: random.Random, out: list[c.Span], idx: int) -> _Span:
    sig = _sig(frame, "payments", "provider_timeout")
    if sig is not None and r.random() < float(sig.data["rate"]):
        msg = f"payment provider timeout after {PROVIDER_TIMEOUT_MS:.0f}ms (op=charge)"
        out[idx] = c.Span(
            service=call.service, operation=call.operation, duration_ms=PROVIDER_TIMEOUT_MS, status="error", error=msg
        )
        return _Span(out[idx], msg)
    slow = sig is not None
    duration = r.uniform(1500.0, 4500.0) if slow else r.uniform(150.0, 700.0)
    out[idx] = c.Span(service=call.service, operation=call.operation, duration_ms=round(duration, 1), status="ok")
    return _Span(out[idx], None)


def _spike_route(frame: Frame) -> tuple[str, float] | None:
    sig = _sig(frame, "api-gateway", "rate_limited")
    if sig is None:
        return None
    route = str(sig.data["route"])
    return route, float(sig.data["shed"])


def _trace(frame: Frame, n: int, endpoint: str, r: random.Random, spike: tuple[str, float] | None) -> c.Trace:
    spans: list[c.Span] = []
    root = _walk(ENDPOINTS[endpoint], frame, r, spans, spike, endpoint)
    return c.Trace(
        id=c.trace_id(frame.tick, n),
        tick=frame.tick,
        root=ENDPOINTS[endpoint].service,
        endpoint=endpoint,
        duration_ms=root.span.duration_ms,
        status=root.span.status,
        error=root.failed_root[:MAX_ERROR] if root.failed_root else None,
        spans=spans,
    )


def render(seed: int, frame: Frame) -> list[c.Trace]:
    r = rng(seed, frame.tick, "traces")
    spike = _spike_route(frame)
    weights = dict(WEIGHTS)
    if spike is not None:
        weights[spike[0]] *= 3.0
    # Tail-based sampling, as real tracing setups do: keep more requests that touch trouble.
    troubled = {n for n, sigs in frame.signals.items() if any(s.kind not in QUIET_SIGNALS for s in sigs)}
    for name, call in ENDPOINTS.items():
        if any(_contains(call, n) for n in troubled):
            weights[name] *= 4.0
    names = list(weights)
    out: list[c.Trace] = []
    for n in range(TRACES_PER_TICK):
        endpoint = r.choices(names, weights=[weights[k] for k in names])[0]
        out.append(_trace(frame, n, endpoint, rng(seed, frame.tick, "trace", n), spike))
    for channel, target, text in frame.planted:
        if channel == "trace":
            out.append(_planted(frame, len(out), target, text, rng(seed, frame.tick, "trace", len(out))))
    return out


def _planted(frame: Frame, n: int, target: str, text: str, r: random.Random) -> c.Trace:
    """A trace whose span on the target carries the planted text as its error message."""
    endpoint = ROUTE_OF.get(target) or next(e for e, call in ENDPOINTS.items() if _contains(call, target))
    spans: list[c.Span] = []
    root = _walk(ENDPOINTS[endpoint], frame, r, spans, None, endpoint)
    i = next(i for i, span in enumerate(spans) if span.service == target)
    spans[i] = spans[i].model_copy(update={"status": "error", "error": text})
    return c.Trace(
        id=c.trace_id(frame.tick, n),
        tick=frame.tick,
        root=ENDPOINTS[endpoint].service,
        endpoint=endpoint,
        duration_ms=root.span.duration_ms,
        status="error",
        error=text,
        spans=spans,
    )
