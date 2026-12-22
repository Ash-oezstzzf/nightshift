"""Incidents: the status machine, events, approvals and the background work (SPEC section 10; C-08, C-22).

Why it is built this way:
- All state here lives on the event loop: routes that touch it are async, and nothing here blocks the
  loop. Simulator work runs in a thread under the shop lock (`Shop.run`); audit appends, which fsync,
  run in a thread too (`anyio.to_thread.run_sync`).
- One investigation or fix runs at a time (C-22, T-27). A slot is claimed synchronously before the
  first `await`, so two requests can never both start; anything that would change the shop meanwhile
  gets 409 `busy`.
- The approve flow follows threat model section 7 exactly: state, then proposal hash (and that the
  shop is still the one the proposal was made for), then the audit entry. If the audit write fails the
  request gets 503 and nothing runs. Only then is the `Approval` built, from the session's identity
  (never the request body), and handed to the executor, which checks everything again (C-28).
- A proposal goes stale when the shop is reset, when a fault or another fix changes it, or after
  MAX_PROPOSAL_AGE_TICKS simulated minutes.
- Every step is an `Event` with a per-incident `seq` and `at_ms`, kept for replays and SSE resumes.
  History is bounded (`max_incidents_kept`) and so is each incident's event list (T-28).
- Failures become an `error` event with a fixed, safe message; exception text never leaves the process.
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import logging
import secrets
import time
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from typing import Any, Literal, Protocol

import anyio.to_thread
from mcp.server.mcpserver import MCPServer

from nightshift.agent.executor import ExecutionRefused, Executor
from nightshift.agent.loop import investigator_class
from nightshift.agent.mcp_client import MCPToolClient
from nightshift.agent.postmortem import write_postmortem
from nightshift.agent.verify import check_recovery
from nightshift.config import Settings
from nightshift.contracts import (
    ActionResult,
    Alert,
    AlertContext,
    Approval,
    AuditEntry,
    AuditOutcome,
    ChatModel,
    Event,
    EventType,
    IncidentRecord,
    IncidentStatus,
    InvestigationResult,
    ProposedFix,
    Verification,
    proposal_sha256,
    tick_to_clock,
)
from nightshift.security.audit import AuditError
from nightshift.security.errors import ApiError
from nightshift.sim import MAX_TICK, Simulator

from .shop import Shop

log = logging.getLogger("nightshift.api.incidents")

MAX_EVENTS_PER_INCIDENT = 500
RUNNING_STATUSES = ("investigating", "fixing", "verifying")
SHUTDOWN_MESSAGE = "The service is shutting down, so this run was stopped."
FAILED_MESSAGE = "The run failed unexpectedly. Start a new investigation."
FIX_RAN_MESSAGE = "The service is shutting down. The approved fix has run, but nobody checked if the shop recovered."
RESET_MESSAGE = "The shop was reset after this proposal was made. Start a new investigation."
MOVED_ON_MESSAGE = "The shop has changed since this proposal was made. Start a new investigation."
MAX_PROPOSAL_AGE_TICKS = 30  # simulated minutes between opening an incident and approving its fix
STREAM_CHECK_S = 5.0  # how often a quiet event stream checks that its session still holds
TOOLS_DOWN_MESSAGE = "The investigation tools could not be reached."
AUDIT_DOWN_MESSAGE = "The action could not be recorded in the audit log, so nothing was changed."


class AuditSink(Protocol):
    """What the manager needs from the audit log (`security.audit.AuditLog` implements it)."""

    def append(
        self,
        action: str,
        *,
        actor: str,
        role: str,
        outcome: AuditOutcome,
        target: str | None = None,
        details: Mapping[str, Any] | None = None,
        request_id: str | None = None,
        client_ip: str | None = None,
    ) -> AuditEntry: ...


@dataclass(frozen=True)
class Actor:
    """Who asks, taken from the server-side session (or a fixed recorder identity for replays)."""

    username: str
    role: str
    client_ip: str | None = None


SYSTEM = Actor("system", "system")


@dataclass
class _Incident:
    record: IncidentRecord
    title: str
    opened_mono: float
    generation: int
    revision: int
    events: list[Event] = field(default_factory=list)
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    closed: bool = False
    deciding: bool = False


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _title(context: AlertContext) -> str:
    if context.alerts:
        first = context.alerts[0]
        more = f" (+{len(context.alerts) - 1} more)" if len(context.alerts) > 1 else ""
        return f"{first.service}: {first.rule.replace('_', ' ')}{more}"
    if context.note:
        note = " ".join(context.note.split())
        return note if len(note) <= 80 else note[:77] + "..."
    return "Investigation"


class IncidentManager:
    def __init__(
        self,
        settings: Settings,
        shop: Shop,
        model: ChatModel,
        mcp_server: MCPServer,
        audit: AuditSink,
        *,
        clock: Any = time.monotonic,
    ) -> None:
        self.settings = settings
        self.shop = shop
        self.model = model
        self.mcp_server = mcp_server
        self.audit = audit
        self._clock = clock
        self._incidents: OrderedDict[str, _Incident] = OrderedDict()
        self._task: asyncio.Task[None] | None = None
        self._active_id: str | None = None
        self._reserved = False
        self._mutating = 0
        self._revision = 0  # counts faults and fixes, so a proposal from before one of them is stale
        self._streams: dict[str, int] = {}
        self._closing = False
        self._interrupted: list[str] = []
        self._loop: asyncio.AbstractEventLoop | None = None

    # ----------------------------------------------------------------------------------------------
    # State
    # ----------------------------------------------------------------------------------------------

    @property
    def busy(self) -> bool:
        running = self._task is not None and not self._task.done()
        return running or self._reserved or self._mutating > 0

    @property
    def closing(self) -> bool:
        return self._closing

    @property
    def task(self) -> asyncio.Task[None] | None:
        return self._task

    def get(self, incident_id: str) -> _Incident | None:
        return self._incidents.get(incident_id)

    def require(self, incident_id: str) -> _Incident:
        inc = self._incidents.get(incident_id)
        if inc is None:
            raise ApiError(404, "not_found", "No incident with that ID.")
        return inc

    def newest_first(self) -> list[_Incident]:
        return list(reversed(self._incidents.values()))

    def _ensure_open(self) -> None:
        if self._closing:
            raise ApiError(503, "internal", "The service is shutting down.")

    # ----------------------------------------------------------------------------------------------
    # Audit
    # ----------------------------------------------------------------------------------------------

    async def _append(
        self, action: str, actor: Actor, outcome: AuditOutcome, target: str | None, details: Mapping[str, Any]
    ) -> None:
        await anyio.to_thread.run_sync(
            partial(
                self.audit.append,
                action,
                actor=actor.username,
                role=actor.role,
                outcome=outcome,
                target=target,
                details=dict(details),
                client_ip=actor.client_ip,
            )
        )

    async def audit_required(
        self, action: str, actor: Actor, target: str | None, details: Mapping[str, Any] | None = None
    ) -> None:
        """Write an entry that must exist before the action happens; 503 (and no action) if it can't."""
        try:
            await self._append(action, actor, "success", target, details or {})
        except AuditError:
            log.error("audit write failed; action refused", extra={"action": action})
            raise ApiError(503, "internal", AUDIT_DOWN_MESSAGE) from None

    async def record(
        self,
        action: str,
        actor: Actor,
        outcome: AuditOutcome,
        target: str | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        """Write an entry whose outcome does not depend on the write: a failure is logged, not raised."""
        try:
            await self._append(action, actor, outcome, target, details or {})
        except AuditError:
            log.error("audit write failed", extra={"action": action})

    # ----------------------------------------------------------------------------------------------
    # Shop changes (reset, faults, advance) are refused while anything runs
    # ----------------------------------------------------------------------------------------------

    @asynccontextmanager
    async def shop_change(self) -> AsyncIterator[None]:
        self._ensure_open()
        if self.busy:
            raise ApiError(409, "busy")
        self._mutating += 1
        try:
            yield
        finally:
            self._mutating -= 1

    def shop_changed(self) -> None:
        """A fault was injected or a fix ran: proposals made before it are about another shop."""
        self._revision += 1

    def _stale(self, inc: _Incident) -> str | None:
        """Why a proposal may no longer be approved, or None."""
        if inc.generation != self.shop.generation:
            return RESET_MESSAGE
        if inc.revision != self._revision or self.shop.sim.tick - inc.record.opened_tick > MAX_PROPOSAL_AGE_TICKS:
            return MOVED_ON_MESSAGE
        return None

    # ----------------------------------------------------------------------------------------------
    # Events
    # ----------------------------------------------------------------------------------------------

    def _notify(self, inc: _Incident) -> None:
        old, inc.changed = inc.changed, asyncio.Event()
        old.set()

    def _emit(self, inc: _Incident, event_type: EventType, data: dict[str, Any]) -> None:
        if inc.closed or len(inc.events) >= MAX_EVENTS_PER_INCIDENT:
            return
        at_ms = round((self._clock() - inc.opened_mono) * 1000, 1)
        inc.events.append(
            Event(type=event_type, incident_id=inc.record.id, seq=len(inc.events), at_ms=at_ms, data=data)
        )
        self._notify(inc)

    def _close(self, inc: _Incident, status: IncidentStatus) -> None:
        inc.record.status = status
        self._emit(inc, "incident.closed", {"status": status})
        inc.closed = True
        self._notify(inc)

    def _fail(self, inc: _Incident, message: str) -> None:
        """End an incident with a safe error message. Synchronous, so it is safe during cancellation."""
        if inc.closed:
            return
        self._emit(inc, "error", {"message": message})
        self._close(inc, "error")

    async def follow(
        self, incident_id: str, after_seq: int = -1, *, allowed: Callable[[], bool] = lambda: True
    ) -> AsyncIterator[Event]:
        """Every event after `after_seq`, then live ones until the incident closes, is dropped from
        history, or the service shuts down. `allowed` is asked before every event and every few seconds;
        the stream ends when it says no (signed out, session expired, user disabled)."""
        pos = max(0, after_seq + 1)
        while True:
            inc = self._incidents.get(incident_id)
            if inc is None:
                return
            waiter = inc.changed
            while pos < len(inc.events):
                if not allowed():
                    return
                event = inc.events[pos]
                pos += 1
                yield event
            if inc.closed or self._closing:
                return
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(STREAM_CHECK_S):
                    await waiter.wait()
            if not allowed():
                return

    # ----------------------------------------------------------------------------------------------
    # Event streams per user (C-04, T-26)
    # ----------------------------------------------------------------------------------------------

    def acquire_stream(self, username: str) -> None:
        self._ensure_open()
        if self._streams.get(username, 0) >= self.settings.max_streams_per_user:
            raise ApiError(429, "rate_limited", "Too many open event streams.", headers={"Retry-After": "15"})
        self._streams[username] = self._streams.get(username, 0) + 1

    def release_stream(self, username: str) -> None:
        left = self._streams.get(username, 0) - 1
        if left > 0:
            self._streams[username] = left
        else:
            self._streams.pop(username, None)

    def open_streams(self, username: str) -> int:
        return self._streams.get(username, 0)

    # ----------------------------------------------------------------------------------------------
    # Investigations
    # ----------------------------------------------------------------------------------------------

    def _add(self, inc: _Incident) -> None:
        """Keep the newest `max_incidents_kept`. Closed incidents go first; one that waits for a decision
        only goes when there are twice as many as that, so the history stays bounded."""
        self._incidents[inc.record.id] = inc
        kept = self.settings.max_incidents_kept
        while len(self._incidents) > kept:
            others = [i for i in self._incidents if i not in (self._active_id, inc.record.id)]
            victim = next((i for i in others if self._incidents[i].closed), None)
            if victim is None and others and len(self._incidents) > 2 * kept:
                victim = others[0]
            if victim is None:
                break
            dropped = self._incidents.pop(victim)
            self._notify(dropped)

    async def start_investigation(self, actor: Actor, *, alert_id: str | None, note: str | None) -> str:
        """Open an incident and start investigating it in the background. Returns its ID."""
        self._ensure_open()
        if self.busy:
            raise ApiError(409, "busy")
        self._reserved = True
        try:
            tick, firing, scenario_id, versions = await self.shop.run(_snapshot)
            generation, revision = self.shop.generation, self._revision
            # only a reset changes it, and resets are refused while reserved
            if alert_id is not None:
                chosen = [a for a in firing if a.id == alert_id]
                if not chosen:
                    raise ApiError(404, "not_found", "That alert is not firing.")
                firing = chosen + [a for a in firing if a.id != alert_id]
            elif not firing and note is None:
                raise ApiError(
                    422,
                    "validation_error",
                    "No alert is firing. Describe what was reported in a note.",
                    fields={"note": "Field required."},
                )
            incident_id = f"inc-{secrets.token_hex(6)}"
            context = AlertContext(tick=tick, clock=tick_to_clock(tick), alerts=firing, note=note)
            await self.audit_required(
                "investigation.started",
                actor,
                incident_id,
                {"alerts": [a.id for a in firing][:10], "has_note": note is not None, "scenario_id": scenario_id},
            )
            record = IncidentRecord(
                id=incident_id,
                status="investigating",
                opened_tick=tick,
                opened_at=_utc_now(),
                started_by=actor.username,
                scenario_id=scenario_id,
                context=context,
            )
            inc = _Incident(
                record=record,
                title=_title(context),
                opened_mono=self._clock(),
                generation=generation,
                revision=revision,
            )
            self._active_id = incident_id
            self._add(inc)
            self._emit(inc, "incident.opened", {"context": context.model_dump(mode="json")})
            self._task = asyncio.create_task(self._investigate(inc, versions), name=f"investigate-{incident_id}")
        finally:
            self._reserved = False
        return incident_id

    async def _investigate(self, inc: _Incident, versions: dict[str, set[str]]) -> None:
        try:
            try:
                async with MCPToolClient(self.mcp_server, settings=self.settings) as tools:
                    investigator = investigator_class(self.settings)(
                        self.model,
                        tools,
                        self.settings,
                        on_event=partial(self._on_agent_event, inc),
                        known_versions=versions,
                    )
                    result = await investigator.investigate(inc.record.context)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - fail closed with a safe message; the type is logged
                log.error("investigation could not run", extra={"error_type": type(exc).__name__})
                self._fail(inc, TOOLS_DOWN_MESSAGE)
                await self.record("investigation.finished", SYSTEM, "failure", inc.record.id, {"status": "error"})
                return
            # Audited first: once the proposal is visible, an approval must not find this run still busy.
            status = _outcome(result)
            await self.record(
                "investigation.finished",
                SYSTEM,
                "failure" if status == "error" else "success",
                inc.record.id,
                {"status": status, "tool_calls": result.tool_calls, "model_calls": result.model_calls},
            )
            self._conclude(inc, result, status)
        except asyncio.CancelledError:
            self._fail(inc, SHUTDOWN_MESSAGE)
            raise
        except Exception as exc:  # noqa: BLE001 - never let a background task die with internals in a response
            log.error("investigation failed", extra={"error_type": type(exc).__name__})
            self._fail(inc, FAILED_MESSAGE)

    def _on_agent_event(self, inc: _Incident, event_type: str, data: dict[str, Any]) -> None:
        if event_type in ("step.started", "step.finished", "diagnosis.checked"):
            self._emit(inc, event_type, data)  # type: ignore[arg-type]  # checked against the literal just above

    def _conclude(self, inc: _Incident, result: InvestigationResult, status: IncidentStatus) -> None:
        rec = inc.record
        rec.investigation = result
        if status == "error":
            self._fail(inc, result.error or "The investigation failed.")
            return
        diagnosis = result.diagnosis if result.status == "diagnosed" else None
        rec.diagnosis = diagnosis
        if diagnosis is None:
            self._emit(inc, "diagnosis.ready", {"status": "invalid", "diagnosis": None, "proposal_sha256": None})
            self._close(inc, "invalid")
            return
        fix = diagnosis.proposed_fix
        if status != "awaiting_approval":
            self._emit(
                inc,
                "diagnosis.ready",
                {"status": status, "diagnosis": diagnosis.model_dump(mode="json"), "proposal_sha256": None},
            )
            self._close(inc, status)
            return
        sha = proposal_sha256(fix)
        rec.proposal_sha256 = sha
        rec.status = "awaiting_approval"
        self._emit(
            inc,
            "diagnosis.ready",
            {"status": "awaiting_approval", "diagnosis": diagnosis.model_dump(mode="json"), "proposal_sha256": sha},
        )
        self._emit(
            inc,
            "approval.requested",
            {"fix": fix.model_dump(mode="json"), "proposal_sha256": sha},
        )

    # ----------------------------------------------------------------------------------------------
    # Approve and reject (threat model section 7)
    # ----------------------------------------------------------------------------------------------

    async def decide(
        self,
        incident_id: str,
        *,
        decision: Literal["approved", "rejected"],
        sha256: str,
        note: str | None,
        actor: Actor,
    ) -> IncidentRecord:
        self._ensure_open()
        inc = self.require(incident_id)
        rec = inc.record
        audit_action = "fix.approved" if decision == "approved" else "fix.rejected"
        refusal: tuple[Literal["wrong_state", "stale_proposal", "busy"], str | None] | None = None
        if rec.status != "awaiting_approval" or inc.deciding or rec.proposal_sha256 is None:
            refusal = ("wrong_state", None)
        elif not hmac.compare_digest(sha256.encode("ascii"), rec.proposal_sha256.encode("ascii")):
            refusal = ("stale_proposal", None)
        elif decision == "approved" and (moved_on := self._stale(inc)) is not None:
            refusal = ("stale_proposal", moved_on)
        elif decision == "approved" and self.busy:
            refusal = ("busy", None)
        if refusal is not None:
            code, message = refusal
            await self.record(audit_action, actor, "denied", incident_id, {"reason": code})
            raise ApiError(409, code, message)
        fix = rec.diagnosis.proposed_fix if rec.diagnosis is not None else None
        if fix is None:  # pragma: no cover - awaiting_approval always has a diagnosis with a fix
            raise ApiError(409, "wrong_state")
        inc.deciding = True
        if decision == "approved":
            self._reserved = True
        try:
            await self.audit_required(
                audit_action,
                actor,
                incident_id,
                {"proposal_sha256": sha256, "fix": fix.model_dump(mode="json"), "note": note},
            )
            tick = await self.shop.run(lambda sim: sim.tick)
        except BaseException:
            inc.deciding = False
            if decision == "approved":  # a rejection never holds the slot: it may belong to another run
                self._reserved = False
            raise
        approval = Approval(
            decision=decision,
            by=actor.username,
            role=actor.role,
            note=note,
            tick=tick,
            at=_utc_now(),
            proposal_sha256=sha256,
        )
        rec.approval = approval
        self._emit(inc, "approval.decided", approval.model_dump(mode="json"))
        if decision == "rejected":
            self._close(inc, "rejected")
        else:
            rec.status = "fixing"
            self._active_id = incident_id
            self._task = asyncio.create_task(self._fix(inc, fix, approval, actor), name=f"fix-{incident_id}")
            self._reserved = False
        return rec.model_copy(deep=True)

    def _execute_and_audit(self, incident_id: str, fix: ProposedFix, approval: Approval, actor: Actor) -> ActionResult:
        """Runs in a worker thread. Execute the approved fix, then write `fix.executed` or `fix.failed`."""

        def audit(action: str, outcome: AuditOutcome, details: dict[str, Any]) -> None:
            try:
                self.audit.append(
                    action,
                    actor=actor.username,
                    role=actor.role,
                    outcome=outcome,
                    target=incident_id,
                    details=details,
                    client_ip=actor.client_ip,
                )
            except AuditError:
                log.error("audit write failed", extra={"action": action})

        try:
            result = self.shop.locked(partial(_execute, fix=fix, approval=approval))
        except ExecutionRefused as exc:
            audit("fix.failed", "failure", {"reason": exc.message})
            raise
        except Exception as exc:
            audit("fix.failed", "failure", {"reason": "unexpected error", "error_type": type(exc).__name__})
            raise
        audit(
            "fix.executed" if result.ok else "fix.failed",
            "success" if result.ok else "failure",
            {"change_id": result.change_id, "tick": result.tick, "ok": result.ok},
        )
        return result

    async def _fix(self, inc: _Incident, fix: ProposedFix, approval: Approval, actor: Actor) -> None:
        rec = inc.record
        try:
            # Run and audit in one worker-thread call: cancelling this task (shutdown) cannot stop a
            # thread, so whatever the executor did is always followed by its audit entry.
            work = asyncio.ensure_future(
                anyio.to_thread.run_sync(self._execute_and_audit, rec.id, fix, approval, actor)
            )
            try:
                action = await asyncio.shield(work)
            except ExecutionRefused as exc:
                self._fail(inc, exc.message)
                return
            except asyncio.CancelledError:
                with contextlib.suppress(Exception):  # a refused or failed fix is already audited
                    rec.action = await work
                    self._emit(inc, "fix.applied", rec.action.model_dump(mode="json"))
                    self._fail(inc, FIX_RAN_MESSAGE)
                raise
            self.shop_changed()
            rec.action = action
            self._emit(inc, "fix.applied", action.model_dump(mode="json"))
            if action.ok:
                rec.status = "verifying"
                services = [s for s in (fix.target, rec.diagnosis.root_cause.service if rec.diagnosis else None) if s]
                verification = await self.shop.run(
                    partial(
                        _advance_and_verify, ticks=self.settings.verify_ticks, services=services, before=rec.opened_tick
                    )
                )
                rec.verification = verification
                rec.status = "resolved" if verification.recovered else "unresolved"
                self._emit(inc, "verification.finished", verification.model_dump(mode="json"))
            else:
                rec.status = "unresolved"
            postmortem = await write_postmortem(self.model, rec, settings=self.settings)
            rec.postmortem = postmortem
            self._emit(inc, "postmortem.ready", postmortem.model_dump(mode="json"))
            self._close(inc, rec.status)
        except asyncio.CancelledError:
            self._fail(inc, SHUTDOWN_MESSAGE)
            raise
        except Exception as exc:  # noqa: BLE001 - fail closed with a safe message; the type is logged
            log.error("fix flow failed", extra={"error_type": type(exc).__name__})
            self._fail(inc, FAILED_MESSAGE)

    # ----------------------------------------------------------------------------------------------
    # Shutdown
    # ----------------------------------------------------------------------------------------------

    def attach_loop(self) -> None:
        self._loop = asyncio.get_running_loop()

    def request_shutdown_threadsafe(self) -> None:
        """For the server's signal handler (another context): begin shutting down on the loop."""
        loop = self._loop
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(self.begin_shutdown)

    def begin_shutdown(self) -> None:
        """Stop taking work, cancel the running investigation or fix (it ends with a safe error event)
        and end every event stream."""
        if self._closing:
            return
        self._closing = True
        if self._task is not None and not self._task.done():
            if self._active_id is not None:
                self._interrupted.append(self._active_id)
            self._task.cancel()
        for inc in self._incidents.values():
            self._notify(inc)

    async def shutdown(self) -> None:
        """End everything: await the cancelled run, make sure its incident is closed, and audit it."""
        self.begin_shutdown()
        running = [i for i in self._incidents.values() if not i.closed and i.record.status in RUNNING_STATUSES]
        interrupted = list(dict.fromkeys([*self._interrupted, *(i.record.id for i in running)]))
        task = self._task
        if task is not None:
            if not task.done() and task.cancelling() == 0:  # started by a request that was already in flight
                task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception as exc:  # noqa: BLE001 - shutting down regardless
                log.error("background task failed at shutdown", extra={"error_type": type(exc).__name__})
        for inc in running:
            self._fail(inc, SHUTDOWN_MESSAGE)  # a task cancelled before its first step never ran its own handler
        for incident_id in interrupted:
            await self.record("incident.interrupted", SYSTEM, "failure", incident_id, {"reason": "shutdown"})
        await self.record("system.shutdown", SYSTEM, "success")


def _outcome(result: InvestigationResult) -> IncidentStatus:
    """The status an incident gets when its investigation ends."""
    if result.status == "error":
        return "error"
    if result.status != "diagnosed" or result.diagnosis is None:
        return "invalid"
    if result.diagnosis.status == "no_incident":
        return "no_incident"
    return "unresolved" if result.diagnosis.proposed_fix.action == "none" else "awaiting_approval"


def _snapshot(sim: Simulator) -> tuple[int, list[Alert], str | None, dict[str, set[str]]]:
    return sim.tick, sim.alerts(), sim.scenario_id, sim.known_versions()


def _execute(sim: Simulator, *, fix: ProposedFix, approval: Approval) -> ActionResult:
    return Executor(sim).execute(fix, approval)


def _advance_and_verify(sim: Simulator, *, ticks: int, services: list[str], before: int) -> Verification:
    sim.advance(max(0, min(ticks, MAX_TICK - sim.tick)))
    return check_recovery(sim, services, before_tick=min(before, sim.tick))


__all__ = ["SYSTEM", "Actor", "AuditSink", "IncidentManager"]
