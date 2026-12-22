"""The lockfiles must install on Linux: Windows-only pins carry a platform marker, and all have hashes."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from scripts.lock import TARGETS, WINDOWS_ONLY, mark_windows_only

ROOT = Path(__file__).resolve().parents[2]


def test_marker_is_added_once_and_only_to_windows_packages() -> None:
    text = "colorama==0.4.6 \\\n    --hash=sha256:aa\nclick==8.1.0 \\\n    --hash=sha256:bb\n"
    marked = mark_windows_only(text)
    assert 'colorama==0.4.6 ; sys_platform == "win32" \\' in marked
    assert "click==8.1.0 \\" in marked
    assert mark_windows_only(marked) == marked


@pytest.mark.parametrize("name", sorted(TARGETS))
def test_committed_lockfiles_have_markers_and_hashes(name: str) -> None:
    text = (ROOT / name).read_text(encoding="utf-8")
    pins = re.findall(r"(?m)^([A-Za-z0-9_.\-]+)==(.*)$", text)
    assert pins
    for package, rest in pins:
        assert rest.endswith("\\"), f"{package} has no hash"
        if package in WINDOWS_ONLY:
            assert 'sys_platform == "win32"' in rest
