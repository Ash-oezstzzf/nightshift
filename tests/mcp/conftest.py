"""Fixtures for the MCP tests: a registry over the kitchen-sink scenario and an MCP server."""

from __future__ import annotations

import pytest
from mcp.server.mcpserver import MCPServer

from nightshift.mcp_server import build_mcp_server
from nightshift.sim import Simulator
from nightshift.tools import ToolRegistry
from tests.sim.factories import kitchen_sink_scenario


@pytest.fixture(scope="module")
def registry() -> ToolRegistry:
    return ToolRegistry(Simulator.from_scenario(kitchen_sink_scenario()))


@pytest.fixture
def server(registry: ToolRegistry) -> MCPServer:
    return build_mcp_server(lambda: registry)
