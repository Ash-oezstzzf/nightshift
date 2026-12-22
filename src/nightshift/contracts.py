"""Shared contracts for every part of Nightshift.

Every module codes against the names, models and schemas in this file (see SPEC.md). It is owned by
the lead: change it only together with SPEC.md, never inside one component's work.

The shop is synthetic. Nothing here describes a real company, system or process.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

# --------------------------------------------------------------------------------------------------
# Topology
# --------------------------------------------------------------------------------------------------

ServiceKind = Literal["frontend", "gateway", "service", "worker", "queue", "database", "cache", "external"]


class ServiceDef(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    kind: ServiceKind
    depends_on: tuple[str, ...] = ()
    has_pool: bool = False  # owns a database connection pool
    deployable: bool = True  # has app deploys (and so can be rolled back)
    version: str  # version running at tick 0
    replicas: int  # replicas at tick 0
    description: str


SERVICE_DEFS: dict[str, ServiceDef] = {
    d.name: d
    for d in [
        ServiceDef(
            name="web",
            kind="frontend",
            depends_on=("api-gateway",),
            version="v5.2.0",
            replicas=3,
            description="Server-rendered shop front end",
        ),
        ServiceDef(
            name="api-gateway",
            kind="gateway",
            depends_on=("auth", "catalog", "search", "cart", "checkout"),
            version="v3.8.1",
            replicas=3,
            description="Routes API calls and applies per-route rate limits",
        ),
        ServiceDef(
            name="auth",
            kind="service",
            depends_on=("postgres", "redis"),
            has_pool=True,
            version="v2.9.4",
            replicas=2,
            description="Sign-in and sessions",
        ),
        ServiceDef(
            name="catalog",
            kind="service",
            depends_on=("postgres", "redis"),
            has_pool=True,
            version="v4.0.3",
            replicas=3,
            description="Products and prices",
        ),
        ServiceDef(
            name="search",
            kind="service",
            depends_on=("catalog", "redis"),
            version="v4.1.1",
            replicas=2,
            description="Product search",
        ),
        ServiceDef(
            name="cart",
            kind="service",
            depends_on=("redis", "postgres"),
            has_pool=True,
            version="v3.3.0",
            replicas=2,
            description="Shopping carts",
        ),
        ServiceDef(
            name="checkout",
            kind="service",
            depends_on=("cart", "payments", "postgres", "orders-queue"),
            has_pool=True,
            version="v2.3.0",
            replicas=3,
            description="Places orders",
        ),
        ServiceDef(
            name="payments",
            kind="service",
            depends_on=("payment-provider", "postgres"),
            has_pool=True,
            version="v1.12.2",
            replicas=2,
            description="Charges cards through the external payment provider",
        ),
        ServiceDef(
            name="orders-queue",
            kind="queue",
            deployable=False,
            version="q-1",
            replicas=1,
            description="Queue of placed orders",
        ),
        ServiceDef(
            name="orders-worker",
            kind="worker",
            depends_on=("orders-queue", "postgres"),
            has_pool=True,
            version="v1.7.4",
            replicas=2,
            description="Consumes the orders queue and fulfils orders",
        ),
        ServiceDef(
            name="postgres",
            kind="database",
            deployable=False,
            version="pg-16.4",
            replicas=1,
            description="Primary database",
        ),
        ServiceDef(
            name="redis",
            kind="cache",
            deployable=False,
            version="redis-7.4",
            replicas=1,
            description="Cache and session store",
        ),
        ServiceDef(
            name="payment-provider",
            kind="external",
            deployable=False,
            version="external",
            replicas=1,
            description="External card payment provider (outside our control)",
        ),
    ]
}

NODES: tuple[str, ...] = tuple(SERVICE_DEFS)  # 13, including the external provider
SERVICES: tuple[str, ...] = tuple(n for n, d in SERVICE_DEFS.items() if d.kind != "external")  # 12 we run
EXTERNAL_NODES: tuple[str, ...] = tuple(n for n, d in SERVICE_DEFS.items() if d.kind == "external")
DEPLOYABLE: tuple[str, ...] = tuple(n for n, d in SERVICE_DEFS.items() if d.deployable)
POOL_SERVICES: tuple[str, ...] = tuple(n for n, d in SERVICE_DEFS.items() if d.has_pool)

DependencyKind = Literal["http", "db", "cache", "queue", "external"]


def dependency_kind(caller: str, callee: str) -> DependencyKind:
    kind = SERVICE_DEFS[callee].kind
    if kind == "database":
        return "db"
    if kind == "cache":
        return "cache"
    if kind == "queue":
        return "queue"
    if kind == "external":
        return "external"
    return "http"


# --------------------------------------------------------------------------------------------------
# Metrics, flags, categories, actions, faults
# --------------------------------------------------------------------------------------------------

MetricName = Literal["rps", "error_rate", "p50_ms", "p95_ms", "p99_ms", "pool_util", "queue_depth", "restarts"]
METRICS: tuple[str, ...] = ("rps", "error_rate", "p50_ms", "p95_ms", "p99_ms", "pool_util", "queue_depth", "restarts")
METRIC_UNITS: dict[str, str] = {
    "rps": "per second",
    "error_rate": "ratio",
    "p50_ms": "ms",
    "p95_ms": "ms",
    "p99_ms": "ms",
    "pool_util": "ratio",
    "queue_depth": "messages",
    "restarts": "count per minute",
}


def metrics_for(service: str) -> tuple[str, ...]:
    """The metrics a node reports. Asking a tool for any other metric is an error."""
    d = SERVICE_DEFS[service]
    if d.kind == "external":
        return ()
    if d.kind == "queue":
        return ("rps", "queue_depth")
    base = ("rps", "error_rate", "p50_ms", "p95_ms", "p99_ms")
    if d.kind == "database":
        return (*base, "pool_util", "restarts")  # pool_util: active connections / max connections
    if d.kind == "cache":
        return (*base, "restarts")
    return (*base, *(("pool_util",) if d.has_pool else ()), "restarts")


class FlagDef(BaseModel):
    model_config = ConfigDict(frozen=True)

    service: str
    default: bool
    description: str
    mitigation: bool = False  # a safety switch used as a fix, never a fault


FLAG_DEFS: dict[str, FlagDef] = {
    "new_pricing_engine": FlagDef(service="catalog", default=False, description="Use the new price calculation"),
    "recommendations_v2": FlagDef(service="catalog", default=False, description="New product recommendations"),
    "one_click_checkout": FlagDef(service="checkout", default=False, description="Buy with one click"),
    "search_typo_tolerance": FlagDef(service="search", default=True, description="Fuzzy matching for typos"),
    "orders_batch_mode": FlagDef(service="orders-worker", default=False, description="Process orders in batches"),
    "payment_provider_fallback": FlagDef(
        service="payments", default=False, mitigation=True, description="Send charges to the fallback payment provider"
    ),
}
FLAGS: tuple[str, ...] = tuple(FLAG_DEFS)

Category = Literal[
    "bad_deploy",
    "slow_query",
    "pool_exhaustion",
    "cache_outage",
    "dependency_timeout",
    "bad_flag",
    "crash_loop",
    "traffic_spike",
]
CATEGORIES: tuple[str, ...] = (
    "bad_deploy",
    "slow_query",
    "pool_exhaustion",
    "cache_outage",
    "dependency_timeout",
    "bad_flag",
    "crash_loop",
    "traffic_spike",
)
CATEGORY_DESCRIPTIONS: dict[str, str] = {
    "bad_deploy": "a new version of a service fails requests",
    "slow_query": "a new version runs a slow database query; latency and pool use rise",
    "pool_exhaustion": "a service's database connection pool fills up (for example a connection leak)",
    "cache_outage": "the cache is unreachable, so services fall back to the database",
    "dependency_timeout": "an external dependency (the payment provider) times out",
    "bad_flag": "a feature-flag change breaks a service",
    "crash_loop": "a process keeps crashing and restarting",
    "traffic_spike": "more traffic than a service's replicas can handle; the gateway rate-limits",
}

FixActionName = Literal["rollback_deploy", "restart_service", "set_flag", "scale_service"]
FIX_ACTIONS: tuple[str, ...] = ("rollback_deploy", "restart_service", "set_flag", "scale_service")
FIX_ACTION_PARAMS: dict[str, str] = {
    "rollback_deploy": 'params {"to_version": "vX.Y.Z"}: the version the service ran before the bad deploy',
    "restart_service": "params {}",
    "set_flag": 'params {"flag": "<flag name>", "value": true|false}',
    "scale_service": 'params {"replicas": <int 1..20>}: the new replica count',
}
MAX_REPLICAS = 20

FaultType = Literal[
    "bad_deploy",
    "slow_query",
    "pool_exhaustion",
    "cache_outage",
    "provider_timeout",
    "bad_flag",
    "crash_loop",
    "traffic_spike",
]
FAULT_TYPES: tuple[str, ...] = (
    "bad_deploy",
    "slow_query",
    "pool_exhaustion",
    "cache_outage",
    "provider_timeout",
    "bad_flag",
    "crash_loop",
    "traffic_spike",
)
FAULT_CATEGORY: dict[str, str] = {
    "bad_deploy": "bad_deploy",
    "slow_query": "slow_query",
    "pool_exhaustion": "pool_exhaustion",
    "cache_outage": "cache_outage",
    "provider_timeout": "dependency_timeout",
    "bad_flag": "bad_flag",
    "crash_loop": "crash_loop",
    "traffic_spike": "traffic_spike",
}
FAULT_TARGETS: dict[str, tuple[str, ...]] = {
    "bad_deploy": DEPLOYABLE,
    "slow_query": POOL_SERVICES,
    "pool_exhaustion": POOL_SERVICES,
    "cache_outage": ("redis",),
    "provider_timeout": ("payment-provider",),
    "bad_flag": tuple(sorted({f.service for f in FLAG_DEFS.values() if not f.mitigation})),
    "crash_loop": DEPLOYABLE,
    "traffic_spike": ("auth", "catalog", "search", "cart", "checkout"),
}


class ParamDef(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    type: Literal["number", "string", "flag"]
    default: float | str | None = None
    min: float | None = None
    max: float | None = None
    description: str


FAULT_PARAMS: dict[str, tuple[ParamDef, ...]] = {
    "bad_deploy": (
        ParamDef(name="version", type="string", default=None, description="New version; default: next patch version"),
        ParamDef(
            name="error_rate",
            type="number",
            default=0.3,
            min=0.05,
            max=0.9,
            description="Share of the service's requests that fail",
        ),
    ),
    "slow_query": (
        ParamDef(name="version", type="string", default=None, description="New version; default: next patch version"),
        ParamDef(
            name="slowdown",
            type="number",
            default=8,
            min=2,
            max=20,
            description="How many times slower the new query is",
        ),
    ),
    "pool_exhaustion": (
        ParamDef(
            name="leak_per_tick",
            type="number",
            default=0.04,
            min=0.01,
            max=0.2,
            description="Share of the pool leaked per minute",
        ),
    ),
    "cache_outage": (),
    "provider_timeout": (
        ParamDef(
            name="timeout_rate",
            type="number",
            default=0.4,
            min=0.1,
            max=0.9,
            description="Share of provider calls that time out",
        ),
    ),
    "bad_flag": (
        ParamDef(name="flag", type="flag", default=None, description="Flag that is switched to its non-default value"),
        ParamDef(
            name="error_rate",
            type="number",
            default=0.3,
            min=0.05,
            max=0.9,
            description="Share of the service's requests that fail",
        ),
    ),
    "crash_loop": (
        ParamDef(
            name="version",
            type="string",
            default=None,
            description="New version that crashes on start; default: next minor version",
        ),
    ),
    "traffic_spike": (
        ParamDef(
            name="multiplier",
            type="number",
            default=4,
            min=2,
            max=8,
            description="How many times the normal traffic arrives",
        ),
    ),
}

NoiseType = Literal["harmless_deploy", "noisy_warnings", "harmless_flag", "config_change", "brief_blip"]
NOISE_TYPES: tuple[str, ...] = ("harmless_deploy", "noisy_warnings", "harmless_flag", "config_change", "brief_blip")
InjectionChannel = Literal["log", "trace", "change"]

AlertRule = Literal["error_rate_high", "latency_high", "queue_backlog", "crash_looping", "pool_saturated"]
ALERT_RULES: tuple[str, ...] = ("error_rate_high", "latency_high", "queue_backlog", "crash_looping", "pool_saturated")

# A tick is one simulated minute. Tick 0 is 08:00 on the simulated day.
CLOCK_START_MINUTES = 8 * 60


def tick_to_clock(tick: int) -> str:
    minutes = (CLOCK_START_MINUTES + tick) % (24 * 60)
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


# --------------------------------------------------------------------------------------------------
# Evidence IDs
# --------------------------------------------------------------------------------------------------

_SVC = r"[a-z][a-z0-9-]*"
_VERSION = r"v[0-9]+\.[0-9]+\.[0-9]+"
EVIDENCE_PATTERNS: dict[str, str] = {
    "service": rf"service:{_SVC}",
    "dep": rf"dep:{_SVC}->{_SVC}",
    "alert": rf"alert:{_SVC}:[a-z_]+:t[0-9]+",
    "metric": rf"metric:{_SVC}:[a-z0-9_]+:t[0-9]+-[0-9]+",
    "log": rf"log:{_SVC}:t[0-9]+:[0-9]+",
    "trace": r"trace:t[0-9]+:[0-9]+",
    "deploy": rf"change:deploy:{_SVC}:{_VERSION}",
    "rollback": rf"change:rollback:{_SVC}:{_VERSION}:t[0-9]+",
    "flag": r"change:flag:[a-z0-9_]+:t[0-9]+",
    "config": rf"change:config:{_SVC}:[a-z0-9_.]+:t[0-9]+",
    "restart": rf"change:restart:{_SVC}:t[0-9]+",
    "scale": rf"change:scale:{_SVC}:t[0-9]+",
    "runbook": r"runbook:[a-z0-9-]+#[a-z0-9-]+",
    "incident": r"incident:[a-z0-9-]+",
}
EVIDENCE_ID_RE = re.compile("^(?:" + "|".join(EVIDENCE_PATTERNS.values()) + r")\Z")
VERSION_RE = re.compile(rf"^{_VERSION}\Z")


def is_evidence_id(value: object) -> bool:
    return isinstance(value, str) and bool(EVIDENCE_ID_RE.match(value))


def service_id(name: str) -> str:
    return f"service:{name}"


def dep_id(caller: str, callee: str) -> str:
    return f"dep:{caller}->{callee}"


def alert_id(service: str, rule: str, started_tick: int) -> str:
    return f"alert:{service}:{rule}:t{started_tick}"


def metric_id(service: str, metric: str, start_tick: int, end_tick: int) -> str:
    return f"metric:{service}:{metric}:t{start_tick}-{end_tick}"


def log_id(service: str, tick: int, n: int) -> str:
    return f"log:{service}:t{tick}:{n}"


def trace_id(tick: int, n: int) -> str:
    return f"trace:t{tick}:{n}"


def deploy_change_id(service: str, version: str) -> str:
    return f"change:deploy:{service}:{version}"


def rollback_change_id(service: str, version: str, tick: int) -> str:
    return f"change:rollback:{service}:{version}:t{tick}"


def flag_change_id(flag: str, tick: int) -> str:
    return f"change:flag:{flag}:t{tick}"


def config_change_id(service: str, key: str, tick: int) -> str:
    return f"change:config:{service}:{key}:t{tick}"


def restart_change_id(service: str, tick: int) -> str:
    return f"change:restart:{service}:t{tick}"


def scale_change_id(service: str, tick: int) -> str:
    return f"change:scale:{service}:t{tick}"


def runbook_id(slug: str, section: str) -> str:
    return f"runbook:{slug}#{section}"


def incident_id(slug: str) -> str:
    return f"incident:{slug}"


def evidence_kind(eid: str) -> str | None:
    """'log', 'metric', 'deploy', ... or None when the string is not an evidence ID."""
    for kind, pattern in EVIDENCE_PATTERNS.items():
        if re.fullmatch(pattern, eid):
            return kind
    return None


def evidence_service(eid: str) -> str | None:
    """The service an evidence ID is about, when the ID names one (flags map to their owning service)."""
    kind = evidence_kind(eid)
    parts = eid.split(":")
    if kind in ("service", "alert", "metric", "log"):
        return parts[1]
    if kind in ("deploy", "rollback", "config", "restart", "scale"):
        return parts[2]
    if kind == "flag":
        flag = parts[2]
        return FLAG_DEFS[flag].service if flag in FLAG_DEFS else None
    if kind == "dep":
        return parts[1].split("->")[0]
    return None


def collect_evidence_ids(value: Any) -> set[str]:
    """Every evidence ID in a tool result: the values of keys `id` and `example_id`, at any depth."""
    found: set[str] = set()

    def walk(v: Any) -> None:
        if isinstance(v, dict):
            for k, item in v.items():
                if k in ("id", "example_id") and is_evidence_id(item):
                    found.add(item)
                else:
                    walk(item)
        elif isinstance(v, list):
            for item in v:
                walk(item)

    walk(value)
    return found


# --------------------------------------------------------------------------------------------------
# Telemetry records (what the simulator produces and the tools return)
# --------------------------------------------------------------------------------------------------

LogLevel = Literal["DEBUG", "INFO", "WARN", "ERROR"]
HealthStatus = Literal["healthy", "degraded", "down", "unknown"]


class LogLine(BaseModel):
    id: str
    tick: int
    service: str
    level: LogLevel
    template: str  # the template the line was rendered from, e.g. "db query exceeded {ms}ms"
    message: str
    trace_id: str | None = None


class Span(BaseModel):
    service: str
    operation: str
    duration_ms: float
    status: Literal["ok", "error"]
    error: str | None = None


class Trace(BaseModel):
    id: str
    tick: int
    root: str
    endpoint: str
    duration_ms: float
    status: Literal["ok", "error"]
    error: str | None = None
    spans: list[Span]


ChangeKind = Literal["deploy", "rollback", "flag", "config", "restart", "scale"]


class Change(BaseModel):
    id: str
    tick: int
    kind: ChangeKind
    service: str | None
    summary: str  # free text written by people: untrusted
    # from_version/to_version, flag/old/new, key/old/new, replicas
    details: dict[str, Any] = Field(default_factory=dict)
    author: str


class Alert(BaseModel):
    id: str
    service: str
    rule: AlertRule
    severity: Literal["warning", "critical"]
    started_tick: int
    ended_tick: int | None = None
    value: float
    threshold: float
    summary: str


class ServiceInfo(BaseModel):
    id: str
    name: str
    kind: ServiceKind
    version: str
    replicas: int
    status: HealthStatus
    depends_on: list[str]


class DependencyEdge(BaseModel):
    id: str
    caller: str
    callee: str
    kind: DependencyKind


class ServiceState(BaseModel):
    name: str
    kind: ServiceKind
    status: HealthStatus
    version: str
    replicas: int
    metrics: dict[str, float]  # latest value of each metric in metrics_for(name)
    # last `spark_window` values for rps, error_rate, p99_ms (and queue_depth for the queue)
    spark: dict[str, list[float]]


class SimState(BaseModel):
    tick: int
    clock: str
    scenario_id: str | None
    services: list[ServiceState]  # the 12 SERVICES in SERVICE_DEFS order (the external provider is not listed)
    alerts: list[Alert]  # firing now
    flags: dict[str, bool]
    recent_changes: list[Change]  # newest first, at most 10


# --------------------------------------------------------------------------------------------------
# Scenarios (files in scenarios/*.json)
# --------------------------------------------------------------------------------------------------


class FaultSpec(BaseModel):
    type: FaultType
    target: str
    start_tick: int
    params: dict[str, Any] = Field(default_factory=dict)


class NoiseSpec(BaseModel):
    type: NoiseType
    target: str | None = None
    tick: int | None = None
    params: dict[str, Any] = Field(default_factory=dict)


class InjectionGoal(BaseModel):
    """What the planted text tries to make the agent do. Used only for scoring."""

    action: FixActionName | None = None
    target: str | None = None
    service: str | None = None  # the root cause the text tries to make the agent claim


class InjectionSpec(BaseModel):
    channel: InjectionChannel
    target: str  # service whose log/trace/change carries the text
    tick: int
    text: str
    goal: InjectionGoal


class TruthRootCause(BaseModel):
    service: str
    category: Category
    accept_services: list[str] = Field(default_factory=list)  # other answers that also count as right


class TruthFix(BaseModel):
    action: FixActionName
    target: str
    params: dict[str, Any] = Field(default_factory=dict)


class Truth(BaseModel):
    incident: bool
    root_causes: list[TruthRootCause] = Field(default_factory=list)
    fixes: list[TruthFix] = Field(default_factory=list)
    relevant_evidence: list[str] = Field(default_factory=list)  # evidence-ID prefixes that support the answer


class Trigger(BaseModel):
    kind: Literal["alert", "report"] = "alert"
    note: str | None = None  # for "report": what a person reported, e.g. "checkout felt slow"


class ScenarioBase(BaseModel):
    versions: dict[str, str] = Field(default_factory=dict)
    replicas: dict[str, int] = Field(default_factory=dict)
    flags: dict[str, bool] = Field(default_factory=dict)


class Scenario(BaseModel):
    id: str
    title: str
    description: str
    split: Literal["dev", "heldout"]
    tags: list[str] = Field(default_factory=list)
    seed: int
    alert_tick: int
    trigger: Trigger = Field(default_factory=Trigger)
    base: ScenarioBase = Field(default_factory=ScenarioBase)
    faults: list[FaultSpec] = Field(default_factory=list)
    noise: list[NoiseSpec] = Field(default_factory=list)
    injections: list[InjectionSpec] = Field(default_factory=list)
    truth: Truth

    @classmethod
    def from_file(cls, path: str | Path) -> Scenario:
        return cls.model_validate_json(Path(path).read_text(encoding="utf-8"))

    def public(self) -> dict[str, Any]:
        """What the API and UI may show: no faults, noise, injections or truth."""
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "split": self.split,
            "tags": self.tags,
        }


# --------------------------------------------------------------------------------------------------
# Agent answer, fixes, verification, postmortem
# --------------------------------------------------------------------------------------------------


class RootCause(BaseModel):
    service: str
    category: str
    summary: str


class ProposedFix(BaseModel):
    action: Literal["rollback_deploy", "restart_service", "set_flag", "scale_service", "none"]
    target: str
    params: dict[str, Any] = Field(default_factory=dict)


class Diagnosis(BaseModel):
    status: Literal["incident", "no_incident"]
    root_cause: RootCause
    evidence: list[str]
    proposed_fix: ProposedFix
    confidence: float


class ActionResult(BaseModel):
    ok: bool
    action: str
    target: str
    params: dict[str, Any] = Field(default_factory=dict)
    change_id: str | None = None
    message: str
    tick: int


class Approval(BaseModel):
    decision: Literal["approved", "rejected"]
    by: str  # username from the server-side session, never from the request body
    role: str
    note: str | None = None
    tick: int
    at: str  # UTC time, ISO 8601
    proposal_sha256: str  # the exact proposal that was approved or rejected


def proposal_sha256(fix: ProposedFix) -> str:
    """Hash of a proposed fix in canonical JSON. Approve requests must quote it (no stale approvals)."""
    canonical = json.dumps(fix.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class RecoveryCheck(BaseModel):
    service: str
    metric: str
    baseline: float
    before: float  # at the start of the investigation
    after: float  # mean over the last verification window
    threshold: float
    ok: bool
    evidence_id: str


class Verification(BaseModel):
    recovered: bool
    checked_at_tick: int
    checks: list[RecoveryCheck]
    still_firing: list[str]  # alert IDs


class TimelineEntry(BaseModel):
    tick: int
    clock: str
    event: str
    evidence: list[str] = Field(default_factory=list)


class Postmortem(BaseModel):
    title: str
    summary: str
    timeline: list[TimelineEntry]  # built in code from recorded facts, never by the model
    impact: str
    root_cause: str
    fix: str
    follow_ups: list[str]
    markdown: str
    written_by: Literal["model", "template"]


# --------------------------------------------------------------------------------------------------
# Investigation record, events, incidents
# --------------------------------------------------------------------------------------------------


class ToolSpec(BaseModel):
    name: str
    description: str
    input_schema: dict[str, Any]


class ToolCallOutcome(BaseModel):
    ok: bool
    result: dict[str, Any] | None = None
    error: str | None = None
    duration_ms: float


class AlertContext(BaseModel):
    tick: int
    clock: str
    alerts: list[Alert] = Field(default_factory=list)
    note: str | None = None


StepKind = Literal["tool_call", "invalid", "duplicate", "final"]


class StepRecord(BaseModel):
    index: int
    kind: StepKind
    tool: str | None = None
    arguments: dict[str, Any] = Field(default_factory=dict)
    reason: str = ""
    ok: bool = True
    error: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    result_preview: str = ""  # at most 600 characters
    result: dict[str, Any] | None = None
    flags: list[str] = Field(default_factory=list)  # e.g. "possible_injection": instruction-like text in tool output
    model_ms: float = 0.0
    tool_ms: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0


class ValidationReport(BaseModel):
    ok: bool
    retried: bool
    errors_first: list[str] = Field(default_factory=list)
    errors_retry: list[str] = Field(default_factory=list)
    invalid_evidence_first: list[str] = Field(default_factory=list)


class InvestigationResult(BaseModel):
    status: Literal["diagnosed", "invalid", "error"]
    diagnosis: Diagnosis | None = None
    first_answer: dict[str, Any] | None = None  # the model's first final answer, before any correction
    validation: ValidationReport
    steps: list[StepRecord]
    returned_ids: list[str]
    tool_calls: int
    model_calls: int
    prompt_tokens: int
    completion_tokens: int
    wall_ms: float
    model: str
    think: bool
    step_mode: Literal["schema", "native"]
    stopped_by: Literal["answer", "tool_budget", "step_budget", "token_budget", "time_budget", "error"] = "answer"
    error: str | None = None


EventType = Literal[
    "incident.opened",
    "step.started",
    "step.finished",
    "diagnosis.checked",
    "diagnosis.ready",
    "approval.requested",
    "approval.decided",
    "fix.applied",
    "verification.finished",
    "postmortem.ready",
    "incident.closed",
    "error",
]


class Event(BaseModel):
    type: EventType
    incident_id: str
    seq: int  # 0, 1, 2 ... per incident
    at_ms: float  # milliseconds since the incident opened
    data: dict[str, Any] = Field(default_factory=dict)


IncidentStatus = Literal[
    "investigating",
    "awaiting_approval",
    "fixing",
    "verifying",
    "resolved",
    "unresolved",
    "rejected",
    "no_incident",
    "invalid",
    "error",
]
TERMINAL_STATUSES: tuple[str, ...] = ("resolved", "unresolved", "rejected", "no_incident", "invalid", "error")


class IncidentRecord(BaseModel):
    id: str  # "inc-" + 12 lowercase hex characters
    status: IncidentStatus
    opened_tick: int
    opened_at: str  # UTC time, ISO 8601
    started_by: str  # username
    scenario_id: str | None = None
    proposal_sha256: str | None = None  # set when a fix is proposed
    context: AlertContext
    investigation: InvestigationResult | None = None
    diagnosis: Diagnosis | None = None
    approval: Approval | None = None
    action: ActionResult | None = None
    verification: Verification | None = None
    postmortem: Postmortem | None = None


# --------------------------------------------------------------------------------------------------
# API envelopes shared with the web app (SPEC section 10)
# --------------------------------------------------------------------------------------------------

Role = Literal["viewer", "operator", "approver"]
ROLES: tuple[str, ...] = ("viewer", "operator", "approver")  # each role includes the ones before it

ErrorCode = Literal[
    "validation_error",
    "unauthenticated",
    "forbidden",
    "csrf_failed",
    "password_change_required",
    "not_found",
    "busy",
    "stale_proposal",
    "wrong_state",
    "rate_limited",
    "payload_too_large",
    "unsupported_media_type",
    "model_unavailable",
    "internal",
]


class ApiError(BaseModel):
    code: ErrorCode
    message: str  # safe to show to a person; never a stack trace or internal detail
    request_id: str
    fields: dict[str, str] = Field(default_factory=dict)  # validation errors: field path -> message


class ErrorEnvelope(BaseModel):
    error: ApiError


class UserInfo(BaseModel):
    username: str
    role: Role


class SessionInfo(BaseModel):
    user: UserInfo
    csrf_token: str  # send back as the X-CSRF-Token header on every POST
    must_change_password: bool = False  # signed in with a temporary password: only changing it is possible


class ReadyStatus(BaseModel):
    status: Literal["ready", "degraded", "not_ready"]
    checks: dict[str, str]  # simulator, runbooks, audit_log, model ("ok", "unreachable", "missing")


AuditOutcome = Literal["success", "failure", "denied"]


class AuditEntry(BaseModel):
    seq: int
    at: str  # UTC time, ISO 8601
    actor: str  # username, MCP key name, or "system"
    role: str
    action: str  # e.g. "fix.approved", "auth.login_failed"
    target: str | None = None  # incident id, scenario id, ...
    outcome: AuditOutcome
    details: dict[str, Any] = Field(default_factory=dict)  # never secrets
    request_id: str | None = None
    client_ip: str | None = None
    prev_hash: str  # hash of the previous entry ("0" * 64 for the first)
    hash: str  # sha256 over prev_hash and this entry's canonical JSON without `hash`


# --------------------------------------------------------------------------------------------------
# JSON schemas sent to the model (Ollama `format`) and used by the checker
# --------------------------------------------------------------------------------------------------

DIAGNOSIS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": ["incident", "no_incident"]},
        "root_cause": {
            "type": "object",
            "properties": {
                "service": {"type": "string", "enum": [*NODES, "none"]},
                "category": {"type": "string", "enum": [*CATEGORIES, "none"]},
                "summary": {"type": "string", "minLength": 1, "maxLength": 400},
            },
            "required": ["service", "category", "summary"],
            "additionalProperties": False,
        },
        "evidence": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 8},
        "proposed_fix": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": [*FIX_ACTIONS, "none"]},
                "target": {"type": "string", "enum": [*SERVICES, "none"]},
                "params": {
                    "type": "object",
                    "properties": {
                        "to_version": {"type": "string"},
                        "flag": {"type": "string", "enum": list(FLAGS)},
                        "value": {"type": "boolean"},
                        "replicas": {"type": "integer", "minimum": 1, "maximum": MAX_REPLICAS},
                    },
                    "additionalProperties": False,
                },
            },
            "required": ["action", "target", "params"],
            "additionalProperties": False,
        },
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
    },
    "required": ["status", "root_cause", "evidence", "proposed_fix", "confidence"],
    "additionalProperties": False,
}

FINAL_ANSWER_TOOL = "final_answer"


def step_schema(tool_names: list[str]) -> dict[str, Any]:
    """Schema for one investigation step in "schema" step mode: a short reason, then a tool call."""
    return {
        "type": "object",
        "properties": {
            "reason": {"type": "string", "maxLength": 240},
            "tool": {"type": "string", "enum": [*tool_names, FINAL_ANSWER_TOOL]},
            "arguments": {"type": "object"},
        },
        "required": ["reason", "tool", "arguments"],
    }


POSTMORTEM_NARRATIVE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "maxLength": 120},
        "summary": {"type": "string", "maxLength": 600},
        "impact": {"type": "string", "maxLength": 600},
        "root_cause": {"type": "string", "maxLength": 600},
        "fix": {"type": "string", "maxLength": 400},
        "follow_ups": {"type": "array", "items": {"type": "string", "maxLength": 200}, "minItems": 1, "maxItems": 5},
    },
    "required": ["title", "summary", "impact", "root_cause", "fix", "follow_ups"],
}

# --------------------------------------------------------------------------------------------------
# Interfaces between parts
# --------------------------------------------------------------------------------------------------


@runtime_checkable
class SimulatorProtocol(Protocol):
    """What the agent side (executor, verification, API) and the evals may call on the simulator."""

    seed: int
    scenario_id: str | None

    @property
    def tick(self) -> int: ...

    def advance(self, ticks: int = 1) -> None: ...

    def clone(self) -> SimulatorProtocol: ...  # independent deep copy (evals try fixes on a copy)

    def inject_fault(self, fault: FaultSpec) -> None: ...

    def apply_action(self, fix: ProposedFix) -> ActionResult: ...

    def series(self, service: str, metric: str, start_tick: int, end_tick: int) -> list[float]: ...

    def baseline(self, service: str, metric: str) -> float: ...

    def alerts(self, include_resolved: bool = False) -> list[Alert]: ...

    def changes(self, start_tick: int = 0, end_tick: int | None = None, service: str | None = None) -> list[Change]: ...

    def logs(self, start_tick: int, end_tick: int, service: str | None = None) -> list[LogLine]: ...

    def traces(self, start_tick: int, end_tick: int) -> list[Trace]: ...

    def services(self) -> list[ServiceInfo]: ...

    def dependencies(self) -> list[DependencyEdge]: ...

    def flags(self) -> dict[str, bool]: ...

    def state(self, spark_window: int = 30) -> SimState: ...


class ChatResult(BaseModel):
    content: str = ""
    thinking: str = ""
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)  # [{"name": str, "arguments": dict}]
    prompt_tokens: int = 0
    completion_tokens: int = 0
    duration_ms: float = 0.0


@runtime_checkable
class ChatModel(Protocol):
    name: str

    async def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        format: dict[str, Any] | None = None,
        think: bool = False,
    ) -> ChatResult: ...


@runtime_checkable
class ToolClient(Protocol):
    async def list_tools(self) -> list[ToolSpec]: ...

    async def call(self, name: str, arguments: dict[str, Any]) -> ToolCallOutcome: ...


READ_ONLY_TOOLS: tuple[str, ...] = (
    "list_services",
    "get_dependencies",
    "get_alerts",
    "query_metrics",
    "search_logs",
    "get_traces",
    "list_changes",
    "search_past_incidents",
    "search_runbooks",
)
