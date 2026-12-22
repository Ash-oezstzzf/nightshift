"""FastAPI dependencies: sessions, roles, CSRF, client IP and rate limits (C-04, C-06, C-07).

Deny by default: a route is only reachable with a valid session when it depends on `get_session`
or `require_role(...)`, and only changes state when it also depends on `csrf_protect`. Identity and
role always come from the server-side session, never from the request. Refusals are audited, so the rate
limit of a route comes before its role and CSRF checks: a refused request counts too.

The SecurityContext is read from `request.app.state.security`, which the API sets at startup; when it
is missing the dependency fails closed with a 500.
"""

from __future__ import annotations

import hmac
from collections.abc import Callable
from typing import Annotated, Literal

from fastapi import Depends, Request

from nightshift.config import Settings
from nightshift.contracts import ROLES, Role
from nightshift.security.context import SecurityContext
from nightshift.security.errors import ApiError
from nightshift.security.middleware import client_ip_from_scope, network_of
from nightshift.security.sessions import Session

SESSION_COOKIE_SECURE = "__Host-ns_session"
SESSION_COOKIE_PLAIN = "ns_session"
CSRF_HEADER = "X-CSRF-Token"
LOGOUTS_PER_USER_MIN = 30
PASSWORD_CHANGES_PER_USER = 5  # per 5 minutes; also bounds guesses of the current password


def session_cookie_name(settings: Settings) -> str:
    return SESSION_COOKIE_SECURE if settings.cookie_secure else SESSION_COOKIE_PLAIN


def get_security(request: Request) -> SecurityContext:
    ctx = getattr(request.app.state, "security", None)
    if not isinstance(ctx, SecurityContext):
        raise ApiError(500, "internal")
    return ctx


SecurityDep = Annotated[SecurityContext, Depends(get_security)]


def client_ip(request: Request) -> str:
    """The client's IP; X-Forwarded-For only when `settings.trust_proxy` (its last hop only)."""
    ctx = getattr(request.app.state, "security", None)
    trust = ctx.settings.trust_proxy if isinstance(ctx, SecurityContext) else False
    return client_ip_from_scope(request.scope, trust)


def _user_unchanged(ctx: SecurityContext, session: Session) -> bool:
    user = ctx.users.get(session.username)
    return (
        user is not None
        and not user.disabled
        and user.role == session.role
        and hmac.compare_digest(user.credential_tag, session.credential_tag)
    )


def session_alive(ctx: SecurityContext, session: Session) -> bool:
    """Whether a session still holds, without counting as use. For long-lived responses (event streams),
    which must end with the session and must not keep it alive."""
    return ctx.sessions.is_live(session.id_hash) and _user_unchanged(ctx, session)


def get_session(request: Request, ctx: SecurityDep) -> Session:
    """The caller's live session, or 401. A session also ends when its user was disabled, removed,
    or given a new password or role since it was created (for example through the CLI)."""
    raw = request.cookies.get(session_cookie_name(ctx.settings))
    session = ctx.sessions.get(raw)
    if session is None:
        raise ApiError(401, "unauthenticated")
    if not _user_unchanged(ctx, session):
        ctx.sessions.destroy_user(session.username)
        raise ApiError(401, "unauthenticated")
    request.state.session = session
    return session


SessionDep = Annotated[Session, Depends(get_session)]


def get_optional_session(request: Request, ctx: SecurityDep) -> Session | None:
    """The caller's live session, or None. Only for "am I signed in?"; everything else uses `SessionDep`."""
    try:
        return get_session(request, ctx)
    except ApiError as exc:
        if exc.status == 401:
            return None
        raise


OptionalSessionDep = Annotated[Session | None, Depends(get_optional_session)]


def require_role(role: Role) -> Callable[..., Session]:
    """Dependency factory: the session if its role is at least `role` (viewer < operator < approver);
    otherwise 403 `forbidden` and an `authz.denied` audit entry. A session that began with a temporary
    password gets 403 `password_change_required` until the person has chosen their own."""
    if role not in ROLES:
        raise ValueError(f"unknown role {role!r}")
    needed = ROLES.index(role)

    def dependency(request: Request, session: SessionDep, ctx: SecurityDep) -> Session:
        if session.must_change_password:
            raise ApiError(403, "password_change_required")
        if ROLES.index(session.role) >= needed:
            return session
        ctx.record(
            "authz.denied",
            actor=session.username,
            role=session.role,
            outcome="denied",
            target=request.url.path[:200],
            details={"method": request.method, "required_role": role},
            client_ip=client_ip(request),
        )
        raise ApiError(403, "forbidden")

    dependency.__name__ = f"require_{role}"
    return dependency


