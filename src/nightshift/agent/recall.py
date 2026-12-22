"""A search query for "have we seen this before?", made by code from what is known at the start."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

LOGS_REASON = "Second look: read the logs of the suspected service."
PAST_REASON = "Second look: find similar past incidents."
MAX_PATTERNS = 3
MAX_QUERY_CHARS = 200  # the longest query the search tools accept


def recall_query(alerts: Sequence[dict[str, Any]], patterns: Sequence[dict[str, Any]]) -> str:
    """Alert names of the services that fire, then their most frequent warnings and errors."""
    names = [f"{a['service']} {str(a['rule']).replace('_', ' ')}" for a in alerts]
    lines = [str(p["template"]) for p in patterns if p.get("level") in ("ERROR", "WARN")][:MAX_PATTERNS]
    return ". ".join(dict.fromkeys([*names, *lines]))[:MAX_QUERY_CHARS]
