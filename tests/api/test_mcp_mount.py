"""C-09, C-18, SPEC section 8: /mcp answers 401 without a valid key, and serves the nine read-only tools
to `MCPToolClient` with a bearer key, over the same shop as the API."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx2

from nightshift.agent.mcp_client import MCPToolClient
from nightshift.contracts import READ_ONLY_TOOLS
from nightshift.security.keys import KeyStore
from tests.api.conftest import Api, ApiFactory, break_checkout

INIT = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
HEADERS = {"Accept": "application/json, text/event-stream"}


async def with_key(make_api: ApiFactory, tmp_path: Path, **overrides: Any) -> tuple[Api, str]:
    path = tmp_path / "mcp-keys.json"
    key = KeyStore(path).add("test-client")
    return await make_api(mcp_keys_file=path, **overrides), key


async def test_nobody_gets_in_while_no_key_exists(api: Api) -> None:
    r = await api.anonymous().post("/mcp/", json=INIT, headers={**HEADERS, "Authorization": "Bearer nsk_whatever"})
    assert r.status_code == 401


async def test_the_first_key_works_without_a_restart(make_api: ApiFactory, tmp_path: Path) -> None:
    path = tmp_path / "mcp-keys.json"
    api = await make_api(mcp_keys_file=path)
    key = KeyStore(path).add("added-later")  # another process: the command line tool
    r = await api.anonymous().post("/mcp/", json=INIT, headers={**HEADERS, "Authorization": f"Bearer {key}"})
    assert r.status_code == 200, r.text


async def test_c09_needs_a_valid_key(make_api: ApiFactory, tmp_path: Path) -> None:
    api, _ = await with_key(make_api, tmp_path)
    client = api.anonymous()
    for headers in (HEADERS, {**HEADERS, "Authorization": "Bearer nsk_wrong"}):
        r = await client.post("/mcp/", json=INIT, headers=headers)
        assert r.status_code == 401 and r.json()["error"]["code"] == "unauthenticated"
        assert r.headers["WWW-Authenticate"].startswith("Bearer")
    assert api.audit_actions().count("mcp.auth_failed") == 2
    session = await api.client("approver")  # a browser session is not an MCP key
    assert (await session.post("/mcp/", json=INIT, headers=HEADERS)).status_code == 401


async def test_end_to_end_with_tool_client(make_api: ApiFactory, tmp_path: Path) -> None:
    api, key = await with_key(make_api, tmp_path)
    await break_checkout(await api.client("operator"))
    target = "https://127.0.0.1/mcp/"
    transport = httpx2.ASGITransport(app=api.app)
    async with MCPToolClient(target, settings=api.settings, api_key=key, http_transport=transport) as tools:
        assert {t.name for t in await tools.list_tools()} == set(READ_ONLY_TOOLS)
        outcome = await tools.call("get_alerts", {})
        assert outcome.ok and outcome.result == api.manager.shop.registry().call("get_alerts", {})
        assert outcome.result["items"]
        bad = await tools.call("query_metrics", {"service": "made-up"})
        assert not bad.ok and bad.error
    for tool in api.manager.shop.sim.services():
        assert tool.name  # the shop is still readable after the external client is gone


async def test_mcp_follows_a_reset_shop(make_api: ApiFactory, tmp_path: Path) -> None:
    api, key = await with_key(make_api, tmp_path)
    operator = await api.client("operator")
    await break_checkout(operator)
    assert (await operator.post("/api/v1/sim/reset", json={})).status_code == 200
    transport = httpx2.ASGITransport(app=api.app)
    async with MCPToolClient("https://127.0.0.1/mcp/", api_key=key, http_transport=transport) as tools:
        outcome = await tools.call("get_alerts", {})
    assert outcome.ok and outcome.result is not None
    assert outcome.result["as_of_tick"] == 60 and outcome.result["items"] == []


async def test_c18_mcp_rejects_foreign_hosts(make_api: ApiFactory, tmp_path: Path) -> None:
    api, key = await with_key(make_api, tmp_path)
    headers = {**HEADERS, "Authorization": f"Bearer {key}", "Host": "evil.example"}
    r = await api.anonymous().post("/mcp/", json=INIT, headers=headers)
    assert r.status_code == 400
