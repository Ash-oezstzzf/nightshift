"""Write the committed OpenAPI document, or check it is current (SPEC section 17).

    python scripts/export_openapi.py           # writes docs/api/openapi.json
    python scripts/export_openapi.py --check   # exits 1 if the committed file differs (CI)

The document is generated from the real app (`create_app` with `expose_openapi=True`, a throwaway
audit log and no users or keys), serialised with sorted keys and two-space indentation so the output
is byte-stable across runs and platforms.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from nightshift.agent.llm import FakeChat
from nightshift.api import create_app
from nightshift.config import REPO_ROOT, Settings

OPENAPI_PATH = REPO_ROOT / "docs" / "api" / "openapi.json"


def build_spec() -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="nightshift-openapi-") as tmp:
        settings = Settings(expose_openapi=True, serve_web=False, audit_log=Path(tmp) / "audit.jsonl")
        app = create_app(settings, FakeChat([]))
        return app.openapi()


def render(spec: dict[str, Any]) -> str:
    return json.dumps(spec, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export or check docs/api/openapi.json.")
    parser.add_argument("--check", action="store_true", help="fail if the committed file is not current")
    parser.add_argument("--out", type=Path, default=OPENAPI_PATH, help="where the document lives")
    args = parser.parse_args(argv)
    text = render(build_spec())
    path: Path = args.out
    if args.check:
        current = path.read_text(encoding="utf-8") if path.is_file() else None
        if current != text:
            print(f"{path} is out of date; run: python scripts/export_openapi.py", file=sys.stderr)
            return 1
        print(f"{path} is current")
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
