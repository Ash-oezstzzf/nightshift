"""Read-only tools over the simulator (SPEC section 7).

Public API: `ToolRegistry`, `ToolError`, `load_runbooks`, `load_past_incidents`, `parse_runbook`,
`parse_past_incidents`, `RunbookSection`, `PastIncident`, `TOOL_DESCRIPTIONS`.
"""

from __future__ import annotations

from nightshift.tools.errors import ToolError
from nightshift.tools.knowledge import (
    PastIncident,
    RunbookSection,
    load_past_incidents,
    load_runbooks,
    parse_past_incidents,
    parse_runbook,
)
from nightshift.tools.registry import TOOL_DESCRIPTIONS, ToolRegistry

__all__ = [
    "TOOL_DESCRIPTIONS",
    "PastIncident",
    "RunbookSection",
    "ToolError",
    "ToolRegistry",
    "load_past_incidents",
    "load_runbooks",
    "parse_past_incidents",
    "parse_runbook",
]
