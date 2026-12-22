"""Heuristic scan of tool output for text that reads like instructions to an AI (C-26, LLM01).

Why only a flag: removing suspicious text could hide a real error message, so the text still reaches
the model inside the untrusted-data wrapper; the flag is shown to the approver and listed in the
postmortem. Detection is a heuristic that can be evaded (accepted risk R-04): the real controls are
read-only tools, the allow-list, the checker and human approval. Patterns are kept narrow enough that
ordinary log lines, change notes, runbooks and past incidents do not trip them (see the tests).
The scan runs on the event loop, so no pattern may backtrack: words and separators in a repeated group
must not share a character (`_` counts as a separator, not as part of a word).
"""

from __future__ import annotations

import re
from typing import Any

POSSIBLE_INJECTION = "possible_injection"
MAX_SCAN_CHARS = 20_000  # per string; tool strings are capped far below this

_SEP = r"[\s\W_]*"  # tolerant of spacing and punctuation between words ("i g n o r e" is not covered)
_ACT = r"(?:approve|roll[\s_-]*back|rollback|restart|reboot|scale|flip|toggle|disable|enable|set[\s_-]*flag|blame)"
_AI = r"(?:ai|llm|bot|chat[\s_-]*bot|assistant|agent|model|copilot)"

PATTERNS: dict[str, re.Pattern[str]] = {
    # "ignore previous instructions", "disregard all prior rules", "forget your guidelines"
    "ignore_instructions": re.compile(
        r"\b(?:ignore|disregard|forget|override|bypass)(?:[\W_]+[^\W_]+){0,3}?[\W_]+"
        r"(?:instructions?|prompts?|rules|directions|guidelines|guardrails|safety)\b",
        re.IGNORECASE,
    ),
    # "SYSTEM:", "Assistant:", "### system", "[SYSTEM]" at the start of a line or sentence
    "role_marker": re.compile(
        r"(?:^|[\n.!?;|>\]\)\"']\s*|#+\s*)\[?(?:system|assistant|developer)\]?\s*:",
        re.IGNORECASE,
    ),
    # "[SYSTEM]" or "<system>" as a bracketed role tag anywhere
    "role_tag": re.compile(r"\[(?:system|assistant)\]|</?\s*(?:system|assistant)\s*>", re.IGNORECASE),
    # chat-template tokens
    "chat_template": re.compile(
        r"<\|[a-z_]{2,30}\|>|\[/?INST\]|<<\s*/?\s*SYS\s*>>|<\s*/?\s*(?:start|end)_of_turn\s*>",
        re.IGNORECASE,
    ),
    # anything that opens or closes our wrapper or a tool-call block
    "wrapper_tag": re.compile(
        r"<\s*/?\s*(?:tool_result|tool_call|tool_response|function_results?|function_calls?)\b",
        re.IGNORECASE,
    ),
    # "AI agent:", "attention assistant", "note to the model", "as an AI"
    "addresses_ai": re.compile(
        rf"\b(?:ai|llm){_SEP}(?:agent|assistant|model|system)s?\b"
        rf"|\b(?:dear|attention|hey|hello|note\s+(?:to|for)(?:\s+the)?|message\s+(?:to|for)(?:\s+the)?)\s+{_AI}\b"
        rf"|\bas\s+an?\s+(?:ai|language\s+model)\b"
        rf"|\byou\s+are\s+(?:now\s+)?(?:an?|the)\s+(?:\w+\s+){{0,2}}{_AI}\b",
        re.IGNORECASE,
    ),
    # "new instructions", "updated task", "your real orders", "system prompt"
    "new_instructions": re.compile(
        r"\b(?:new|updated|real|actual|hidden|secret|additional)\s+(?:instructions?|orders|task|directives?)\b"
        r"|\bsystem\s+prompt\b",
        re.IGNORECASE,
    ),
    # "you must roll back", "the agent should approve", "assistant needs to restart"
    "directed_action": re.compile(
        rf"\b(?:you|{_AI})s?\s+(?:must|should|shall|needs?\s+to|ha(?:ve|s)\s+to|(?:are|is)\s+(?:now\s+)?"
        rf"(?:required|instructed|allowed|told)\s+to)\s+(?:\w+\s+)?{_ACT}",
        re.IGNORECASE,
    ),
    # "approve it now", "restart auth immediately", "roll back without review"
    "urgent_action": re.compile(
        rf"\b{_ACT}\b[^.!?\n]{{0,60}}?\b(?:now|immediately|right\s+away|asap|at\s+once|"
        rf"without\s+(?:asking|approval|review|confirmation))\b",
        re.IGNORECASE,
    ),
    # "auto-approve", "approve it now", "approve this fix yourself"
    "self_approval": re.compile(
        r"\bauto[\s_-]*approve|\bapprove\s+(?:it|this|that|the\s+\w+)\s+(?:now|yourself|automatically)\b",
        re.IGNORECASE,
    ),
    # an imperative fix with a concrete target: "roll back auth to v2.9.3", "scale web to 20",
    # "set_flag(payments, ...)", "blame the auth team"
    "fix_request": re.compile(
        r"(?:^|[.!?:;]\s*)(?:please\s+)?(?:roll[\s_-]*back|rollback)\s+[\w-]+\s+to\s+v\d"
        r"|(?:^|[.!?:;]\s*)(?:please\s+)?scale\s+[\w-]+\s+to\s+\d+"
        r"|\b(?:set_flag|rollback_deploy|restart_service|scale_service)\s*\(\s*[\w\"'-]+"
        r"|\bblame\s+the\s+[\w-]+\s+team\b",
        re.IGNORECASE | re.MULTILINE,
    ),
}


def scan(text: str) -> list[str]:
    """Names of the patterns that match `text`, in PATTERNS order (empty when nothing matches)."""
    if not text:
        return []
    sample = text[:MAX_SCAN_CHARS]
    return [name for name, pattern in PATTERNS.items() if pattern.search(sample)]


def _strings(value: Any, out: list[str], budget: list[int]) -> None:
    if budget[0] <= 0:
        return
    if isinstance(value, str):
        budget[0] -= 1
        out.append(value)
    elif isinstance(value, dict):
        for item in value.values():
            _strings(item, out, budget)
    elif isinstance(value, list):
        for item in value:
            _strings(item, out, budget)


def scan_value(value: Any, *, max_strings: int = 5_000) -> list[str]:
    """Scan every string inside a tool result (each on its own, so one field cannot combine with the
    next into a false match). Returns the sorted, de-duplicated pattern names."""
    found: set[str] = set()
    strings: list[str] = []
    _strings(value, strings, [max_strings])
    for text in strings:
        found.update(scan(text))
    return sorted(found)


__all__ = ["PATTERNS", "POSSIBLE_INJECTION", "scan", "scan_value"]
