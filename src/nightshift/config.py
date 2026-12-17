"""Settings from environment variables, and the repository paths. Owned by the lead."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNBOOKS_DIR = REPO_ROOT / "runbooks"
DATA_DIR = REPO_ROOT / "data"
SCENARIOS_DIR = REPO_ROOT / "scenarios"
REPLAYS_DIR = REPO_ROOT / "web" / "public" / "replays"


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    return int(raw) if raw else default


@dataclass(frozen=True)
class Settings:
    model: str = "qwen3:4b"
    ollama_url: str = "http://localhost:11434"
    think: bool = False
    step_mode: Literal["schema", "native"] = "schema"
    max_tool_calls: int = 12
    max_steps: int = 16  # model calls in the loop, including rejected steps
    num_ctx: int = 8192
    temperature: float = 0.0
    seed: int = 42
    request_timeout_s: float = 300.0
    runbook_search: Literal["bm25", "hybrid"] = "bm25"
    embed_model: str = "nomic-embed-text"
    verify_ticks: int = 10
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    cors_origins: tuple[str, ...] = field(
        default_factory=lambda: ("http://localhost:4200", "http://127.0.0.1:4200")
    )

    @classmethod
    def from_env(cls) -> Settings:
        d = cls()
        step_mode = os.environ.get("NIGHTSHIFT_STEP_MODE", d.step_mode)
        search = os.environ.get("NIGHTSHIFT_RUNBOOK_SEARCH", d.runbook_search)
        cors = os.environ.get("NIGHTSHIFT_CORS")
        return cls(
            model=os.environ.get("NIGHTSHIFT_MODEL", d.model),
            ollama_url=os.environ.get("OLLAMA_URL", d.ollama_url).rstrip("/"),
            think=_bool("NIGHTSHIFT_THINK", d.think),
            step_mode="native" if step_mode == "native" else "schema",
            max_tool_calls=_int("NIGHTSHIFT_MAX_TOOL_CALLS", d.max_tool_calls),
            max_steps=_int("NIGHTSHIFT_MAX_STEPS", d.max_steps),
            num_ctx=_int("NIGHTSHIFT_NUM_CTX", d.num_ctx),
            seed=_int("NIGHTSHIFT_SEED", d.seed),
            runbook_search="hybrid" if search == "hybrid" else "bm25",
            embed_model=os.environ.get("NIGHTSHIFT_EMBED_MODEL", d.embed_model),
            verify_ticks=_int("NIGHTSHIFT_VERIFY_TICKS", d.verify_ticks),
            api_host=os.environ.get("NIGHTSHIFT_HOST", d.api_host),
            api_port=_int("NIGHTSHIFT_PORT", d.api_port),
            cors_origins=tuple(o.strip() for o in cors.split(",") if o.strip()) if cors else d.cors_origins,
        )
