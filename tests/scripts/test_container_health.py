"""The container's health check: right port, right Host header, and 1 for anything but a healthy answer."""

from __future__ import annotations

import socket
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from scripts import container_health


class _Server(HTTPServer):
    status = 200
    body = b'{"status": "ok"}'
    hosts: list[str]


class _Handler(BaseHTTPRequestHandler):
    server: _Server

    def do_GET(self) -> None:
        self.server.hosts.append(self.headers["Host"])
        self.send_response(self.server.status if self.path == container_health.PATH else 404)
        self.end_headers()
        self.wfile.write(self.server.body)

    def log_message(self, format: str, *args: object) -> None:
        """Keep the test output quiet."""


@pytest.fixture
def server() -> Iterator[_Server]:
    with _Server(("127.0.0.1", 0), _Handler) as running:
        running.hosts = []
        thread = threading.Thread(target=running.serve_forever, daemon=True)
        thread.start()
        yield running
        running.shutdown()
        thread.join()


def test_target_uses_the_first_allowed_host_and_the_defaults() -> None:
    assert container_health.target({}) == (8000, "127.0.0.1")
    env = {"NIGHTSHIFT_PORT": " 9000 ", "NIGHTSHIFT_ALLOWED_HOSTS": " , oncall.example.test,localhost"}
    assert container_health.target(env) == (9000, "oncall.example.test")


def test_healthy_server_passes_and_sees_the_allowed_host(server: _Server, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NIGHTSHIFT_PORT", str(server.server_port))
    monkeypatch.setenv("NIGHTSHIFT_ALLOWED_HOSTS", "oncall.example.test")
    assert container_health.main() == 0
    assert server.hosts == ["oncall.example.test"]


@pytest.mark.parametrize(
    ("status", "body"), [(503, b'{"status": "ok"}'), (200, b'{"status": "bad"}'), (200, b"<html>"), (200, b"[]")]
)
def test_any_other_answer_fails(server: _Server, status: int, body: bytes) -> None:
    server.status, server.body = status, body
    assert not container_health.healthy(server.server_port, "127.0.0.1")


def test_no_server_or_a_bad_port_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        port = unused.getsockname()[1]
    assert not container_health.healthy(port, "127.0.0.1", timeout=1)
    monkeypatch.setenv("NIGHTSHIFT_PORT", "http")
    assert container_health.main() == 1
