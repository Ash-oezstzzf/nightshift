"""Readiness (`GET /api/v1/ready`) and the model availability check behind `POST /incidents`.

Why the states: the API is still useful without the model (read state, inject faults, replay), so a
missing or unreachable model makes the service `degraded` (200), not unready. It is `not_ready` (503)
only when it cannot do its job safely: the simulator is broken, or the audit log cannot be written
(every shop change and decision must be audited first). The model probe is a short, cached GET to the
configured Ollama URL only (no SSRF), so a flood of /ready calls cannot flood the model server. The
model digest is logged at startup for supply-chain traceability (T-49) but never returned.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import os
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Literal

import anyio.to_thread

from nightshift.agent.llm import ModelStatus, OllamaChat, check_model
from nightshift.config import Settings
from nightshift.contracts import ChatModel, ReadyStatus

from .shop import Shop

log = logging.getLogger("nightshift.api.ready")

PROBE_TIMEOUT_S = 3.0
CACHE_TTL_S = 5.0

ModelProbe = Callable[[Settings], Awaitable[ModelStatus]]


def audit_writable(path: Path) -> bool:
    """Can the audit log be opened for appending? Opens without writing anything."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
        os.close(fd)
    except OSError:
        return False
    return True


async def _default_probe(settings: Settings) -> ModelStatus:
    return await check_model(settings)


class Readiness:
    def __init__(
        self,
        settings: Settings,
        shop: Shop,
        model: ChatModel,
        *,
        probe: ModelProbe | None = None,
        ttl_s: float = CACHE_TTL_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.settings = settings
        self.shop = shop
        self.model = model
        self._probe = probe or _default_probe
        self._ttl = ttl_s
        self._clock = clock
        self._cached: tuple[float, ModelStatus] | None = None
        self._lock = asyncio.Lock()
        self._probe_settings = dataclasses.replace(
            settings,
            request_timeout_s=min(settings.request_timeout_s, PROBE_TIMEOUT_S),
            connect_timeout_s=min(settings.connect_timeout_s, PROBE_TIMEOUT_S),
        )

    @property
    def probes_server(self) -> bool:
        """Only the real Ollama client needs a server; an injected model (tests, evals) is always there."""
        return isinstance(self.model, OllamaChat)

    async def model_status(self, *, fresh: bool = False) -> ModelStatus:
        if not self.probes_server:
            return ModelStatus(model=self.model.name, available=True, status="ok")
        async with self._lock:
            now = self._clock()
            if not fresh and self._cached is not None and now - self._cached[0] < self._ttl:
                return self._cached[1]
            try:
                async with asyncio.timeout(PROBE_TIMEOUT_S + 1.0):
                    status = await self._probe(self._probe_settings)
            except Exception as exc:  # noqa: BLE001 - any probe failure means unreachable
                log.warning("model probe failed", extra={"error_type": type(exc).__name__})
                status = ModelStatus(model=self.settings.model, available=False, status="unreachable")
            self._cached = (self._clock(), status)
            return status

    async def model_available(self) -> bool:
        return (await self.model_status()).available

    async def status(self) -> ReadyStatus:
        checks: dict[str, str] = {}
        try:
            await self.shop.run(lambda sim: sim.tick)
            checks["simulator"] = "ok"
        except Exception as exc:  # noqa: BLE001 - a broken simulator makes the service unready
            log.error("simulator check failed", extra={"error_type": type(exc).__name__})
            checks["simulator"] = "error"
        checks["runbooks"] = "ok" if self.shop.runbooks else "missing"
        writable = await anyio.to_thread.run_sync(audit_writable, self.settings.audit_log)
        checks["audit_log"] = "ok" if writable else "error"
        checks["model"] = (await self.model_status()).status
        overall: Literal["ready", "degraded", "not_ready"]
        if checks["simulator"] != "ok" or checks["audit_log"] != "ok":
            overall = "not_ready"
        elif checks["model"] != "ok" or checks["runbooks"] != "ok":
            overall = "degraded"
        else:
            overall = "ready"
        return ReadyStatus(status=overall, checks=checks)

    async def log_startup(self) -> None:
        """Log the model name and digest once at startup (T-49); never part of a response."""
        status = await self.model_status(fresh=True)
        log.info(
            "model check at startup",
            extra={"model": status.model, "model_status": status.status, "model_digest": status.digest},
        )


__all__ = ["CACHE_TTL_S", "PROBE_TIMEOUT_S", "Readiness", "audit_writable"]
