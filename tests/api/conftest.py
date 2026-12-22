"""Fixtures for the API tests: the real app from `create_app` with a scripted model, three users (one
per role), clients that talk to https://127.0.0.1 through httpx's ASGITransport (so Secure cookies
round-trip and the Host check passes), and helpers to break the shop and wait for incidents.

The scripted model (`ScriptedModel`) plays a short investigation: list_services, get_alerts,
list_changes, then a diagnosis that cites IDs it really saw in the tool results. A gate can hold every
model call, so tests can observe an investigation while it runs.
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from nightshift import config
from nightshift.agent.llm import FakeChat, ModelError
from nightshift.agent.loop import FIRST_LOOK_REASON
from nightshift.api import create_app
from nightshift.api.incidents import IncidentManager
from nightshift.config import Settings
from nightshift.contracts import ChatResult
from nightshift.security import SecurityContext
from nightshift.security.users import UserStore
from tests.sim.factories import kitchen_sink_scenario

BASE_URL = "https://127.0.0.1"
PASSWORDS = {"vera": "viewer-password-123", "otto": "operator-password-123", "alma": "approver-password-123"}
ROLE_OF = {"vera": "viewer", "otto": "operator", "alma": "approver"}
USER_OF = {role: user for user, role in ROLE_OF.items()}
ROLLBACK = {"action": "rollback_deploy", "target": "checkout", "params": {"to_version": "v2.3.0"}}
WRONG_FIX = {"action": "restart_service", "target": "auth", "params": {}}
NARRATIVE = {
    "title": "Checkout errors after a deploy",
    "summary": "Checkout failed some orders after a release.",
    "impact": "Some checkouts failed for a few minutes.",
    "root_cause": "A bad release of checkout.",
    "fix": "Rolled back checkout.",
    "follow_ups": ["Add a canary step."],
}
ALERT_RE = re.compile(r"alert:[a-z-]+:[a-z_]+:t\d+")
DEPLOY_RE = re.compile(r"change:deploy:checkout:v\d+\.\d+\.\d+")
SERVICE_RE = re.compile(r"service:[a-z-]+")


@dataclass
class ScriptedModel:
    """A FakeChat responder: three tool steps, then a diagnosis built from the IDs it was shown."""

    fix: dict[str, Any] = field(default_factory=lambda: dict(ROLLBACK))
    mode: str = "incident"  # incident | no_incident | invalid | error | no_fix
    gate: asyncio.Event | None = None
    plan: tuple[str, ...] = ("list_services", "get_alerts", "list_changes")
    calls: int = 0

    def chat_model(self) -> FakeChat:
        return FakeChat(self.respond, name="scripted")

    async def respond(
        self, messages: list[dict[str, Any]], tools: Any, format: dict[str, Any] | None, think: bool
    ) -> ChatResult:
        self.calls += 1
        if self.gate is not None:
            await self.gate.wait()
        if self.mode == "error":
            raise ModelError("unreachable")
        props = (format or {}).get("properties", {})
        if "follow_ups" in props:
            return ChatResult(content=json.dumps(NARRATIVE))
        if "root_cause" in props:
            return ChatResult(content=json.dumps(self.diagnosis(messages)))
        first_looks = sum(1 for m in messages if m.get("content") == FIRST_LOOK_REASON)
        used = sum(1 for m in messages if m.get("role") == "tool") - first_looks
        tool = self.plan[used] if used < len(self.plan) else "final_answer"
        return ChatResult(content=json.dumps({"reason": "look", "tool": tool, "arguments": {}}))

    def diagnosis(self, messages: list[dict[str, Any]]) -> dict[str, Any]:
        seen = " ".join(str(m.get("content", "")) for m in messages if m.get("role") == "tool")
        alerts = ALERT_RE.findall(seen)
        deploys = DEPLOY_RE.findall(seen)
        services = SERVICE_RE.findall(seen)
        if self.mode == "invalid":
            return {"status": "incident", "evidence": ["log:made-up:t1:0"], "confidence": 2}
        if self.mode == "no_incident":
            return {
                "status": "no_incident",
                "root_cause": {"service": "none", "category": "none", "summary": "Nothing is wrong."},
                "evidence": services[:1],
                "proposed_fix": {"action": "none", "target": "none", "params": {}},
                "confidence": 0.7,
            }
        fix = (
            {"action": "none", "target": "none", "params": {}}
            if self.mode == "no_fix"
            else json.loads(json.dumps(self.fix))
        )
        return {
            "status": "incident",
            "root_cause": {"service": "checkout", "category": "bad_deploy", "summary": "A bad checkout release."},
            "evidence": (deploys[:1] + alerts[:1]) or services[:2],
            "proposed_fix": fix,
            "confidence": 0.8,
        }


@pytest.fixture(scope="session")
def users_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("users") / "users.json"
    store = UserStore(path)
    for name, password in PASSWORDS.items():
        store.add(name, ROLE_OF[name], password)
    return path


def make_settings(tmp_path: Path, users_template: Path, **overrides: Any) -> Settings:
    users = tmp_path / "users.json"
    if not users.exists():
        shutil.copyfile(users_template, users)
    values: dict[str, Any] = {
        "users_file": users,
        "mcp_keys_file": tmp_path / "keys.json",
        "audit_log": tmp_path / "audit.jsonl",
        "serve_web": False,
        "web_dist_dir": tmp_path / "dist",
        "rate_login_per_ip": 1000,
    }
    values.update(overrides)
    return Settings(**values)


def make_client(app: FastAPI, ip: str = "203.0.113.9") -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False, client=(ip, 50000))
    return httpx.AsyncClient(transport=transport, base_url=BASE_URL, timeout=30)


@dataclass
class Api:
    app: FastAPI
    settings: Settings
    model: ScriptedModel
    clients: list[httpx.AsyncClient] = field(default_factory=list)
    _ip: int = 10

    @property
    def manager(self) -> IncidentManager:
        manager: IncidentManager = self.app.state.manager
        return manager

    @property
    def security(self) -> SecurityContext:
        ctx: SecurityContext = self.app.state.security
        return ctx

    def anonymous(self) -> httpx.AsyncClient:
        self._ip += 1
        client = make_client(self.app, f"198.51.100.{self._ip}")
        self.clients.append(client)
        return client

    async def client(self, role: str) -> httpx.AsyncClient:
        """A signed-in client for a role; its CSRF token is sent on every request."""
        client = self.anonymous()
        user = USER_OF[role]
        r = await client.post("/api/v1/auth/login", json={"username": user, "password": PASSWORDS[user]})
        assert r.status_code == 200, r.text
        client.headers["X-CSRF-Token"] = r.json()["csrf_token"]
        return client

    def audit_actions(self) -> list[str]:
        return [e.action for e in self.security.audit.tail(10_000)]


ApiFactory = Callable[..., Awaitable[Api]]


@pytest.fixture
async def make_api(tmp_path: Path, users_template: Path) -> AsyncIterator[ApiFactory]:
    """Build and start apps; every app's lifespan is closed at the end of the test."""
    stack: list[tuple[Api, asyncio.Task[None], asyncio.Event]] = []

    async def factory(model: ScriptedModel | None = None, *, ollama: bool = False, **overrides: Any) -> Api:
        """`ollama=True` builds the app with its default model (OllamaChat; tests patch the probe)."""
        scripted = model or ScriptedModel()
        folder = tmp_path / f"app{len(stack)}"
        folder.mkdir()
        settings = make_settings(folder, users_template, **overrides)
        app = create_app(settings, None if ollama else scripted.chat_model())
        started, stop = asyncio.Event(), asyncio.Event()

        async def serve() -> None:
            """Like a server: enter and leave the lifespan in one task (the MCP session manager needs it)."""
            async with app.router.lifespan_context(app):
                started.set()
                await stop.wait()

        server = asyncio.create_task(serve())
        waiter = asyncio.create_task(started.wait())
        await asyncio.wait({server, waiter}, return_when=asyncio.FIRST_COMPLETED)
        if server.done():
            waiter.cancel()
            await server  # raises the startup error
        api = Api(app=app, settings=settings, model=scripted)
        stack.append((api, server, stop))
        return api

    yield factory
    for api, server, stop in reversed(stack):
        if api.model.gate is not None:
            api.model.gate.set()
        for client in api.clients:
            await client.aclose()
        stop.set()
        await server


