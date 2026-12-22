"""Reading JSON that a model wrote."""

from __future__ import annotations

import json
from typing import Any


def load_model_json(text: str | bytes) -> Any:
    """`json.loads` for text a model wrote; anything unusable is a ValueError. Deep nesting raises
    RecursionError in the standard library. A lone surrogate (`"\\ud800"`) parses but can never be sent
    or stored as UTF-8, so it becomes "?"."""
    try:
        value = json.loads(text)
        return json.loads(json.dumps(value, ensure_ascii=False).encode("utf-8", "replace"))
    except RecursionError:
        raise ValueError("nested too deeply") from None
