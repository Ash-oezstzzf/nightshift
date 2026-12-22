"""Health and readiness: ready, degraded (model missing or unreachable, 200), not_ready (audit log not
writable, 503), the cached short model probe, and no model digest in public responses (T-49)."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest

from nightshift.agent.llm import FakeChat, ModelStatus
from nightshift.api import readiness as readiness_module
from nightshift.api.readiness import Readiness, audit_writable
from nightshift.api.shop import Shop
from nightshift.config import Settings
from tests.api.conftest import ApiFactory

DIGEST = "sha256:feedfacecafe1234"


def probe_returning(status: str, calls: list[Settings]) -> Any:
    async def probe(settings: Settings, **kwargs: Any) -> ModelStatus:
        calls.append(settings)
        return ModelStatus(model=settings.model, available=status == "ok", status=status, digest=DIGEST)  # type: ignore[arg-type]

    return probe


async def test_health_is_public(make_api: ApiFactory) -> None:
    api = await make_api()
    r = await api.anonymous().get("/api/v1/health")
    assert r.status_code == 200 and r.json() == {"status": "ok"}


async def test_ready_with_injected_model(make_api: ApiFactory) -> None:
    api = await make_api()
    r = await api.anonymous().get("/api/v1/ready")
    assert r.status_code == 200
    assert r.json() == {
        "status": "ready",
        "checks": {"simulator": "ok", "runbooks": "ok", "audit_log": "ok", "model": "ok"},
    }


@pytest.mark.parametrize("model_state", ["missing", "unreachable"])
async def test_degraded_when_model_unavailable(
    make_api: ApiFactory, monkeypatch: pytest.MonkeyPatch, model_state: str
) -> None:
    calls: list[Settings] = []
    monkeypatch.setattr(readiness_module, "check_model", probe_returning(model_state, calls))
    api = await make_api(ollama=True)
    r = await api.anonymous().get("/api/v1/ready")
    assert r.status_code == 200
    assert r.json()["status"] == "degraded" and r.json()["checks"]["model"] == model_state
    assert DIGEST not in r.text and "feedface" not in r.text
    assert calls and calls[-1].request_timeout_s <= readiness_module.PROBE_TIMEOUT_S


async def test_ready_with_real_model_and_digest_only_in_log(
    make_api: ApiFactory, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    calls: list[Settings] = []
    monkeypatch.setattr(readiness_module, "check_model", probe_returning("ok", calls))
    with caplog.at_level(logging.INFO, logger="nightshift.api.ready"):
        api = await make_api(ollama=True)
    startup = [r for r in caplog.records if r.getMessage() == "model check at startup"]
    assert startup and vars(startup[0])["model_digest"] == DIGEST
    r = await api.anonymous().get("/api/v1/ready")
    assert r.json()["status"] == "ready" and DIGEST not in r.text


async def test_not_ready_when_audit_unwritable(make_api: ApiFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    api = await make_api()
    monkeypatch.setattr(readiness_module, "audit_writable", lambda path: False)
    r = await api.anonymous().get("/api/v1/ready")
    assert r.status_code == 503
    assert r.json()["status"] == "not_ready" and r.json()["checks"]["audit_log"] == "error"


def test_audit_writable(tmp_path: Path) -> None:
    assert audit_writable(tmp_path / "a" / "audit.jsonl")
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    assert not audit_writable(blocker / "audit.jsonl")


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


async def test_model_probe_is_cached_and_failures_are_unreachable(tmp_path: Path) -> None:
    from nightshift.agent.llm import OllamaChat

    settings = Settings(audit_log=tmp_path / "a.jsonl")
    calls: list[Settings] = []
    clock = Clock()
    shop = Shop(settings, runbooks=[], incidents=[])
    ready = Readiness(settings, shop, OllamaChat(settings), probe=probe_returning("ok", calls), clock=clock)
    assert (await ready.model_status()).status == "ok"
    assert (await ready.model_status()).status == "ok"
    assert len(calls) == 1
    clock.now += 10
    await ready.model_status()
    assert len(calls) == 2

    async def boom(settings: Settings) -> ModelStatus:
        raise RuntimeError("connection details")

    failing = Readiness(settings, shop, OllamaChat(settings), probe=boom, clock=clock)
    status = await failing.model_status()
    assert status.status == "unreachable" and not status.available
    overall = await failing.status()
    assert overall.status == "degraded" and overall.checks["runbooks"] == "missing"


async def test_broken_simulator_is_not_ready(tmp_path: Path) -> None:
    settings = Settings(audit_log=tmp_path / "a.jsonl")
    shop = Shop(settings)

    async def broken(fn: Any) -> Any:
        raise RuntimeError("sim exploded")

    shop.run = broken  # type: ignore[method-assign]
    status = await Readiness(settings, shop, FakeChat([])).status()
    assert status.status == "not_ready" and status.checks["simulator"] == "error"
