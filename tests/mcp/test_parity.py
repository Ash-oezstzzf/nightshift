"""Acceptance criterion 4: for every tool, the registry result equals the MCP structured content,
in-process and over streamable HTTP; tool errors map to MCP errors; the HTTP app rejects foreign
Host and Origin headers (DNS rebinding, C-18 on the MCP mount) and oversized bodies."""

from __future__ import annotations

import contextlib
import json
from collections.abc import AsyncIterator
from typing import Any

import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.server.mcpserver import MCPServer
from starlette.applications import Starlette
from starlette.routing import Mount

from nightshift.config import Settings
from nightshift.mcp_server import build_mcp_http_app, build_mcp_server, transport_security
from nightshift.sim import Simulator
from nightshift.tools import ToolRegistry
from tests.sim.factories import CALLS

BASE = "http://127.0.0.1"
MCP_HEADERS = {"accept": "application/json, text/event-stream", "content-type": "application/json"}
LIST_TOOLS = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}


def host_app(server: MCPServer, settings: Settings) -> Starlette:
    """How the API mounts the server: at /mcp, with the session manager running in the lifespan."""

    @contextlib.asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        async with server.session_manager.run():
            yield

    return Starlette(routes=[Mount("/mcp", app=build_mcp_http_app(server, settings))], lifespan=lifespan)


@contextlib.asynccontextmanager
async def http_client(server: MCPServer, settings: Settings | None = None) -> AsyncIterator[httpx2.AsyncClient]:
    app = host_app(server, settings or Settings())
    async with app.router.lifespan_context(app):
        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(transport=transport, base_url=BASE, timeout=30) as http:
            yield http


async def test_parity_in_process(server: MCPServer, registry: ToolRegistry) -> None:
    async with Client(server) as client:
        for name, args in CALLS:
            result = await client.call_tool(name, args)
            assert not result.is_error, (name, result.content)
            assert result.structured_content == registry.call(name, args), name
            assert json.loads(result.content[0].text) == result.structured_content  # type: ignore[union-attr]


async def test_parity_over_http(server: MCPServer, registry: ToolRegistry) -> None:
    async with http_client(server) as http, Client(streamable_http_client(f"{BASE}/mcp/", http_client=http)) as client:
        names = {t.name for t in (await client.list_tools()).tools}
        assert len(names) == 9
        for name, args in CALLS:
            result = await client.call_tool(name, args)
            assert not result.is_error, (name, result.content)
            assert result.structured_content == registry.call(name, args), name


async def test_tool_errors_become_mcp_errors(server: MCPServer) -> None:
    async with Client(server) as client:
        result = await client.call_tool("query_metrics", {"service": "checkout-api"})
        assert result.is_error
        text = result.content[0].text  # type: ignore[union-attr]
        assert "unknown service 'checkout-api'; known: web" in text
        result = await client.call_tool("search_logs", {"window": 500})
        assert result.is_error and "window must be 1 to 120" in result.content[0].text  # type: ignore[union-attr]


async def test_unexpected_errors_hide_their_text() -> None:
    class Broken(ToolRegistry):
        def call(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
            raise RuntimeError("secret detail C:/internal/path")

    broken = Broken(Simulator(), runbooks=[], incidents=[])
    async with Client(build_mcp_server(lambda: broken)) as client:
        result = await client.call_tool("list_services", {})
    assert result.is_error
    text = result.content[0].text  # type: ignore[union-attr]
    assert "secret" not in text and "internal" not in text


async def test_registry_is_looked_up_per_call() -> None:
    first = ToolRegistry(Simulator(seed=1), runbooks=[], incidents=[])
    second_sim = Simulator(seed=1)
    second_sim.advance(7)
    second = ToolRegistry(second_sim, runbooks=[], incidents=[])
    current = [first]
    async with Client(build_mcp_server(lambda: current[0])) as client:
        a = await client.call_tool("list_services", {})
        current[0] = second
        b = await client.call_tool("list_services", {})
    assert a.structured_content is not None and b.structured_content is not None
    assert (a.structured_content["as_of_tick"], b.structured_content["as_of_tick"]) == (0, 7)


async def test_dns_rebinding_foreign_host_is_rejected(server: MCPServer) -> None:
    async with http_client(server) as http:
        evil = await http.post("/mcp/", json=LIST_TOOLS, headers={**MCP_HEADERS, "host": "evil.example"})
        assert evil.status_code == 421
        evil_port = await http.post("/mcp/", json=LIST_TOOLS, headers={**MCP_HEADERS, "host": "evil.example:8000"})
        assert evil_port.status_code == 421
        origin = await http.post(
            "/mcp/", json=LIST_TOOLS, headers={**MCP_HEADERS, "host": "127.0.0.1:8000", "origin": "http://evil.example"}
        )
        assert origin.status_code == 403
        for host in ("127.0.0.1", "127.0.0.1:8000", "localhost:8000", "[::1]:8000"):
            ok = await http.post("/mcp/", json=LIST_TOOLS, headers={**MCP_HEADERS, "host": host})
            assert ok.status_code == 200, host
            assert len(ok.json()["result"]["tools"]) == 9


async def test_body_size_limit(server: MCPServer) -> None:
    settings = Settings(max_body_bytes=2048)
    async with http_client(server, settings) as http:
        big = {**LIST_TOOLS, "params": {"pad": "x" * 4096}}
        response = await http.post("/mcp/", json=big, headers=MCP_HEADERS)
    assert response.status_code == 413


@pytest.mark.parametrize("hosts", [("127.0.0.1",), ("nightshift.internal", "localhost")])
def test_transport_security_lists_each_host_bare_and_with_any_port(hosts: tuple[str, ...]) -> None:
    sec = transport_security(Settings(allowed_hosts=hosts))
    assert sec.enable_dns_rebinding_protection is True
    assert sec.allowed_origins == []
    assert sec.allowed_hosts == [h for host in hosts for h in (host, f"{host}:*")]
