"""Sign-in, sign-out, the current session, and the audit log (SPEC section 10; C-02, C-05).

The API mounts both routers under /api/v1. Login answers every failure the same way: one generic 401
message, whether the user is unknown, disabled, locked out or used a wrong password, and with the same
scrypt work in each case (the dummy hash), so neither the message nor the timing tells which. Throttling
is per client network (`settings.rate_login_per_ip` per minute, a visible 429) and per username: after
LOCK_AFTER failures for one name from one network, further attempts from there fail with the generic 401
until LOCK_WINDOW_S has passed. A stranger who knows a name therefore cannot lock its owner out from
elsewhere. LOCK_AFTER_ALL bounds guessing spread over many networks; reaching it does lock the name for
everybody (accepted risk R-10). Attempts are counted before the slow hash, so parallel guesses cannot
get past the limits, and a success clears them. Every login creates a new session and ends any session
the request came with.
"""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from nightshift.contracts import AuditEntry, SessionInfo
from nightshift.security.audit import AuditError
from nightshift.security.deps import (
    OptionalSessionDep,
    SecurityDep,
    SessionDep,
    client_ip,
    csrf_protect,
    enforce_rate_limit,
    limit_logouts,
    limit_password_changes,
    limit_reads,
    require_role,
    session_cookie_name,
)
from nightshift.security.errors import ApiError
from nightshift.security.middleware import network_of
from nightshift.security.passwords import MAX_PASSWORD, PasswordPolicyError, check_new_password, verify_password
from nightshift.security.sessions import Session
from nightshift.security.users import USERNAME_PATTERN, UserStoreError

log = logging.getLogger("nightshift.security")

LOGIN_FAILED_MESSAGE = "Sign-in failed. Check your username and password."
LOCK_AFTER = 5
LOCK_WINDOW_S = 300
LOCK_AFTER_ALL = 25
FAILED_BUCKET = "login_attempts_user_network"
FAILED_ALL_BUCKET = "login_attempts_user"


