"""`python -m nightshift.api`: serve the API with uvicorn (SPEC sections 10 and 17).

Settings come from the environment only (`Settings.from_env`, which refuses unsafe production
options). Logs are JSON lines on stdout through `nightshift.security.configure_logging` (uvicorn's own
logging config is disabled so it cannot add a plain-text handler). No `Server` header. Graceful
shutdown: on SIGINT or SIGTERM the incident manager is told at once, so a running investigation ends
with a safe error event and event streams close instead of holding the server for the whole
`timeout_graceful_shutdown`; the lifespan then writes the final audit entry.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Sequence
from types import FrameType

import uvicorn
from fastapi import FastAPI

from nightshift.config import ConfigError, Settings
from nightshift.security import SecurityStartupError, configure_logging

from .app import create_app
from .incidents import IncidentManager

log = logging.getLogger("nightshift.api")

GRACEFUL_SHUTDOWN_S = 10


class NightshiftServer(uvicorn.Server):
    """uvicorn.Server that tells the incident manager about a shutdown signal straight away."""

    def __init__(self, config: uvicorn.Config, manager: IncidentManager | None) -> None:
        super().__init__(config)
        self.manager = manager

    def handle_exit(self, sig: int, frame: FrameType | None) -> None:
        if self.manager is not None:
            self.manager.request_shutdown_threadsafe()
        super().handle_exit(sig, frame)


def build_config(app: FastAPI, settings: Settings) -> uvicorn.Config:
    return uvicorn.Config(
        app,
        host=settings.api_host,
        port=settings.api_port,
        server_header=False,
        date_header=True,
        proxy_headers=False,  # the security module reads X-Forwarded-For itself, only when trusted
        timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_S,
        timeout_keep_alive=5,
        log_config=None,
        access_log=True,
    )


def main(argv: Sequence[str] | None = None) -> int:
    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        print(f"nightshift: configuration error: {exc}", file=sys.stderr)
        return 2
    configure_logging(settings)
    try:
        app = create_app(settings)
    except (SecurityStartupError, ConfigError) as exc:
        log.error("startup refused", extra={"reason": str(exc)[:300]})
        return 1
    manager = app.state.manager if isinstance(getattr(app.state, "manager", None), IncidentManager) else None
    server = NightshiftServer(build_config(app, settings), manager)
    try:
        server.run()
    except KeyboardInterrupt:  # uvicorn re-raises Ctrl+C after its graceful shutdown has finished
        log.info("stopped by the keyboard")
    return 0 if server.started else 1


if __name__ == "__main__":  # pragma: no cover - exercised by running the module
    raise SystemExit(main())
