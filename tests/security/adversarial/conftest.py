"""Shared fixtures of the adversarial suite: the real app with a scripted model, never Ollama.

A comment `QA-xx` names the finding in docs/security/review-backend.md that the test was written for.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from nightshift.contracts import ChatResult
from tests.api.conftest import ScriptedModel, make_api, users_template

__all__ = ["HookedModel", "make_api", "users_template"]

Hook = Callable[[str, dict[str, Any]], dict[str, Any] | str]


@dataclass
class HookedModel(ScriptedModel):
    """The scripted model with every reply passed through `hook(kind, reply)`; kind is step,
    diagnosis or postmortem. A hook may return a dict or raw text."""

    hook: Hook = lambda _kind, reply: reply

    async def respond(
        self, messages: list[dict[str, Any]], tools: Any, format: dict[str, Any] | None, think: bool
    ) -> ChatResult:
        props = (format or {}).get("properties", {})
        kind = "postmortem" if "follow_ups" in props else "diagnosis" if "root_cause" in props else "step"
        reply = await super().respond(messages, tools, format, think)
        out = self.hook(kind, json.loads(reply.content))
        return ChatResult(content=out if isinstance(out, str) else json.dumps(out))
