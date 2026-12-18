"""MCPToolClient: listing and calling tools in-process and over streamable HTTP with a bearer key,
tool errors as outcomes (never raised), the per-call timeout, and the read-only allow-list (C-11)."""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator, Awaitable, Callable, MutableMapping
from typing import Any

import httpx2
import pytest
from mcp.server.mcpserver import MCPServer
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Mount

from nightshift.agent.mcp_client import MCPToolClient
from nightshift.config import Settings
from nightshift.mcp_server import build_mcp_http_app
from tests.agent.conftest import ALERT_ID

KEY = "nsk_test-key-for-agent-tests"


async def test_lists_only_read_only_tools_with_schemas(fake_server: MCPServer) -> None:
    async with MCPToolClient(fake_server) as client:
        specs = await client.list_tools()
    names = {s.name for s in specs}
    assert names == {"list_services", "get_alerts", "query_metrics", "search_logs", "list_changes"}
    assert "restart_service" not in names
    metrics = next(s for s in specs if s.name == "query_metrics")
    assert metrics.input_schema["properties"]["window"]["maximum"] == 120


async def test_c11_write_tools_are_refused_without_contacting_the_server(fake_server: MCPServer) -> None:
    async with MCPToolClient(fake_server) as client:
        outcome = await client.call("restart_service", {"service": "checkout"})
    assert (
        not outcome.ok
        and outcome.error == "tool 'restart_service' is not available; only read-only tools can be called"
    )


async def test_calls_return_structured_results(fake_server: MCPServer) -> None:
    async with MCPToolClient(fake_server) as client:
        outcome = await client.call("get_alerts", {})
    assert outcome.ok and outcome.result is not None and outcome.result["items"][0]["id"] == ALERT_ID
    assert outcome.duration_ms >= 0


async def test_tool_errors_are_outcomes_not_exceptions(fake_server: MCPServer) -> None:
    async with MCPToolClient(fake_server) as client:
        outcome = await client.call("query_metrics", {"service": "payments"})
        assert not outcome.ok and outcome.error is not None and "no metrics for payments" in outcome.error
        bad = await client.call("query_metrics", {"service": "nope"})
        assert not bad.ok and bad.error is not None and len(bad.error) <= 500


async def test_c22_per_call_timeout(fake_server: MCPServer) -> None:
    settings = Settings(tool_timeout_s=0.2)
    async with MCPToolClient(fake_server, settings=settings) as client:
        outcome = await client.call("list_changes", {"window": 119})
        assert not outcome.ok and outcome.error is not None and "did not answer" in outcome.error
        assert (await client.call("get_alerts", {})).ok  # the session still works afterwards


def test_url_and_key_validation(fake_server: MCPServer) -> None:
    for url in ("ftp://127.0.0.1/mcp/", "http://user:pw@127.0.0.1/mcp/", "not a url"):
        with pytest.raises(ValueError, match="http"):
            MCPToolClient(url)
    with pytest.raises(ValueError, match="API key"):
        MCPToolClient(fake_server, api_key=KEY)


async def test_must_be_entered_first(fake_server: MCPServer) -> None:
    client = MCPToolClient(fake_server)
    with pytest.raises(RuntimeError):
        await client.list_tools()


def keyed_app(server: MCPServer, settings: Settings, seen: list[str]) -> Starlette:
    """The real MCP HTTP app behind a minimal bearer-key check (the API's middleware is be-security's)."""
    inner = build_mcp_http_app(server, settings)

    async def guard(scope: MutableMapping[str, Any], receive: Callable[[], Awaitable[Any]], send: Any) -> None:
        if scope["type"] == "http":
            headers = dict(scope["headers"])
            auth = headers.get(b"authorization", b"").decode()
            seen.append(auth)
            if auth != f"Bearer {KEY}":
                await PlainTextResponse("unauthorized", status_code=401)(scope, receive, send)
                return
        await inner(scope, receive, send)

    @contextlib.asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        async with server.session_manager.run():
            yield

    return Starlette(routes=[Mount("/mcp", app=guard)], lifespan=lifespan)


async def test_over_http_with_a_bearer_key(fake_server: MCPServer) -> None:
    settings = Settings()
    seen: list[str] = []
    app = keyed_app(fake_server, settings, seen)
    async with app.router.lifespan_context(app):
        transport = httpx2.ASGITransport(app=app)
        async with MCPToolClient(
            "http://127.0.0.1/mcp/", settings=settings, api_key=KEY, http_transport=transport
        ) as client:
            names = {s.name for s in await client.list_tools()}
            outcome = await client.call("get_alerts", {})
    assert "get_alerts" in names and "restart_service" not in names
    assert outcome.ok and outcome.result is not None
    assert seen and all(h == f"Bearer {KEY}" for h in seen)


async def test_over_http_without_the_key_fails_to_connect(fake_server: MCPServer) -> None:
    settings = Settings()
    app = keyed_app(fake_server, settings, [])
    async with app.router.lifespan_context(app):
        transport = httpx2.ASGITransport(app=app)
        with pytest.raises(BaseException):  # noqa: B017 - the SDK raises its own group of errors on 401
            async with MCPToolClient("http://127.0.0.1/mcp/", settings=settings, http_transport=transport):
                pass


async def test_unstructured_results_are_parsed_or_refused() -> None:
    server = MCPServer(name="plain")

    @server.tool(description="JSON text", structured_output=False)
    def as_text() -> str:
        return '{"items": [{"id": "service:web"}]}'

    @server.tool(description="prose", structured_output=False)
    def prose() -> str:
        return "just words"

    async with MCPToolClient(server, allowed_tools={"as_text", "prose"}) as client:
        parsed = await client.call("as_text", {})
        refused = await client.call("prose", {})
    assert parsed.ok and parsed.result == {"items": [{"id": "service:web"}]}
    assert not refused.ok and refused.error == "the tool returned no structured result"
