"""`python -m nightshift.api`: safe startup refusals, the server configuration and the signal handler.
No socket is opened: `NightshiftServer.run` is replaced."""

from __future__ import annotations

import signal
from pathlib import Path
from typing import Any

import pytest
import uvicorn

from nightshift.api import __main__ as main_module
from nightshift.api.incidents import IncidentManager


@pytest.fixture(autouse=True)
def environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NIGHTSHIFT_ENV", "production")
    monkeypatch.setenv("NIGHTSHIFT_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("NIGHTSHIFT_SERVE_WEB", "false")
    monkeypatch.setattr(main_module, "configure_logging", lambda settings: None)


@pytest.fixture
def servers(monkeypatch: pytest.MonkeyPatch) -> list[main_module.NightshiftServer]:
    seen: list[main_module.NightshiftServer] = []

    def run(self: main_module.NightshiftServer, sockets: Any = None) -> None:
        self.started = True
        seen.append(self)

    monkeypatch.setattr(main_module.NightshiftServer, "run", run)
    return seen


def test_serves_with_hardened_config(servers: list[main_module.NightshiftServer]) -> None:
    assert main_module.main([]) == 0
    config = servers[0].config
    assert (config.host, config.port) == ("127.0.0.1", 8000)
    assert config.server_header is False and config.proxy_headers is False
    assert config.timeout_graceful_shutdown == 10 and config.log_config is None
    assert isinstance(servers[0].manager, IncidentManager)


def test_signal_tells_the_manager_first(
    servers: list[main_module.NightshiftServer], monkeypatch: pytest.MonkeyPatch
) -> None:
    main_module.main([])
    server = servers[0]
    order: list[str] = []
    monkeypatch.setattr(server.manager, "request_shutdown_threadsafe", lambda: order.append("manager"))
    monkeypatch.setattr(uvicorn.Server, "handle_exit", lambda self, sig, frame: order.append("uvicorn"))
    server.handle_exit(signal.SIGINT, None)
    assert order == ["manager", "uvicorn"]


def test_ctrl_c_and_failed_start(monkeypatch: pytest.MonkeyPatch) -> None:
    def interrupted(self: main_module.NightshiftServer, sockets: Any = None) -> None:
        self.started = True
        raise KeyboardInterrupt

    monkeypatch.setattr(main_module.NightshiftServer, "run", interrupted)
    assert main_module.main([]) == 0
    monkeypatch.setattr(main_module.NightshiftServer, "run", lambda self, sockets=None: None)
    assert main_module.main([]) == 1


def test_unsafe_configuration_is_refused(
    servers: list[main_module.NightshiftServer], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("NIGHTSHIFT_DEBUG", "1")
    assert main_module.main([]) == 2
    assert "NIGHTSHIFT_DEBUG" in capsys.readouterr().err and servers == []


def test_broken_audit_chain_refuses_to_start(servers: list[main_module.NightshiftServer], tmp_path: Path) -> None:
    (tmp_path / "audit.jsonl").write_text("tampered\n", encoding="utf-8")
    assert main_module.main([]) == 1 and servers == []
