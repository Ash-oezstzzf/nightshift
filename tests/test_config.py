"""Settings come from the environment and refuse unsafe combinations (threat model C-13, C-18, C-20)."""

from __future__ import annotations

import pytest

from nightshift.config import ConfigError, Settings

ENV_VARS = [
    "NIGHTSHIFT_ENV",
    "NIGHTSHIFT_DEBUG",
    "NIGHTSHIFT_LOG_LEVEL",
    "NIGHTSHIFT_DEV_USERS",
    "NIGHTSHIFT_COOKIE_SECURE",
    "NIGHTSHIFT_CORS_ORIGINS",
    "NIGHTSHIFT_ALLOWED_HOSTS",
    "NIGHTSHIFT_OPENAPI",
    "NIGHTSHIFT_HOST",
    "NIGHTSHIFT_PORT",
    "NIGHTSHIFT_STEP_MODE",
    "NIGHTSHIFT_RUNBOOK_SEARCH",
    "NIGHTSHIFT_MAX_TOOL_CALLS",
    "NIGHTSHIFT_THINK",
    "OLLAMA_URL",
]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ENV_VARS:
        monkeypatch.delenv(name, raising=False)


def test_defaults_are_production_and_safe() -> None:
    s = Settings.from_env()
    assert s.env == "production"
    assert s.debug is False
    assert s.dev_users is False
    assert s.cookie_secure is True
    assert s.cors_origins == ()
    assert s.expose_openapi is False
    assert s.api_host == "127.0.0.1"
    assert s.allowed_hosts == ("127.0.0.1", "localhost", "[::1]")
    assert s.max_tool_calls == 12


def test_development_turns_on_openapi_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NIGHTSHIFT_ENV", "development")
    s = Settings.from_env()
    assert s.env == "development"
    assert s.expose_openapi is True
    assert s.cookie_secure is True


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("NIGHTSHIFT_DEBUG", "1"),
        ("NIGHTSHIFT_DEV_USERS", "true"),
        ("NIGHTSHIFT_COOKIE_SECURE", "false"),
        ("NIGHTSHIFT_CORS_ORIGINS", "http://example.test"),
    ],
)
def test_production_refuses_unsafe_options(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(ConfigError):
        Settings.from_env()


def test_development_allows_dev_users_only_on_localhost(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NIGHTSHIFT_ENV", "development")
    monkeypatch.setenv("NIGHTSHIFT_DEV_USERS", "1")
    assert Settings.from_env().dev_users is True
    monkeypatch.setenv("NIGHTSHIFT_HOST", "0.0.0.0")  # noqa: S104 - the value under test
    with pytest.raises(ConfigError):
        Settings.from_env()


@pytest.mark.parametrize(
    "origins",
    ["*", "https://example.test/path", "example.test", "ftp://example.test"],
)
def test_cors_origins_must_be_exact(monkeypatch: pytest.MonkeyPatch, origins: str) -> None:
    monkeypatch.setenv("NIGHTSHIFT_ENV", "development")
    monkeypatch.setenv("NIGHTSHIFT_CORS_ORIGINS", origins)
    with pytest.raises(ConfigError):
        Settings.from_env()


def test_allowed_hosts_parsed_and_wildcards_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NIGHTSHIFT_ALLOWED_HOSTS", "Nightshift.Example.test, localhost")
    assert Settings.from_env().allowed_hosts == ("nightshift.example.test", "localhost")
    monkeypatch.setenv("NIGHTSHIFT_ALLOWED_HOSTS", "*")
    with pytest.raises(ConfigError):
        Settings.from_env()


@pytest.mark.parametrize("url", ["http://user:pw@localhost:11434", "file:///etc/passwd", "localhost:11434"])
def test_ollama_url_must_be_plain_http(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    monkeypatch.setenv("OLLAMA_URL", url)
    with pytest.raises(ConfigError):
        Settings.from_env()


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("NIGHTSHIFT_ENV", "staging"),
        ("NIGHTSHIFT_STEP_MODE", "fast"),
        ("NIGHTSHIFT_RUNBOOK_SEARCH", "vector"),
        ("NIGHTSHIFT_MAX_TOOL_CALLS", "0"),
        ("NIGHTSHIFT_MAX_TOOL_CALLS", "twelve"),
        ("NIGHTSHIFT_PORT", "70000"),
        ("NIGHTSHIFT_THINK", "maybe"),
        ("NIGHTSHIFT_LOG_LEVEL", "TRACE"),
        ("NIGHTSHIFT_NUM_GPU", "-2"),
        ("NIGHTSHIFT_REQUEST_TIMEOUT_S", "1"),
    ],
)
def test_invalid_values_are_refused(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(ConfigError):
        Settings.from_env()


def test_typed_values_are_parsed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NIGHTSHIFT_THINK", "on")
    monkeypatch.setenv("NIGHTSHIFT_STEP_MODE", "native")
    monkeypatch.setenv("NIGHTSHIFT_MAX_TOOL_CALLS", "8")
    monkeypatch.setenv("NIGHTSHIFT_LOG_LEVEL", "debug")
    monkeypatch.setenv("NIGHTSHIFT_NUM_GPU", "37")
    monkeypatch.setenv("NIGHTSHIFT_REQUEST_TIMEOUT_S", "600")
    monkeypatch.setenv("OLLAMA_URL", "http://127.0.0.1:11434/")
    s = Settings.from_env()
    assert (s.think, s.step_mode, s.max_tool_calls, s.log_level) == (True, "native", 8, "DEBUG")
    assert (s.num_gpu, s.request_timeout_s) == (37, 600)
    assert s.ollama_url == "http://127.0.0.1:11434"
