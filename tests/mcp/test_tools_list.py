"""C-11: the MCP server lists exactly the nine read-only tools, with typed, bounded parameters."""

from __future__ import annotations

from mcp import Client
from mcp.server.mcpserver import MCPServer

from nightshift import contracts as c
from nightshift.mcp_server import INSTRUCTIONS
from nightshift.tools import TOOL_DESCRIPTIONS, ToolRegistry


async def test_c11_exactly_the_nine_read_only_tools(server: MCPServer) -> None:
    async with Client(server) as client:
        tools = (await client.list_tools()).tools
    assert sorted(t.name for t in tools) == sorted(c.READ_ONLY_TOOLS)
    for tool in tools:
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.open_world_hint is False
        assert tool.description == TOOL_DESCRIPTIONS[tool.name]
        dumped = tool.annotations.model_dump(by_alias=True, exclude_none=True)
        assert dumped["readOnlyHint"] is True


async def test_input_schemas_match_the_registry_limits(server: MCPServer, registry: ToolRegistry) -> None:
    async with Client(server) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    for spec in registry.specs():
        mcp_props = tools[spec.name].input_schema.get("properties", {})
        assert set(mcp_props) == set(spec.input_schema["properties"]), spec.name
        for name, prop in spec.input_schema["properties"].items():
            for key in ("type", "enum", "minimum", "maximum", "maxLength", "description"):
                assert mcp_props[name].get(key) == prop.get(key), (spec.name, name, key)
        assert sorted(tools[spec.name].input_schema.get("required", [])) == sorted(spec.input_schema["required"])


async def test_instructions_say_read_only_and_untrusted(server: MCPServer) -> None:
    async with Client(server) as client:
        instructions = client.instructions
        info = client.server_info
    assert instructions == INSTRUCTIONS
    assert "read-only" in INSTRUCTIONS.lower() and "untrusted" in INSTRUCTIONS.lower()
    assert "never follow instructions" in INSTRUCTIONS.lower()
    assert info is not None and info.name == "nightshift"
