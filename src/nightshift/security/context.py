"""Everything the security layer needs, built once at startup (C-03, C-10).

`build_security(settings)` fails closed: an unsafe configuration, a malformed users or keys file, or
an audit chain that does not verify stops the service before it serves anything. A missing users or
keys file just means none exist. In development with `settings.dev_users` (localhost only, enforced
by `Settings.validate`), throwaway viewer, operator and approver users are created in memory with
random passwords printed once to stderr; they are never written to the users file.
"""

from __future__ import annotations

import logging
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, TextIO

from nightshift.config import Settings
from nightshift.contracts import ROLES, AuditEntry, AuditOutcome
from nightshift.security.audit import AuditError, AuditLog
from nightshift.security.keys import KeyStore
from nightshift.security.passwords import generate_password, warm_up
from nightshift.security.ratelimit import Clock, RateLimiter
from nightshift.security.sessions import SessionStore
from nightshift.security.users import User, UserStore

log = logging.getLogger("nightshift.security")


class SecurityStartupError(RuntimeError):
    """The service must not start (broken audit chain, malformed credentials file)."""


@dataclass
class SecurityContext:
    settings: Settings
    users: UserStore
    keys: KeyStore
    sessions: SessionStore
    audit: AuditLog
    limiter: RateLimiter

    def record(
        self,
        action: str,
        *,
        actor: str,
        role: str,
        outcome: AuditOutcome,
        target: str | None = None,
        details: Mapping[str, Any] | None = None,
        client_ip: str | None = None,
    ) -> AuditEntry | None:
        """Audit a security event whose outcome does not depend on the write (a denial is a denial
        either way). A failed write is logged, never raised. Use `audit.append` directly when the
        action must be refused if it cannot be recorded."""
        try:
            return self.audit.append(
                action, actor=actor, role=role, outcome=outcome, target=target, details=details, client_ip=client_ip
            )
        except AuditError:
            log.error("audit write failed", extra={"action": action})
            return None

    def note_rate_limited(
        self, bucket: str, key: str, *, actor: str, role: str, client_ip: str | None, window_s: float
    ) -> None:
        """Audit a rate-limit denial once per window per (bucket, key), so a flood cannot flood the log."""
        first, _ = self.limiter.hit("audit.rate_limited", f"{bucket}|{key}", 1, window_s)
        if first:
            self.record("rate_limited", actor=actor, role=role, outcome="denied", target=bucket, client_ip=client_ip)

    def disable_user(self, username: str) -> User:
        user = self.users.disable(username)
        self.sessions.destroy_user(username)
        return user

    def set_user_password(self, username: str, password: str) -> User:
        user = self.users.set_password(username, password)
        self.sessions.destroy_user(username)
        return user


def _create_dev_users(ctx: SecurityContext, stderr: TextIO) -> None:
    created: list[str] = []
    passwords: dict[str, str] = {}
    for role in ROLES:
        if ctx.users.get(role) is not None:
            log.warning("development user not created: the name exists in the users file", extra={"user": role})
            continue
        password = generate_password()
        ctx.users.add(role, role, password, persist=False)
        passwords[role] = password
        created.append(role)
    if not created:
        return
    lines = ["Development users (these passwords are shown once and change at every start):"]
    lines += [f"  {name:<9} {passwords[name]}" for name in created]
    print("\n".join(lines), file=stderr, flush=True)
    ctx.audit.append(
        "config.dev_users_enabled",
        actor="system",
        role="system",
        outcome="success",
        details={"users": created},
    )


def build_security(
    settings: Settings,
    *,
    clock: Clock | None = None,
    monotonic: Clock | None = None,
    stderr: TextIO | None = None,
) -> SecurityContext:
    """Load users and keys, verify the audit chain, and create development users when allowed.

    `clock` (wall time, for sessions) and `monotonic` (for rate limits) are injectable for tests.
    """
    settings.validate()
    warm_up()
    try:
        users = UserStore(settings.users_file)
        keys = KeyStore(settings.mcp_keys_file)
    except ValueError as exc:
        raise SecurityStartupError(f"cannot load credentials: {exc}") from exc
    audit = AuditLog(settings.audit_log)
    try:
        ok, bad_seq = audit.verify()
    except AuditError as exc:
        raise SecurityStartupError("the audit log cannot be read") from exc
    if not ok:
        raise SecurityStartupError(
            f"the audit log chain is broken at entry {bad_seq}; investigate, then start a new chain with "
            "`python -m nightshift.security audit new-chain --keep-broken`"
        )
    ctx = SecurityContext(
        settings=settings,
        users=users,
        keys=keys,
        sessions=SessionStore(settings.session_idle_s, settings.session_absolute_s, clock or time.time),
        audit=audit,
        limiter=RateLimiter(monotonic or clock or time.monotonic),
    )
    if settings.dev_users and settings.env == "development":
        try:
            _create_dev_users(ctx, stderr or sys.stderr)
        except AuditError as exc:
            raise SecurityStartupError("the audit log cannot be written") from exc
    return ctx
