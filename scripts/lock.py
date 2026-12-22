"""Rebuild requirements/runtime.txt and requirements/dev.txt with exact versions and hashes.

Why a script and not plain pip-compile: it resolves for the machine it runs on and drops the platform
marker of transitive packages. Locked on Windows, `pywin32` would then break every Linux install, so
the marker is put back here. Run: `python scripts/lock.py` (add `--upgrade` for newer versions).
"""

from __future__ import annotations

import os
import re
import subprocess  # nosec B404 - runs one fixed command
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WINDOWS_ONLY = ("colorama", "pywin32")
TARGETS: dict[str, list[str]] = {
    "requirements/runtime.txt": [],
    "requirements/dev.txt": ["--all-build-deps", "--extra", "dev"],
}


def mark_windows_only(text: str) -> str:
    """Add `; sys_platform == "win32"` to the pins of Windows-only packages (safe to repeat)."""
    names = "|".join(WINDOWS_ONLY)
    return re.sub(rf"(?m)^((?:{names})==[^\s;\\]+)(?= \\$)", r'\1 ; sys_platform == "win32"', text)


def main() -> int:
    (ROOT / "requirements").mkdir(exist_ok=True)
    env = {**os.environ, "CUSTOM_COMPILE_COMMAND": "python scripts/lock.py"}
    base = [sys.executable, "-m", "piptools", "compile", "-q", "--generate-hashes", "--strip-extras", "--allow-unsafe"]
    upgrade = ["--upgrade"] if "--upgrade" in sys.argv[1:] else []
    for target, extra in TARGETS.items():
        command = [*base, *upgrade, *extra, "-o", target, "pyproject.toml"]
        subprocess.run(command, cwd=ROOT, env=env, check=True)  # noqa: S603  # nosec B603 - fixed arguments, no shell
        path = ROOT / target
        path.write_text(mark_windows_only(path.read_text(encoding="utf-8")), encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
