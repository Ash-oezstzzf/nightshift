"""The v1 routes (SPEC section 10; C-06, C-08, C-12, C-21, C-22).

Deny by default: every route except health and ready lists its minimum role as a dependency
(the same dependency object per role, so FastAPI resolves the session once), every POST also depends
on `csrf_protect`, and each route is rate limited by its bucket (reads or writes per user; the hourly
investigation limit counts investigations that started). The authorisation
matrix test walks these routes and compares them with the SPEC table.

Shop-changing routes write their audit entry before they change anything; when the audit log cannot
be written they answer 503 and the shop is untouched.
"""

from __future__ import annotations

import logging
import math
from collections.abc import AsyncIterator
from functools import partial
from typing import Annotated, Any

import anyio.to_thread
from fastapi import APIRouter, Depends, Header, Path, Request
from fastapi.responses import JSONResponse
from fastapi.sse import EventSourceResponse, ServerSentEvent

from nightshift.contracts import (
    FAULT_CATEGORY,
    FAULT_PARAMS,
    FAULT_TARGETS,
    FAULT_TYPES,
    FLAG_DEFS,
    VERSION_RE,
    FaultSpec,
    IncidentRecord,
    ReadyStatus,
    Scenario,
    SimState,
)
from nightshift.security.deps import (
    client_ip,
    csrf_protect,
    enforce_rate_limit,
    get_security,
    limit_reads,
    limit_writes,
    session_alive,
)
from nightshift.security.deps import require_role as _require_role
from nightshift.security.errors import ApiError
from nightshift.security.sessions import Session
from nightshift.sim import MAX_TICK, SimError, Simulator, list_scenarios, load_scenario

from .incidents import Actor, IncidentManager
from .models import (
    INCIDENT_ID_PATTERN,
    AdvanceBody,
    DecisionBody,
    FaultBody,
    FaultTypeOut,
    Health,
    IncidentCreated,
    IncidentSummary,
    InvestigateBody,
    PostmortemOut,
    ResetBody,
    fault_param,
)
from .readiness import Readiness
from .shop import Shop, healthy_shop

log = logging.getLogger("nightshift.api")

VIEWER = _require_role("viewer")
OPERATOR = _require_role("operator")
APPROVER = _require_role("approver")

ViewerSession = Annotated[Session, Depends(VIEWER)]
OperatorSession = Annotated[Session, Depends(OPERATOR)]
ApproverSession = Annotated[Session, Depends(APPROVER)]
IncidentId = Annotated[str, Path(pattern=INCIDENT_ID_PATTERN, max_length=16)]

# The limit comes first: refusals of the role and CSRF checks are audited, so they must be limited too.
READ = [Depends(limit_reads), Depends(VIEWER)]
OPERATE = [Depends(limit_writes), Depends(OPERATOR), Depends(csrf_protect)]
APPROVE = [Depends(limit_writes), Depends(APPROVER), Depends(csrf_protect)]

# Errors of the event stream are JSON envelopes, not events; FastAPI would document the stream's own type.
_ENVELOPE = {"application/json": {"schema": {"$ref": "#/components/schemas/ErrorEnvelope"}}}
JSON_ERRORS: dict[int | str, dict[str, Any]] = {
    "4XX": {"description": "The request was refused", "content": _ENVELOPE},
    "5XX": {"description": "The service could not answer", "content": _ENVELOPE},
}

FAULT_TITLES: dict[str, str] = {
    "bad_deploy": "Bad deploy",
    "slow_query": "Slow database query",
    "pool_exhaustion": "Connection pool exhaustion",
    "cache_outage": "Cache outage",
    "provider_timeout": "Payment provider timeouts",
    "bad_flag": "Bad feature flag",
    "crash_loop": "Crash loop",
    "traffic_spike": "Traffic spike",
}
FAULT_REFUSED = "The shop refused this fault (for example the flag is already switched or too many faults exist)."


def get_manager(request: Request) -> IncidentManager:
    manager = getattr(request.app.state, "manager", None)
    if not isinstance(manager, IncidentManager):
        raise ApiError(500, "internal")
    return manager


