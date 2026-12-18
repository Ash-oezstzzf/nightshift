"""Nightshift's security layer: passwords, users, MCP keys, sessions, audit log, rate limits, HTTP
middleware, error envelopes, JSON logging, FastAPI dependencies and the auth and audit routes.

be-api wires these into the app (see `install_security_middleware`, `install_error_handlers`,
`auth_router`, `audit_router` and `build_security`) and must not re-implement any of them.
"""

from __future__ import annotations

from nightshift.security.audit import AuditError, AuditLog
from nightshift.security.context import SecurityContext, SecurityStartupError, build_security
from nightshift.security.deps import (
    client_ip,
    csrf_protect,
    enforce_rate_limit,
    get_security,
    get_session,
    limit_investigations,
    limit_reads,
    limit_writes,
    rate_limit,
    require_role,
    session_cookie_name,
)
from nightshift.security.errors import ApiError, error_response, install_error_handlers
from nightshift.security.keys import KeyStore
from nightshift.security.logging import configure_logging, get_request_id
from nightshift.security.middleware import (
    BodyLimitMiddleware,
    ContentTypeMiddleware,
    ErrorGuardMiddleware,
    HostCheckMiddleware,
    MCPAuthMiddleware,
    RequestIdMiddleware,
    SecurityHeadersMiddleware,
    install_security_middleware,
)
from nightshift.security.ratelimit import RateLimiter
from nightshift.security.routes import audit_router, auth_router
from nightshift.security.sessions import Session, SessionStore
from nightshift.security.users import User, UserStore

__all__ = [
    "ApiError",
    "AuditError",
    "AuditLog",
    "BodyLimitMiddleware",
    "ContentTypeMiddleware",
    "ErrorGuardMiddleware",
    "HostCheckMiddleware",
    "KeyStore",
    "MCPAuthMiddleware",
    "RateLimiter",
    "RequestIdMiddleware",
    "SecurityContext",
    "SecurityHeadersMiddleware",
    "SecurityStartupError",
    "Session",
    "SessionStore",
    "User",
    "UserStore",
    "audit_router",
    "auth_router",
    "build_security",
    "client_ip",
    "configure_logging",
    "csrf_protect",
    "enforce_rate_limit",
    "error_response",
    "get_request_id",
    "get_security",
    "get_session",
    "install_error_handlers",
    "install_security_middleware",
    "limit_investigations",
    "limit_reads",
    "limit_writes",
    "rate_limit",
    "require_role",
    "session_cookie_name",
]
