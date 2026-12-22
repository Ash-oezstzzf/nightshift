"""The v1 HTTP API: shop control, investigations, approvals, SSE, readiness and the web app (be-api).

Public API: `create_app(settings=None, model=None) -> FastAPI` (see `nightshift.api.app`);
`python -m nightshift.api` serves it with uvicorn.
"""

from __future__ import annotations

from nightshift.api.app import create_app

__all__ = ["create_app"]