@pytest.fixture
async def api(make_api: ApiFactory) -> Api:
    return await make_api()


@pytest.fixture
def scenarios_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "scenarios"
    folder.mkdir()
    scenario = kitchen_sink_scenario()
    (folder / f"{scenario.id}.json").write_text(scenario.model_dump_json(), encoding="utf-8")
    monkeypatch.setattr(config, "SCENARIOS_DIR", folder)
    return folder


async def break_checkout(client: httpx.AsyncClient, ticks: int = 8) -> dict[str, Any]:
    """A bad checkout deploy, then enough time for the alert to fire. Returns the state."""
    r = await client.post("/api/v1/sim/faults", json={"type": "bad_deploy", "target": "checkout"})
    assert r.status_code == 200, r.text
    r = await client.post("/api/v1/sim/advance", json={"ticks": ticks})
    assert r.status_code == 200, r.text
    state: dict[str, Any] = r.json()
    assert state["alerts"], "the bad deploy should have fired an alert"
    return state


async def wait_until(predicate: Callable[[], bool], limit_s: float = 15.0) -> None:
    async with asyncio.timeout(limit_s):
        while not predicate():  # noqa: ASYNC110 - the state under test has no event to wait on
            await asyncio.sleep(0.01)


async def wait_status(api: Api, incident_id: str, *statuses: str, limit_s: float = 15.0) -> dict[str, Any]:
    def reached() -> bool:
        inc = api.manager.get(incident_id)
        return inc is not None and inc.record.status in statuses

    await wait_until(reached, limit_s)
    inc = api.manager.get(incident_id)
    assert inc is not None
    return inc.record.model_dump(mode="json")


