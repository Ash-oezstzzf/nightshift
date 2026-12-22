"""Serving the built web app from the API, so the browser talks to one origin (SPEC section 10; C-19).

Why hand-written instead of `StaticFiles(html=True)`: the rules are specific. Files are looked up only
inside the dist folder, by a path that is checked segment by segment (no `..`, no hidden files, no
backslashes, drive letters or NUL) and then resolved and confirmed to stay inside the folder, so no
request can read anything else (T-11). There are no directory listings. Hashed build assets get a long
immutable cache; `index.html` and other files get `no-cache` so a deploy is picked up at once. Unknown
paths that look like client routes get `index.html` (the SPA fallback), but never under `/api` or
`/mcp`: those get the JSON 404 envelope. The HTML CSP is added by the security headers middleware for
every `text/html` response.
"""

from __future__ import annotations

import re
from pathlib import Path, PurePosixPath

from fastapi import APIRouter
from fastapi.responses import FileResponse, Response

from nightshift.security.errors import ApiError

# Angular's content hashes are eight characters: upper case for named files, any case after `chunk-`. A
# looser pattern would also match words.
HASHED_ASSET_RE = re.compile(
    r"(?:[-.][A-Z0-9]{8}|^chunk-[A-Za-z0-9_-]{8})\.(?:js|mjs|css|woff2?|ttf|svg|png|jpe?g|webp|ico|map)\Z"
)
SEGMENT_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.@~+-]{0,199}\Z")
MAX_SEGMENTS = 16
LONG_CACHE = "public, max-age=31536000, immutable"
NO_CACHE = "no-cache"
RESERVED_PREFIXES = ("api", "mcp")


def _not_found() -> ApiError:
    return ApiError(404, "not_found")


def safe_relative(path: str) -> PurePosixPath | None:
    """The request path as a safe relative path, or None when any segment is not plainly a name."""
    if not path:
        return PurePosixPath()
    if "\\" in path or "\x00" in path or ":" in path:
        return None
    segments = [s for s in path.split("/") if s]
    if len(segments) > MAX_SEGMENTS or any(not SEGMENT_RE.fullmatch(s) or s.startswith(".") for s in segments):
        return None
    return PurePosixPath(*segments)


def web_router(dist_dir: Path) -> APIRouter:
    """A catch-all route serving `dist_dir`. Register it after every other route."""
    root = dist_dir.resolve()
    index = root / "index.html"
    router = APIRouter()

    def file_response(target: Path, cache: str) -> Response:
        return FileResponse(target, headers={"Cache-Control": cache})

    @router.api_route("/{full_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    def serve(full_path: str) -> Response:
        first = full_path.split("/", 1)[0]
        if first in RESERVED_PREFIXES:
            raise _not_found()
        rel = safe_relative(full_path)
        if rel is None:
            raise _not_found()
        if rel.parts:
            candidate = (root / rel).resolve()
            if not candidate.is_relative_to(root):
                raise _not_found()
            if candidate.is_file():
                if candidate == index:
                    return file_response(candidate, NO_CACHE)
                cache = LONG_CACHE if HASHED_ASSET_RE.search(candidate.name) else NO_CACHE
                return file_response(candidate, cache)
            if "." in rel.name:  # looks like a file that does not exist: no HTML for asset requests
                raise _not_found()
        if not index.is_file():
            raise _not_found()
        return file_response(index, NO_CACHE)

    return router


def dist_available(dist_dir: Path) -> bool:
    return (dist_dir / "index.html").is_file()


__all__ = ["LONG_CACHE", "NO_CACHE", "dist_available", "safe_relative", "web_router"]
