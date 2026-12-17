"""Shared pytest setup. Tests never call Ollama unless NIGHTSHIFT_LIVE_TESTS=1 (marker `live`)."""

from __future__ import annotations

import os

import pytest


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "live: needs a running Ollama with qwen3:4b (opt in: NIGHTSHIFT_LIVE_TESTS=1)")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if os.environ.get("NIGHTSHIFT_LIVE_TESTS") == "1":
        return
    skip = pytest.mark.skip(reason="live model test; set NIGHTSHIFT_LIVE_TESTS=1 to run")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip)