async def wait_closed(api: Api, incident_id: str, limit_s: float = 15.0) -> None:
    def closed() -> bool:
        inc = api.manager.get(incident_id)
        return inc is not None and inc.closed and (api.manager.task is None or api.manager.task.done())

    await wait_until(closed, limit_s)


async def start_incident(client: httpx.AsyncClient, body: dict[str, Any] | None = None) -> str:
    r = await client.post("/api/v1/incidents", json=body or {})
    assert r.status_code == 202, r.text
    incident_id: str = r.json()["incident_id"]
    return incident_id


async def awaiting_incident(api: Api) -> tuple[str, str, httpx.AsyncClient]:
    """Break the shop, investigate, and wait for the proposal. Returns (id, hash, approver client)."""
    operator = await api.client("operator")
    await break_checkout(operator)
    incident_id = await start_incident(operator)
    record = await wait_status(api, incident_id, "awaiting_approval")
    approver = await api.client("approver")
    return incident_id, str(record["proposal_sha256"]), approver


def parse_sse(text: str) -> list[dict[str, str]]:
    """SSE blocks as dicts of their fields; comment-only blocks become {"comment": ...}."""
    blocks: list[dict[str, str]] = []
    for raw in text.replace("\r\n", "\n").split("\n\n"):
        if not raw.strip():
            continue
        block: dict[str, str] = {}
        for line in raw.split("\n"):
            if line.startswith(":"):
                block["comment"] = line[1:].strip()
                continue
            name, _, value = line.partition(":")
            block[name] = block.get(name, "") + value.removeprefix(" ")
        blocks.append(block)
    return blocks
