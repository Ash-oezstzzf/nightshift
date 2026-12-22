"""Runbooks and past incidents: loaded only from fixed folders by fixed names (C-19).

`load_runbooks()` reads `config.RUNBOOKS_DIR/*.md` whose names are plain slugs, skipping links and
anything that resolves outside the folder; `load_past_incidents()` reads exactly
`config.DATA_DIR/past_incidents.json`. Neither takes a path, so no request can choose a file.
Sizes are capped. The text is still untrusted data for the model (T-48).
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from nightshift import config
from nightshift import contracts as c

RUNBOOK_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,60}\.md\Z")
INCIDENTS_FILE = "past_incidents.json"
MAX_RUNBOOK_BYTES = 64 * 1024
MAX_RUNBOOKS = 50
MAX_INCIDENTS_BYTES = 256 * 1024
MAX_INCIDENTS = 200


class RunbookSection(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    runbook: str  # slug from the file name
    title: str  # the runbook's "# " title
    section: str  # slug of the "## " heading
    heading: str
    text: str


class PastIncident(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    slug: str = Field(pattern=r"^pm-\d{3}$")
    title: str = Field(min_length=1, max_length=120)
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    services: list[str] = Field(min_length=1, max_length=6)
    category: c.Category
    summary: str = Field(min_length=1, max_length=700)
    resolution: str = Field(min_length=1, max_length=500)

    @property
    def id(self) -> str:
        return c.incident_id(self.slug)


def slugify(text: str) -> str:
    out = "".join(ch if ch.isascii() and ch.isalnum() else "-" for ch in text.lower())
    return "-".join(part for part in out.split("-") if part) or "section"


def parse_runbook(slug: str, text: str) -> list[RunbookSection]:
    """Split one runbook at its `## ` headings. Text before the first heading becomes `overview`."""
    if not RUNBOOK_NAME_RE.match(f"{slug}.md"):
        raise ValueError("runbook slugs are lower-case letters, digits and hyphens")
    title = slug
    chunks: list[tuple[str, list[str]]] = [("Overview", [])]
    for line in text.splitlines():
        if line.startswith("# ") and title == slug:
            title = line[2:].strip() or slug
        elif line.startswith("## "):
            chunks.append((line[3:].strip(), []))
        else:
            chunks[-1][1].append(line)
    sections: list[RunbookSection] = []
    seen: set[str] = set()
    for heading, body in chunks:
        content = "\n".join(body).strip()
        if not content:
            continue
        sec = slugify(heading)
        base, n = sec, 2
        while sec in seen:
            sec, n = f"{base}-{n}", n + 1
        seen.add(sec)
        sections.append(
            RunbookSection(
                id=c.runbook_id(slug, sec), runbook=slug, title=title, section=sec, heading=heading, text=content
            )
        )
    return sections


def _inside(path: Path, folder: Path) -> bool:
    try:
        return path.resolve(strict=True).parent == folder.resolve(strict=True)
    except OSError:
        return False


@lru_cache(maxsize=1)
def load_runbooks() -> tuple[RunbookSection, ...]:
    """All runbook sections from `config.RUNBOOKS_DIR` (cached for the process)."""
    folder = config.RUNBOOKS_DIR
    if not folder.is_dir():
        return ()
    sections: list[RunbookSection] = []
    names = sorted(p.name for p in folder.iterdir() if RUNBOOK_NAME_RE.match(p.name))[:MAX_RUNBOOKS]
    for name in names:
        path = folder / name
        if path.is_symlink() or not path.is_file() or not _inside(path, folder):
            continue
        if path.stat().st_size > MAX_RUNBOOK_BYTES:
            continue
        sections.extend(parse_runbook(name[:-3], path.read_text(encoding="utf-8")))
    return tuple(sections)


def parse_past_incidents(raw: str | bytes) -> tuple[PastIncident, ...]:
    data = json.loads(raw)
    if not isinstance(data, list) or len(data) > MAX_INCIDENTS:
        raise ValueError(f"past incidents must be a JSON list of at most {MAX_INCIDENTS} items")
    incidents = tuple(PastIncident.model_validate(item) for item in data)
    if len({i.slug for i in incidents}) != len(incidents):
        raise ValueError("past incident slugs must be unique")
    return incidents


@lru_cache(maxsize=1)
def load_past_incidents() -> tuple[PastIncident, ...]:
    """The past incidents in `config.DATA_DIR/past_incidents.json` (cached for the process)."""
    path = config.DATA_DIR / INCIDENTS_FILE
    if path.is_symlink() or not path.is_file() or not _inside(path, config.DATA_DIR):
        return ()
    if path.stat().st_size > MAX_INCIDENTS_BYTES:
        raise ValueError("past incidents file is too large")
    return parse_past_incidents(path.read_bytes())
