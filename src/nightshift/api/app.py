"""The FastAPI application (SPEC section 10).

`create_app` wires the parts built elsewhere and re-implements none of them: be-security's
middleware, error handlers, auth and audit routers and dependencies; be-sim's simulator, tool registry
and MCP server; be-agent's investigator and postmortem writer; and this package's incident manager,
readiness probe and static web serving.

Security-relevant choices made here:
- The security middleware is installed with its own helper, in its documented order (C-15, C-18).
  CORS, only when exact origins are configured, sits innermost so it never bypasses the Host check.
- The MCP server is mounted at /mcp only when at least one MCP key exists, behind MCPAuth (C-09); its
  session manager runs in the lifespan. The API's own investigator uses the in-process server and
  needs no key.
- OpenAPI is served only when `settings.expose_openapi`, at /api/v1/openapi.json, with no Swagger or
  ReDoc pages (they would need a CDN) (C-13, T-22).
- Shutdown ends a running investigation or fix with a safe error event, closes event streams and
  writes a final audit entry (every audit entry is fsynced when written, so nothing is left to flush).
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from nightshift import __version__
from nightshift.agent.llm import OllamaChat
from nightshift.config import Settings
from nightshift.contracts import ChatModel, ErrorEnvelope
from nightshift.mcp_server import build_mcp_http_app, build_mcp_server
from nightshift.security import (
    audit_router,
    auth_router,
    build_security,
    install_error_handlers,
    install_security_middleware,
    limit_reads,
)

from .incidents import IncidentManager
from .readiness import Readiness
from .routes import api_router
from .shop import Shop
from .web import dist_available, web_router

log = logging.getLogger("nightshift.api")

API_PREFIX = "/api/v1"
OPENAPI_URL = f"{API_PREFIX}/openapi.json"


def create_app(settings: Settings | None = None, model: ChatModel | None = None) -> FastAPI:
    """Build the app. `settings` defaults to the environment; `model` (a `ChatModel`, for tests and
    evals) defaults to Ollama with the configured model."""
    settings = settings if settings is not None else Settings.from_env()
    settings.validate()
    security = build_security(settings)
    chat: ChatModel = model if model is not None else OllamaChat(settings)
    shop = Shop(settings)
    mcp_server = build_mcp_server(shop.registry)
    manager = IncidentManager(settings, shop, chat, mcp_server, security.audit)
    readiness = Readiness(settings, shop, chat)
    mcp_app = build_mcp_http_app(mcp_server, settings) if len(security.keys) > 0 else None

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        manager.attach_loop()
        await readiness.log_startup()
        async with AsyncExitStack() as stack:
            if mcp_app is not None:
                await stack.enter_async_context(mcp_server.session_manager.run())
            log.info("api started", extra={"mcp_mounted": mcp_app is not None, "env": settings.env})
            try:
                yield
            finally:
                await manager.shutdown()
                log.info("api stopped")

    app = FastAPI(
        title="Nightshift API",
        version=__version__,
        description="On-call agent for a simulated shop. Every route except health, ready and login needs a session.",
        openapi_url=OPENAPI_URL if settings.expose_openapi else None,
        docs_url=None,
        redoc_url=None,
        swagger_ui_oauth2_redirect_url=None,
        responses={
            "4XX": {"model": ErrorEnvelope, "description": "The request was refused"},
            "5XX": {"model": ErrorEnvelope, "description": "The service could not answer"},
        },
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.security = security
    app.state.shop = shop
    app.state.manager = manager
    app.state.readiness = readiness
    app.state.mcp_server = mcp_server
    app.state.mcp_mounted = mcp_app is not None

    install_error_handlers(app)
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.cors_origins),
            allow_credentials=True,
            allow_methods=["GET", "POST"],
            allow_headers=["Content-Type", "X-CSRF-Token", "X-Request-ID", "Last-Event-ID"],
            expose_headers=["X-Request-ID", "Retry-After"],
            max_age=600,
        )
    install_security_middleware(app, security)

    app.include_router(auth_router(), prefix=API_PREFIX)
    app.include_router(audit_router(), prefix=API_PREFIX, dependencies=[Depends(limit_reads)])
    app.include_router(api_router(), prefix=API_PREFIX)
    if mcp_app is not None:
        app.mount("/mcp", mcp_app)
    if settings.serve_web and dist_available(settings.web_dist_dir):
        app.include_router(web_router(settings.web_dist_dir))
    return app


__all__ = ["API_PREFIX", "OPENAPI_URL", "create_app"]
