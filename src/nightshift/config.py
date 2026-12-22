"""Settings from environment variables, and the repository paths. Owned by the lead.

Secure by default: the environment defaults to production, which refuses unsafe options (development
users, insecure cookies, wildcard CORS). Secrets never live here or in the repository: users and MCP
keys are read from files whose paths come from the environment (see SPEC.md section 15).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNBOOKS_DIR = REPO_ROOT / "runbooks"
DATA_DIR = REPO_ROOT / "data"
SCENARIOS_DIR = REPO_ROOT / "scenarios"
REPLAYS_DIR = REPO_ROOT / "web" / "public" / "replays"
WEB_DIST_DIR = REPO_ROOT / "web" / "dist" / "nightshift-web" / "browser"
VAR_DIR = REPO_ROOT / "var"  # runtime state for local runs (gitignored): audit log, users, keys
MODELS_DIR = REPO_ROOT / ".models"  # optional search models (scripts/fetch_models.py)


class ConfigError(ValueError):
    """Raised at startup when the configuration is unsafe or invalid."""


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    value = raw.strip().lower()
    if value in ("1", "true", "yes", "on"):
        return True
    if value in ("0", "false", "no", "off"):
        return False
    raise ConfigError(f"{name} must be true or false, not {raw!r}")


def _int(name: str, default: int, lo: int, hi: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, not {raw!r}") from exc
    if not lo <= value <= hi:
        raise ConfigError(f"{name} must be between {lo} and {hi}, not {value}")
    return value


def _path(name: str, default: Path | None) -> Path | None:
    raw = os.environ.get(name)
    return Path(raw) if raw else default


@dataclass(frozen=True)
class Settings:
    # Environment
    env: Literal["production", "development"] = "production"
    debug: bool = False  # development only: full tracebacks in the server log (never in responses)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    # Model (Ollama)
    model: str = "qwen3:4b"
    ollama_url: str = "http://localhost:11434"
    think: bool = False
    step_mode: Literal["schema", "native"] = "schema"
    num_ctx: int = 8192
    num_gpu: int = -1  # model layers on the GPU; -1 lets Ollama decide (it can be too careful on 4 GB cards)
    temperature: float = 0.0
    seed: int = 42
    request_timeout_s: float = 180.0  # one model call
    connect_timeout_s: float = 5.0
    num_predict_step: int = 512  # output cap for one investigation step
    num_predict_answer: int = 1024  # output cap for the diagnosis and the postmortem

    # Agent budgets (LLM10: unbounded consumption)
    max_tool_calls: int = 12
    max_steps: int = 16  # model calls in the loop, including rejected steps
    first_look: bool = True  # fetch the alerts and recent changes before the first model step
    agent: Literal["loop", "graph"] = "loop"  # the graph needs the optional LangGraph package
    second_look: bool = True  # graph only: read the logs of the blamed service before the report
    max_total_tokens: int = 60_000  # prompt + completion across one investigation
    max_wall_s: int = 600  # one investigation
    tool_timeout_s: float = 10.0  # one MCP tool call

    # Retrieval
    runbook_search: Literal["bm25", "hybrid", "reranked"] = "bm25"  # the last two need the optional models

    # Fix verification
    verify_ticks: int = 10

    # HTTP server
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    cors_origins: tuple[str, ...] = ()  # same origin by default: the API serves the web app
    allowed_hosts: tuple[str, ...] = ("127.0.0.1", "localhost", "[::1]")  # Host header allow-list (DNS rebinding)
    max_body_bytes: int = 16_384
    serve_web: bool = True  # serve web/dist from the API (same origin)
    web_dist_dir: Path = WEB_DIST_DIR
    expose_openapi: bool = False  # /api/v1/openapi.json; on by default only in development
    hsts: bool = False  # set behind TLS
    trust_proxy: bool = False  # take the client IP from X-Forwarded-For only behind a trusted proxy

    # Identity, sessions, MCP keys, audit
    users_file: Path | None = None  # JSON written by `python -m nightshift.security users add`
    mcp_keys_file: Path | None = None  # JSON written by `python -m nightshift.security keys add`
    dev_users: bool = False  # development only: random passwords for viewer/operator/approver, printed once
    cookie_secure: bool = True
    session_idle_s: int = 1800
    session_absolute_s: int = 43_200
    audit_log: Path = VAR_DIR / "audit.jsonl"

    # Rate limits (per minute unless noted)
    rate_login_per_ip: int = 10
    rate_reads_per_user: int = 300
    rate_writes_per_user: int = 60
    rate_investigations_per_user_hour: int = 10
    rate_mcp_per_key: int = 120
    max_streams_per_user: int = 5
    max_incidents_kept: int = 200

    @classmethod
    def from_env(cls) -> Settings:
        d = cls()
        env_raw = os.environ.get("NIGHTSHIFT_ENV", d.env).strip().lower()
        if env_raw not in ("production", "development"):
            raise ConfigError(f"NIGHTSHIFT_ENV must be production or development, not {env_raw!r}")
        env: Literal["production", "development"] = "development" if env_raw == "development" else "production"
        dev = env == "development"
        step_mode = os.environ.get("NIGHTSHIFT_STEP_MODE", d.step_mode)
        if step_mode not in ("schema", "native"):
            raise ConfigError(f"NIGHTSHIFT_STEP_MODE must be schema or native, not {step_mode!r}")
        search = os.environ.get("NIGHTSHIFT_RUNBOOK_SEARCH", d.runbook_search)
        if search not in ("bm25", "hybrid", "reranked"):
            raise ConfigError(f"NIGHTSHIFT_RUNBOOK_SEARCH must be bm25, hybrid or reranked, not {search!r}")
        agent = os.environ.get("NIGHTSHIFT_AGENT", d.agent)
        if agent not in ("loop", "graph"):
            raise ConfigError(f"NIGHTSHIFT_AGENT must be loop or graph, not {agent!r}")
        cors_raw = os.environ.get("NIGHTSHIFT_CORS_ORIGINS", "")
        hosts_raw = os.environ.get("NIGHTSHIFT_ALLOWED_HOSTS", "")
        level = os.environ.get("NIGHTSHIFT_LOG_LEVEL", d.log_level).strip().upper()
        if level not in ("DEBUG", "INFO", "WARNING", "ERROR"):
            raise ConfigError(f"NIGHTSHIFT_LOG_LEVEL must be DEBUG, INFO, WARNING or ERROR, not {level!r}")
        settings = cls(
            env=env,
            debug=_bool("NIGHTSHIFT_DEBUG", False),
            log_level=cast(Literal["DEBUG", "INFO", "WARNING", "ERROR"], level),
            model=os.environ.get("NIGHTSHIFT_MODEL", d.model),
            ollama_url=os.environ.get("OLLAMA_URL", d.ollama_url).rstrip("/"),
            think=_bool("NIGHTSHIFT_THINK", d.think),
            step_mode="native" if step_mode == "native" else "schema",
            num_ctx=_int("NIGHTSHIFT_NUM_CTX", d.num_ctx, 2048, 32_768),
            num_gpu=_int("NIGHTSHIFT_NUM_GPU", d.num_gpu, -1, 999),
            request_timeout_s=_int("NIGHTSHIFT_REQUEST_TIMEOUT_S", int(d.request_timeout_s), 5, 1_800),
            seed=_int("NIGHTSHIFT_SEED", d.seed, 0, 2**31 - 1),
            max_tool_calls=_int("NIGHTSHIFT_MAX_TOOL_CALLS", d.max_tool_calls, 1, 30),
            first_look=_bool("NIGHTSHIFT_FIRST_LOOK", d.first_look),
            agent="graph" if agent == "graph" else "loop",
            second_look=_bool("NIGHTSHIFT_SECOND_LOOK", d.second_look),
            max_steps=_int("NIGHTSHIFT_MAX_STEPS", d.max_steps, 1, 40),
            max_total_tokens=_int("NIGHTSHIFT_MAX_TOTAL_TOKENS", d.max_total_tokens, 1_000, 500_000),
            max_wall_s=_int("NIGHTSHIFT_MAX_WALL_S", d.max_wall_s, 10, 3_600),
            runbook_search=cast(Literal["bm25", "hybrid", "reranked"], search),
            verify_ticks=_int("NIGHTSHIFT_VERIFY_TICKS", d.verify_ticks, 3, 60),
            api_host=os.environ.get("NIGHTSHIFT_HOST", d.api_host),
            api_port=_int("NIGHTSHIFT_PORT", d.api_port, 1, 65_535),
            cors_origins=tuple(o.strip() for o in cors_raw.split(",") if o.strip()),
            allowed_hosts=tuple(h.strip().lower() for h in hosts_raw.split(",") if h.strip()) or d.allowed_hosts,
            max_body_bytes=_int("NIGHTSHIFT_MAX_BODY_BYTES", d.max_body_bytes, 1_024, 1_048_576),
            serve_web=_bool("NIGHTSHIFT_SERVE_WEB", d.serve_web),
            web_dist_dir=_path("NIGHTSHIFT_WEB_DIST", d.web_dist_dir) or d.web_dist_dir,
            expose_openapi=_bool("NIGHTSHIFT_OPENAPI", dev),
            hsts=_bool("NIGHTSHIFT_HSTS", d.hsts),
            trust_proxy=_bool("NIGHTSHIFT_TRUST_PROXY", d.trust_proxy),
            users_file=_path("NIGHTSHIFT_USERS_FILE", None),
            mcp_keys_file=_path("NIGHTSHIFT_MCP_KEYS_FILE", None),
            dev_users=_bool("NIGHTSHIFT_DEV_USERS", False),
            cookie_secure=_bool("NIGHTSHIFT_COOKIE_SECURE", d.cookie_secure),
            session_idle_s=_int("NIGHTSHIFT_SESSION_IDLE_S", d.session_idle_s, 60, 86_400),
            session_absolute_s=_int("NIGHTSHIFT_SESSION_ABSOLUTE_S", d.session_absolute_s, 300, 604_800),
            audit_log=_path("NIGHTSHIFT_AUDIT_LOG", d.audit_log) or d.audit_log,
        )
        settings.validate()
        return settings

    def validate(self) -> None:
        """Refuse unsafe combinations. Production must be safe by construction."""
        if "*" in self.cors_origins:
            raise ConfigError("NIGHTSHIFT_CORS_ORIGINS must list exact origins; '*' is not allowed")
        for origin in self.cors_origins:
            if not origin.startswith(("http://", "https://")) or origin.count("/") != 2:
                raise ConfigError(f"CORS origin {origin!r} must look like https://host[:port] with no path")
        for host in self.allowed_hosts:
            if host == "*" or "/" in host or not host:
                raise ConfigError(f"NIGHTSHIFT_ALLOWED_HOSTS must list exact host names, not {host!r}")
        if not self.ollama_url.startswith(("http://", "https://")) or "@" in self.ollama_url:
            raise ConfigError("OLLAMA_URL must be an http(s) URL without credentials")
        if self.env == "production":
            if self.debug:
                raise ConfigError("NIGHTSHIFT_DEBUG is for development only")
            if self.dev_users:
                raise ConfigError("NIGHTSHIFT_DEV_USERS is for development only")
            if not self.cookie_secure:
                raise ConfigError("NIGHTSHIFT_COOKIE_SECURE=false is for development only")
            if any(o.startswith("http://") for o in self.cors_origins):
                raise ConfigError("production CORS origins must use https")
        if self.dev_users and self.api_host not in ("127.0.0.1", "localhost", "::1"):
            raise ConfigError("development users are only allowed when the server listens on localhost")