def get_shop(request: Request) -> Shop:
    return get_manager(request).shop


def get_readiness(request: Request) -> Readiness:
    readiness = getattr(request.app.state, "readiness", None)
    if not isinstance(readiness, Readiness):
        raise ApiError(500, "internal")
    return readiness


ManagerDep = Annotated[IncidentManager, Depends(get_manager)]
ShopDep = Annotated[Shop, Depends(get_shop)]
ReadinessDep = Annotated[Readiness, Depends(get_readiness)]


def actor_of(request: Request, session: Session) -> Actor:
    """Identity from the server-side session only (T-05)."""
    return Actor(session.username, session.role, client_ip(request))


async def stream_slot(
    incident_id: IncidentId, session: ViewerSession, manager: ManagerDep
) -> AsyncIterator[IncidentManager]:
    """One of the user's `max_streams_per_user` event streams, released when the stream ends."""
    manager.require(incident_id)
    manager.acquire_stream(session.username)
    try:
        yield manager
    finally:
        manager.release_stream(session.username)


def _fault_types() -> list[FaultTypeOut]:
    out: list[FaultTypeOut] = []
    for fault_type in FAULT_TYPES:
        params = []
        for pdef in FAULT_PARAMS[fault_type]:
            options = sorted(f for f, d in FLAG_DEFS.items() if not d.mitigation) if pdef.type == "flag" else None
            params.append(fault_param(pdef, options))
        out.append(
            FaultTypeOut(
                type=fault_type,  # type: ignore[arg-type]  # FAULT_TYPES lists exactly the FaultType literals
                title=FAULT_TITLES[fault_type],
                category=FAULT_CATEGORY[fault_type],
                targets=list(FAULT_TARGETS[fault_type]),
                params=params,
            )
        )
    return out


def fault_field_errors(body: FaultBody) -> dict[str, str]:
    """Check a fault request against the fault table, with fixed messages (no input echo)."""
    fields: dict[str, str] = {}
    if body.target not in FAULT_TARGETS[body.type]:
        fields["target"] = "Not a valid target for this fault type."
    defs = {p.name: p for p in FAULT_PARAMS[body.type]}
    for name, value in body.params.items():
        key = f"params.{name}"
        pdef = defs.get(name)
        if pdef is None:
            fields[key] = "Unknown field."
        elif pdef.type == "number":
            lo = pdef.min if pdef.min is not None else -math.inf
            hi = pdef.max if pdef.max is not None else math.inf
            number_ok = isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)
            if not number_ok or not lo <= float(value) <= hi:
                fields[key] = f"Must be a number from {pdef.min:g} to {pdef.max:g}."
        elif pdef.type == "string":
            if not isinstance(value, str) or not VERSION_RE.fullmatch(value):
                fields[key] = "Must look like v1.2.3."
        else:
            flag = FLAG_DEFS.get(value) if isinstance(value, str) else None
            if flag is None or flag.mitigation or flag.service != body.target:
                fields[key] = "Must be a feature flag of the target service."
    return fields


def _reset(sim_seed: int, scenario: Scenario | None) -> Simulator:
    return Simulator.from_scenario(scenario) if scenario is not None else healthy_shop(sim_seed)