def _own_origin(request: Request, settings: Settings) -> str:
    scheme = request.url.scheme
    if settings.trust_proxy:
        forwarded = request.headers.get("x-forwarded-proto", "").split(",")[-1].strip().lower()
        if forwarded in ("http", "https"):
            scheme = forwarded
    return f"{scheme}://{request.headers.get('host', '')}".lower()


def csrf_protect(request: Request, session: SessionDep, ctx: SecurityDep) -> None:
    """For every state-changing route: the session's CSRF token in X-CSRF-Token (constant-time
    comparison) and, when an Origin header is sent, the app's own origin or a configured CORS origin.
    Failures are 403 `csrf_failed` and audited."""
    sent = request.headers.get(CSRF_HEADER, "")
    origin = request.headers.get("origin")
    reason: str | None = None
    if not sent or not hmac.compare_digest(sent.encode("utf-8"), session.csrf_token.encode("utf-8")):
        reason = "missing_token" if not sent else "wrong_token"
    elif origin is not None:
        allowed = {_own_origin(request, ctx.settings), *(o.lower() for o in ctx.settings.cors_origins)}
        if origin.strip().lower() not in allowed:
            reason = "foreign_origin"
    if reason is None:
        return
    ctx.record(
        "csrf.failed",
        actor=session.username,
        role=session.role,
        outcome="denied",
        target=request.url.path[:200],
        details={"method": request.method, "reason": reason},
        client_ip=client_ip(request),
    )
    raise ApiError(403, "csrf_failed")


def enforce_rate_limit(
    ctx: SecurityContext,
    request: Request,
    *,
    bucket: str,
    key: str,
    limit: int,
    window_s: float,
    actor: str = "anonymous",
    role: str = "none",
) -> None:
    """Count one hit; 429 `rate_limited` with Retry-After when over the limit (audited once per window)."""
    allowed, retry_after = ctx.limiter.hit(bucket, key, limit, window_s)
    if allowed:
        return
    ip = client_ip(request)
    ctx.note_rate_limited(bucket, key, actor=actor, role=role, client_ip=ip, window_s=window_s)
    raise ApiError(429, "rate_limited", headers={"Retry-After": str(retry_after)})


LimitFn = Callable[[Settings], int]


def rate_limit(
    bucket: str, limit: LimitFn, window_s: float, *, per: Literal["user", "ip"] = "user"
) -> Callable[..., None]:
    """Dependency factory for a per-user (needs a session) or per-IP sliding-window limit.

    Example: `Depends(rate_limit("writes", lambda s: s.rate_writes_per_user, 60))`.
    """
    if per == "user":

        def per_user(request: Request, session: SessionDep, ctx: SecurityDep) -> None:
            enforce_rate_limit(
                ctx,
                request,
                bucket=bucket,
                key=session.username,
                limit=limit(ctx.settings),
                window_s=window_s,
                actor=session.username,
                role=session.role,
            )

        per_user.__name__ = f"rate_limit_{bucket}"
        return per_user

    def per_ip(request: Request, ctx: SecurityDep) -> None:
        ip = client_ip(request)
        enforce_rate_limit(
            ctx, request, bucket=bucket, key=network_of(ip), limit=limit(ctx.settings), window_s=window_s
        )

    per_ip.__name__ = f"rate_limit_{bucket}"
    return per_ip


limit_reads = rate_limit("reads", lambda s: s.rate_reads_per_user, 60)
limit_writes = rate_limit("writes", lambda s: s.rate_writes_per_user, 60)
limit_password_changes = rate_limit("password_change", lambda _: PASSWORD_CHANGES_PER_USER, 300)
limit_logouts = rate_limit("logout", lambda _: LOGOUTS_PER_USER_MIN, 60)