class LoginBody(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    username: str = Field(min_length=1, max_length=64, pattern=USERNAME_PATTERN)
    password: str = Field(min_length=1, max_length=MAX_PASSWORD)


class PasswordBody(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    current_password: str = Field(min_length=1, max_length=MAX_PASSWORD)
    new_password: str = Field(min_length=1, max_length=MAX_PASSWORD)


def _set_session_cookie(response: Response, raw_id: str, request: Request, ctx: SecurityDep) -> None:
    settings = ctx.settings
    response.set_cookie(
        session_cookie_name(settings),
        raw_id,
        max_age=settings.session_absolute_s,
        path="/",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="strict",
    )


def auth_router() -> APIRouter:
    router = APIRouter(tags=["auth"])

    @router.post("/auth/login", response_model=SessionInfo)
    def login(body: LoginBody, request: Request, response: Response, ctx: SecurityDep) -> SessionInfo:
        ip = client_ip(request)
        network = network_of(ip)
        enforce_rate_limit(
            ctx, request, bucket="login_ip", key=network, limit=ctx.settings.rate_login_per_ip, window_s=60
        )
        name_here = f"{body.username}|{network}"
        here, _ = ctx.limiter.hit(FAILED_BUCKET, name_here, LOCK_AFTER, LOCK_WINDOW_S)
        # An attempt refused for its own network does not count against the name everywhere.
        locked = not here or not ctx.limiter.hit(FAILED_ALL_BUCKET, body.username, LOCK_AFTER_ALL, LOCK_WINDOW_S)[0]
        user = ctx.users.get(body.username)
        usable = user is not None and not user.disabled and not locked
        password_ok = verify_password(body.password, user.password_hash if usable and user else None)
        if not usable or not password_ok or user is None:
            if locked:
                reason = "locked"
            elif user is None:
                reason = "unknown_user"
            elif user.disabled:
                reason = "disabled"
            else:
                reason = "wrong_password"
            ctx.record(
                "auth.login_failed",
                actor=body.username,
                role=user.role if user else "none",
                outcome="failure",
                details={"reason": reason},
                client_ip=ip,
            )
            raise ApiError(401, "unauthenticated", LOGIN_FAILED_MESSAGE)

        ctx.sessions.destroy(request.cookies.get(session_cookie_name(ctx.settings)))
        ctx.limiter.reset(FAILED_BUCKET, name_here)
        ctx.limiter.reset(FAILED_ALL_BUCKET, body.username)
        raw_id, session = ctx.sessions.create(user)
        try:
            ctx.audit.append("auth.login", actor=user.username, role=user.role, outcome="success", client_ip=ip)
        except AuditError:
            ctx.sessions.destroy(raw_id)
            raise ApiError(503, "internal", "Sign-in is unavailable right now. Try again later.") from None
        _set_session_cookie(response, raw_id, request, ctx)
        return session.info()

    @router.post("/auth/logout", status_code=204, dependencies=[Depends(limit_logouts), Depends(csrf_protect)])
    def logout(request: Request, session: SessionDep, ctx: SecurityDep) -> Response:
        ctx.sessions.destroy_hash(session.id_hash)
        ctx.record(
            "auth.logout", actor=session.username, role=session.role, outcome="success", client_ip=client_ip(request)
        )
        response = Response(status_code=204)
        response.delete_cookie(
            session_cookie_name(ctx.settings),
            path="/",
            secure=ctx.settings.cookie_secure,
            httponly=True,
            samesite="strict",
        )
        return response

    @router.post(
        "/auth/password",
        response_model=SessionInfo,
        dependencies=[Depends(limit_password_changes), Depends(csrf_protect)],
    )
    def change_password(
        body: PasswordBody, request: Request, response: Response, session: SessionDep, ctx: SecurityDep
    ) -> SessionInfo:
        """Replace one's own password. Needs the current one, so a borrowed session is not enough. Every
        session of the user ends, and this browser gets a new one."""
        ip = client_ip(request)
        user = ctx.users.get(session.username)
        if user is None:  # removed since the session was checked
            raise ApiError(401, "unauthenticated")

        def refuse(field: str, message: str) -> ApiError:
            ctx.record(
                "user.password_change_refused",
                actor=user.username,
                role=user.role,
                outcome="failure",
                details={"field": field},
                client_ip=ip,
            )
            return ApiError(422, "validation_error", fields={field: message})

        if not verify_password(body.current_password, user.password_hash):
            raise refuse("current_password", "This is not your current password.")
        if body.new_password == body.current_password:
            raise refuse("new_password", "Choose a password that differs from the current one.")
        try:
            check_new_password(body.new_password, username=user.username)
        except PasswordPolicyError as exc:
            raise refuse("new_password", f"{str(exc)[:1].upper()}{str(exc)[1:]}.") from None
        try:
            ctx.audit.append(
                "user.password_changed", actor=user.username, role=user.role, outcome="success", client_ip=ip
            )
            changed = ctx.users.set_password(user.username, body.new_password)
        except (AuditError, UserStoreError, OSError) as exc:
            log.error("password not changed", extra={"error_type": type(exc).__name__})
            raise ApiError(503, "internal", "The password could not be changed right now. Try again later.") from None
        ctx.sessions.destroy_user(user.username)
        raw_id, fresh = ctx.sessions.create(changed)
        _set_session_cookie(response, raw_id, request, ctx)
        return fresh.info()

    @router.get("/auth/session", response_model=SessionInfo | None)
    def current_session(session: OptionalSessionDep) -> SessionInfo | None:
        """The session, or null. Not signed in is a normal answer here, not an error: the web app asks
        on every load, and a 401 would fill the browser console. It says nothing about why."""
        return session.info() if session else None

    return router


def audit_router() -> APIRouter:
    router = APIRouter(tags=["audit"])

    @router.get("/audit", response_model=list[AuditEntry], dependencies=[Depends(limit_reads)])
    def read_audit(
        ctx: SecurityDep,
        session: Annotated[Session, Depends(require_role("approver"))],
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
    ) -> list[AuditEntry]:
        """Newest first."""
        return list(reversed(ctx.audit.tail(limit)))

    return router