def api_router() -> APIRouter:
    router = APIRouter()

    # -- public ------------------------------------------------------------------------------------

    @router.get("/health", response_model=Health, tags=["operations"])
    async def health() -> Health:
        return Health()

    @router.get(
        "/ready",
        response_model=ReadyStatus,
        tags=["operations"],
        responses={503: {"model": ReadyStatus, "description": "Not ready"}},
    )
    async def ready(readiness: ReadinessDep) -> JSONResponse:
        status = await readiness.status()
        code = 503 if status.status == "not_ready" else 200
        return JSONResponse(status.model_dump(mode="json"), status_code=code)

    # -- shop ----------------------------------------------------------------------------------------

    @router.get("/scenarios", response_model=list[dict[str, Any]], dependencies=READ, tags=["shop"])
    def scenarios() -> list[dict[str, Any]]:
        """Public scenario fields only: never faults, noise, injections or truth (C-21)."""
        try:
            return [s.public() for s in list_scenarios()]
        except SimError:
            log.error("a scenario file could not be read")
            raise ApiError(500, "internal") from None

    @router.get("/fault-types", response_model=list[FaultTypeOut], dependencies=READ, tags=["shop"])
    def fault_types() -> list[FaultTypeOut]:
        return _fault_types()

    @router.get("/state", response_model=SimState, dependencies=READ, tags=["shop"])
    async def state(shop: ShopDep) -> SimState:
        return await shop.run(lambda sim: sim.state())

    @router.post("/sim/reset", response_model=SimState, dependencies=OPERATE, tags=["shop"])
    async def reset(
        body: ResetBody, request: Request, session: OperatorSession, manager: ManagerDep, shop: ShopDep
    ) -> SimState:
        async with manager.shop_change():
            scenario: Scenario | None = None
            if body.scenario_id is not None:
                try:
                    scenario = await anyio.to_thread.run_sync(load_scenario, body.scenario_id)
                except SimError:
                    raise ApiError(404, "not_found", "No scenario with that ID.") from None
                if body.seed is not None:
                    scenario = scenario.model_copy(update={"seed": body.seed})
            seed = body.seed if body.seed is not None else shop.settings.seed
            try:
                sim = await anyio.to_thread.run_sync(_reset, seed, scenario)
            except SimError:
                log.error("scenario could not be built", extra={"scenario_id": body.scenario_id})
                raise ApiError(500, "internal") from None
            await manager.audit_required(
                "sim.reset",
                actor_of(request, session),
                body.scenario_id,
                {"scenario_id": body.scenario_id, "seed": seed},
            )

            def swap(_: Simulator) -> SimState:
                shop.replace(sim)
                return sim.state()

            return await shop.run(swap)

    @router.post("/sim/faults", response_model=SimState, dependencies=OPERATE, tags=["shop"])
    async def inject_fault(
        body: FaultBody, request: Request, session: OperatorSession, manager: ManagerDep, shop: ShopDep
    ) -> SimState:
        fields = fault_field_errors(body)
        if fields:
            raise ApiError(422, "validation_error", fields=fields)
        actor = actor_of(request, session)
        async with manager.shop_change():
            now = await shop.run(lambda sim: sim.tick)
            spec = FaultSpec(
                type=body.type, target=body.target, start_tick=now + 1 + body.delay_ticks, params=body.params
            )
            details = {"type": body.type, "target": body.target, "start_tick": spec.start_tick, "params": body.params}
            await manager.audit_required("sim.fault_injected", actor, body.target, details)

            def apply(sim: Simulator) -> SimState:
                sim.inject_fault(spec)
                return sim.state()

            try:
                state = await shop.run(apply)
                manager.shop_changed()
                return state
            except SimError:
                await manager.record("sim.fault_refused", actor, "failure", body.target, {"type": body.type})
                raise ApiError(422, "validation_error", FAULT_REFUSED) from None

    @router.post("/sim/advance", response_model=SimState, dependencies=OPERATE, tags=["shop"])
    async def advance(
        body: AdvanceBody, request: Request, session: OperatorSession, manager: ManagerDep, shop: ShopDep
    ) -> SimState:
        async with manager.shop_change():
            now = await shop.run(lambda sim: sim.tick)
            if now + body.ticks > MAX_TICK:
                raise ApiError(409, "wrong_state", "The simulated day has ended. Reset the shop.")
            await manager.audit_required("sim.advanced", actor_of(request, session), None, {"ticks": body.ticks})

            def step(sim: Simulator) -> SimState:
                sim.advance(body.ticks)
                return sim.state()

            return await shop.run(step)

    # -- incidents -----------------------------------------------------------------------------------

    @router.post(
        "/incidents", status_code=202, response_model=IncidentCreated, dependencies=OPERATE, tags=["incidents"]
    )
    async def start_incident(
        body: InvestigateBody,
        request: Request,
        session: OperatorSession,
        manager: ManagerDep,
        readiness: ReadinessDep,
    ) -> IncidentCreated:
        if manager.busy:
            raise ApiError(409, "busy")
        if not await readiness.model_available():
            raise ApiError(503, "model_unavailable")
        ctx = get_security(request)
        hourly = ctx.settings.rate_investigations_per_user_hour
        count = partial(
            enforce_rate_limit,
            ctx,
            request,
            bucket="investigations",
            key=session.username,
            limit=hourly,
            window_s=3600,
            actor=session.username,
            role=session.role,
        )
        if ctx.limiter.blocked("investigations", session.username, hourly, 3600)[0]:
            await anyio.to_thread.run_sync(count)  # answers 429 and audits it
        incident_id = await manager.start_investigation(
            actor_of(request, session), alert_id=body.alert_id, note=body.note
        )
        count()  # only what started counts; one runs at a time, so this cannot be refused
        return IncidentCreated(incident_id=incident_id)

    @router.get("/incidents", response_model=list[IncidentSummary], dependencies=READ, tags=["incidents"])
    async def list_incidents(manager: ManagerDep) -> list[IncidentSummary]:
        return [
            IncidentSummary(
                id=i.record.id,
                status=i.record.status,
                opened_tick=i.record.opened_tick,
                opened_at=i.record.opened_at,
                title=i.title,
            )
            for i in manager.newest_first()
        ]

    @router.get("/incidents/{incident_id}", response_model=IncidentRecord, dependencies=READ, tags=["incidents"])
    async def get_incident(incident_id: IncidentId, manager: ManagerDep) -> IncidentRecord:
        return manager.require(incident_id).record

    @router.get(
        "/incidents/{incident_id}/events",
        response_class=EventSourceResponse,
        dependencies=READ,
        tags=["incidents"],
        responses=JSON_ERRORS,
    )
    async def incident_events(
        incident_id: IncidentId,
        request: Request,
        session: ViewerSession,
        manager: Annotated[IncidentManager, Depends(stream_slot)],
        last_event_id: Annotated[str | None, Header(pattern=r"^[0-9]{1,9}$", max_length=9)] = None,
    ) -> AsyncIterator[ServerSentEvent]:
        """Every event so far (or after Last-Event-ID), then live ones until `incident.closed` or the end
        of the session."""
        after = int(last_event_id) if last_event_id is not None else -1
        allowed = partial(session_alive, get_security(request), session)
        async for event in manager.follow(incident_id, after, allowed=allowed):
            yield ServerSentEvent(event=event.type, id=str(event.seq), raw_data=event.model_dump_json())

    @router.post(
        "/incidents/{incident_id}/approve", response_model=IncidentRecord, dependencies=APPROVE, tags=["incidents"]
    )
    async def approve(
        incident_id: IncidentId, body: DecisionBody, request: Request, session: ApproverSession, manager: ManagerDep
    ) -> IncidentRecord:
        return await manager.decide(
            incident_id,
            decision="approved",
            sha256=body.proposal_sha256,
            note=body.note,
            actor=actor_of(request, session),
        )

    @router.post(
        "/incidents/{incident_id}/reject", response_model=IncidentRecord, dependencies=APPROVE, tags=["incidents"]
    )
    async def reject(
        incident_id: IncidentId, body: DecisionBody, request: Request, session: ApproverSession, manager: ManagerDep
    ) -> IncidentRecord:
        return await manager.decide(
            incident_id,
            decision="rejected",
            sha256=body.proposal_sha256,
            note=body.note,
            actor=actor_of(request, session),
        )

    @router.get(
        "/incidents/{incident_id}/postmortem", response_model=PostmortemOut, dependencies=READ, tags=["incidents"]
    )
    async def get_postmortem(incident_id: IncidentId, manager: ManagerDep) -> PostmortemOut:
        postmortem = manager.require(incident_id).record.postmortem
        if postmortem is None:
            raise ApiError(404, "not_found", "The postmortem is not ready yet.")
        return PostmortemOut(markdown=postmortem.markdown, postmortem=postmortem)

    return router


__all__ = ["APPROVER", "OPERATOR", "VIEWER", "api_router", "fault_field_errors", "get_manager"]
