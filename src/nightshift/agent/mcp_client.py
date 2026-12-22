"""The agent's only way to reach the shop: an MCP client limited to the read-only tools (C-11).

Why a wrapper around `mcp.Client`: the loop needs a small, typed `contracts.ToolClient` that never
raises for tool problems (a failing tool is evidence the model should see, not a crash), applies a
per-call timeout, and refuses any tool name outside the read-only allow-list even if a server were to
offer one (defence in depth on top of the server having no write tools). Error text from the server is
capped; transport failures become one fixed message so no exception text reaches the model or a client.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Iterable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from types import TracebackType
from typing import Any
from urllib.parse import urlsplit

import httpx2
from mcp import Client, MCPError
from mcp.client.streamable_http import streamable_http_client
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent
from mcp_types.jsonrpc import REQUEST_TIMEOUT
from pydantic import ValidationError

from nightshift.config import Settings
from nightshift.contracts import READ_ONLY_TOOLS, ToolCallOutcome, ToolSpec

log = logging.getLogger(__name__)

MAX_ERROR_CHARS = 500
MAX_LIST_PAGES = 10
_TIMEOUT_MARGIN_S = 1.0


def _validate_url(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
        raise ValueError("MCP URL must be an http(s) URL without credentials")
    return url


class MCPToolClient:
    """`contracts.ToolClient` over `mcp.Client`, as an async context manager.

    `target` is an `MCPServer` (in-process: the API's investigator, tests, evals) or a streamable-HTTP
    URL such as `http://127.0.0.1:8000/mcp/`, optionally with a bearer `api_key` (never logged). Only
    tools named in `allowed_tools` (default: the nine read-only tools) are listed or called."""

    def __init__(
        self,
        target: str | MCPServer,
        *,
        settings: Settings | None = None,
        api_key: str | None = None,
        allowed_tools: Iterable[str] = READ_ONLY_TOOLS,
        http_transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings or Settings()
        self._target: str | MCPServer = _validate_url(target) if isinstance(target, str) else target
        if api_key is not None and not isinstance(target, str):
            raise ValueError("an API key only applies to an MCP URL")
        self._api_key = api_key
        self._allowed = frozenset(allowed_tools)
        self._transport = http_transport  # tests mount an ASGI app here; production uses the network
        self._connection: AbstractAsyncContextManager[Client] | None = None
        self._client: Client | None = None

    @asynccontextmanager
    async def _connect(self) -> AsyncIterator[Client]:
        """Nested `async with`, not an `AsyncExitStack`: when an investigation is cancelled, the SDK (2.4) can
        raise an exception whose context chain is a loop, and the stack would follow that loop for ever,
        blocking the whole service."""
        timeout = self.settings.tool_timeout_s
        if not isinstance(self._target, str):
            async with Client(self._target, read_timeout_seconds=timeout) as client:
                yield client
            return
        headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
        async with (
            httpx2.AsyncClient(
                headers=headers, transport=self._transport, timeout=timeout, trust_env=False, follow_redirects=False
            ) as http,
            Client(streamable_http_client(self._target, http_client=http), read_timeout_seconds=timeout) as client,
        ):
            yield client

    async def __aenter__(self) -> MCPToolClient:
        connection = self._connect()
        self._client = await connection.__aenter__()
        self._connection = connection
        return self

    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        connection, self._connection, self._client = self._connection, None, None
        if connection is not None:
            await connection.__aexit__(exc_type, exc, tb)

    def _require(self) -> Client:
        if self._client is None:
            raise RuntimeError("MCPToolClient must be used as an async context manager")
        return self._client

    async def list_tools(self) -> list[ToolSpec]:
        """The allowed tools the server offers, with their input schemas."""
        client = self._require()
        specs: list[ToolSpec] = []
        cursor: str | None = None
        for _ in range(MAX_LIST_PAGES):
            page = await client.list_tools(cursor=cursor)
            for tool in page.tools:
                if tool.name in self._allowed:
                    specs.append(
                        ToolSpec(name=tool.name, description=tool.description or "", input_schema=tool.input_schema)
                    )
            cursor = page.next_cursor
            if not cursor:
                break
        return specs

    async def call(self, name: str, arguments: dict[str, Any]) -> ToolCallOutcome:
        """Call one tool. Never raises for tool or transport failures: returns ok=False instead."""
        started = time.monotonic()

        def failed(message: str) -> ToolCallOutcome:
            return ToolCallOutcome(ok=False, error=message, duration_ms=_ms(started))

        if name not in self._allowed:
            return failed(f"tool {name!r} is not available; only read-only tools can be called")
        client = self._require()
        timeout = self.settings.tool_timeout_s
        try:
            async with asyncio.timeout(timeout + _TIMEOUT_MARGIN_S):
                result = await client.call_tool(name, arguments, read_timeout_seconds=timeout)
        except TimeoutError:
            return failed(f"the tool did not answer within {timeout:g} s")
        except MCPError as exc:
            if exc.code == REQUEST_TIMEOUT:
                return failed(f"the tool did not answer within {timeout:g} s")
            log.warning("mcp tool call failed", extra={"tool": name, "error_type": type(exc).__name__})
            return failed("the tool call failed")
        except (ValidationError, httpx2.HTTPError, OSError) as exc:
            log.warning("mcp transport failed", extra={"tool": name, "error_type": type(exc).__name__})
            return failed("the tool call failed")
        return _outcome(result, started)


def _ms(started: float) -> float:
    return round((time.monotonic() - started) * 1000, 1)


def _text(result: CallToolResult) -> str:
    return "\n".join(part.text for part in result.content if isinstance(part, TextContent))


def _outcome(result: CallToolResult, started: float) -> ToolCallOutcome:
    if result.is_error:
        message = _text(result).strip() or "the tool reported an error"
        return ToolCallOutcome(ok=False, error=message[:MAX_ERROR_CHARS], duration_ms=_ms(started))
    data: object = result.structured_content
    if not isinstance(data, dict):
        try:
            data = json.loads(_text(result))
        except ValueError:
            data = None
    if not isinstance(data, dict):
        return ToolCallOutcome(ok=False, error="the tool returned no structured result", duration_ms=_ms(started))
    return ToolCallOutcome(ok=True, result=data, duration_ms=_ms(started))


__all__ = ["MCPToolClient"]
