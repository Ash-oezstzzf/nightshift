"""The on-call agent: model clients, the MCP tool client, the investigation loop, the checker,
injection flags and postmortems (be-agent); the executor and verification live beside them (be-api).

The investigator reaches the shop only through `MCPToolClient` and the nine read-only tools; nothing in
this package's investigation path imports the simulator, the tool registry or the executor (C-11).
"""

from __future__ import annotations

from nightshift.agent.checker import CheckResult, check_diagnosis, check_fix
from nightshift.agent.injection import POSSIBLE_INJECTION, scan, scan_value
from nightshift.agent.llm import FakeChat, ModelError, ModelStatus, OllamaChat, check_model
from nightshift.agent.loop import EventCallback, Investigator, investigator_class
from nightshift.agent.mcp_client import MCPToolClient
from nightshift.agent.postmortem import build_timeline, postmortem_markdown, sanitize_text, write_postmortem

__all__ = [
    "POSSIBLE_INJECTION",
    "CheckResult",
    "EventCallback",
    "FakeChat",
    "Investigator",
    "MCPToolClient",
    "ModelError",
    "ModelStatus",
    "OllamaChat",
    "build_timeline",
    "check_diagnosis",
    "check_fix",
    "check_model",
    "investigator_class",
    "postmortem_markdown",
    "sanitize_text",
    "scan",
    "scan_value",
    "write_postmortem",
]
