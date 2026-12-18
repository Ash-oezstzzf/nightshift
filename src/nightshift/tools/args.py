"""Tool argument specs: one table drives both the JSON schema and the checks (C-29).

Checks are written by hand rather than with a schema library so every rejection can say, in one
short sentence, what a small model should send instead ("unknown service 'checkout-api'; known:
...").
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from nightshift.tools.errors import ToolError

MAX_QUERY_CHARS = 200
MAX_QUERY_WORDS = 12


@dataclass(frozen=True)
class Arg:
    name: str
    type: str  # "string" | "integer" | "boolean"
    description: str
    required: bool = False
    default: Any = None
    enum: tuple[str, ...] | None = None
    minimum: int | None = None
    maximum: int | None = None
    max_length: int | None = None
    noun: str = "value"  # used in error messages: "unknown service 'x'"

    def schema(self) -> dict[str, Any]:
        out: dict[str, Any] = {"type": self.type, "description": self.description}
        if self.enum is not None:
            out["enum"] = list(self.enum)
        if self.minimum is not None:
            out["minimum"] = self.minimum
        if self.maximum is not None:
            out["maximum"] = self.maximum
        if self.max_length is not None:
            out["maxLength"] = self.max_length
        if self.default is not None:
            out["default"] = self.default
        return out


def input_schema(args: tuple[Arg, ...]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {a.name: a.schema() for a in args},
        "required": [a.name for a in args if a.required],
        "additionalProperties": False,
    }


def _check_one(tool: str, a: Arg, value: Any) -> Any:
    if a.type == "boolean":
        if not isinstance(value, bool):
            raise ToolError(f"{a.name} must be true or false")
        return value
    if a.type == "integer":
        if isinstance(value, float) and math.isfinite(value) and value.is_integer():
            value = int(value)
        if isinstance(value, bool) or not isinstance(value, int):
            raise ToolError(f"{a.name} must be a whole number from {a.minimum} to {a.maximum}")
        if (a.minimum is not None and value < a.minimum) or (a.maximum is not None and value > a.maximum):
            raise ToolError(f"{a.name} must be {a.minimum} to {a.maximum}, got {value}")
        return value
    if not isinstance(value, str):
        raise ToolError(f"{a.name} must be a string")
    if a.max_length is not None and len(value) > a.max_length:
        raise ToolError(f"{a.name} is too long ({len(value)} characters); use at most {a.max_length}")
    if a.enum is not None:
        norm = value.strip()
        norm = norm.upper() if all(e.isupper() for e in a.enum) else norm.lower()
        if norm not in a.enum:
            shown = value if len(value) <= 40 else value[:40] + "..."
            raise ToolError(f"unknown {a.noun} {shown!r}; known: {', '.join(a.enum)}")
        return norm
    text = " ".join(value.split())  # collapse whitespace and drop control characters
    text = "".join(ch for ch in text if ch.isprintable())
    if a.required and not text:
        raise ToolError(f"{a.name} must not be empty; give a few plain words")
    if len(text.split()) > MAX_QUERY_WORDS:
        raise ToolError(f"{a.name} has too many words; use at most {MAX_QUERY_WORDS}")
    return text


def check_args(tool: str, specs: tuple[Arg, ...], arguments: Any) -> dict[str, Any]:
    """Validated arguments with defaults filled in. None counts as "not given"."""
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise ToolError("arguments must be a JSON object")
    by_name = {a.name: a for a in specs}
    unknown = sorted(str(k)[:40] for k in arguments if k not in by_name)
    if unknown:
        allowed = ", ".join(by_name) or "none"
        raise ToolError(f"unknown argument(s) for {tool}: {', '.join(unknown)}; allowed: {allowed}")
    out: dict[str, Any] = {}
    for a in specs:
        value = arguments.get(a.name)
        if value is None:
            if a.required:
                raise ToolError(f"{tool} needs {a.name}")
            out[a.name] = a.default
            continue
        out[a.name] = _check_one(tool, a, value)
    return out
