"""The one error type tools raise for bad arguments."""

from __future__ import annotations


class ToolError(ValueError):
    """A tool call the registry refuses. The message is short, safe to show to the model, and says
    what to send instead; it never contains internals."""
