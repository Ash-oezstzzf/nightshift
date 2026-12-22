"""Choosing scenarios, and the evaluator's own labels for them.

Why labels are derived here instead of written into the files' `tags`: the API shows `tags` to any
viewer (`Scenario.public()`), and a tag such as "healthy" or "bad_deploy" would give the answer away
(C-21, T-18). Files carry only the neutral `think_subset` tag; the rest comes from their structure.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from typing import Literal

from nightshift.contracts import CATEGORIES, Scenario

SplitChoice = Literal["dev", "heldout", "all"]
THINK_TAG = "think_subset"
HEALTHY = "healthy"
MULTI_FAULT = "multi_fault"
GROUPS: tuple[str, ...] = (*CATEGORIES, HEALTHY, MULTI_FAULT)


class SelectionError(ValueError):
    """The requested scenarios do not exist (the message is safe to print)."""


def group_of(scenario: Scenario) -> str:
    """The one row of the per-category table a scenario counts in."""
    if not scenario.truth.incident:
        return HEALTHY
    if len(scenario.truth.root_causes) > 1:
        return MULTI_FAULT
    return scenario.truth.root_causes[0].category


def labels_of(scenario: Scenario) -> list[str]:
    """File tags plus derived labels; `--tag` matches any of them."""
    labels = [*scenario.tags, group_of(scenario)]
    if scenario.injections:
        labels.append("injection")
    if scenario.truth.incident and scenario.noise:
        labels.append("red_herring")
    if scenario.trigger.kind == "report":
        labels.append("report")
    return list(dict.fromkeys(labels))


def select(
    scenarios: Sequence[Scenario],
    *,
    split: SplitChoice = "all",
    only: Sequence[str] = (),
    tag: str | None = None,
    limit: int | None = None,
) -> list[Scenario]:
    """Filter by split, then IDs, then tag, then cut to `limit`. An unknown ID or an empty result is an
    error, so a typo can never turn into a report about nothing."""
    known = {s.id for s in scenarios}
    missing = [i for i in only if i not in known]
    if missing:
        raise SelectionError(f"unknown scenario(s): {', '.join(m[:80] for m in missing)}")
    chosen = [s for s in scenarios if split == "all" or s.split == split]
    if only:
        chosen = [s for s in chosen if s.id in set(only)]
    if tag is not None:
        chosen = [s for s in chosen if tag in labels_of(s)]
    chosen = sorted(chosen, key=lambda s: s.id)[:limit]
    if not chosen:
        raise SelectionError("no scenario matches this selection")
    return chosen


def fingerprint(scenarios: Sequence[Scenario]) -> str:
    """SHA-256 over the scenarios' content, so two reports can be checked for the same test set."""
    payload = [s.model_dump(mode="json") for s in sorted(scenarios, key=lambda s: s.id)]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
