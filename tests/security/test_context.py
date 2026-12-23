"""build_security and SecurityContext (C-03, C-10)."""

from __future__ import annotations

import io
import json
import logging
from pathlib import Path

import pytest

from nightshift.config import ConfigError
from nightshift.security import SecurityContext, SecurityStartupError, build_security
from nightshift.security.audit import AuditError, AuditLog
from nightshift.security.passwords import verify_password
from tests.security.conftest import FakeClock, make_settings


def test_c03_no_users_by_default(tmp_path: Path) -> None:
    ctx = build_security(make_settings(tmp_path))
    assert ctx.users.list() == []
    assert len(ctx.keys) == 0
    assert ctx.audit.count() == 0


def test_c03_dev_users_with_random_passwords_printed_once(tmp_path: Path) -> None:
    err = io.StringIO()
    settings = make_settings(tmp_path, env="development", dev_users=True)
    ctx = build_security(settings, stderr=err)
    text = err.getvalue()
    for role in ("viewer", "operator", "approver"):
        user = ctx.users.get(role)
        assert user is not None and user.role == role
        line = next(line for line in text.splitlines() if line.strip().startswith(role))
        password = line.split()[-1]
        assert len(password) == 24
        assert verify_password(password, user.password_hash)
    assert settings.users_file is not None and not settings.users_file.exists()  # never written
    entry = ctx.audit.tail(1)[0]
    assert entry.action == "config.dev_users_enabled"
    assert entry.details == {"users": ["viewer", "operator", "approver"]}
    assert password not in settings.audit_log.read_text(encoding="utf-8")


def test_c03_dev_users_differ_at_every_start(tmp_path: Path) -> None:
    first, second = io.StringIO(), io.StringIO()
    build_security(make_settings(tmp_path / "a", env="development", dev_users=True), stderr=first)
    build_security(make_settings(tmp_path / "b", env="development", dev_users=True), stderr=second)
    assert first.getvalue() != second.getvalue()


def test_c03_dev_users_do_not_replace_file_users(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    settings = make_settings(tmp_path, env="development", dev_users=True)
    build_security(make_settings(tmp_path)).users.add("viewer", "viewer", "file-user-password")
    err = io.StringIO()
    with caplog.at_level(logging.WARNING):
        ctx = build_security(settings, stderr=err)
    user = ctx.users.get("viewer")
    assert user is not None and verify_password("file-user-password", user.password_hash)
    assert "viewer" not in err.getvalue().replace("Development users", "")
    assert ctx.audit.tail(1)[0].details == {"users": ["operator", "approver"]}


def test_c03_all_dev_names_taken_prints_nothing(tmp_path: Path) -> None:
    base = build_security(make_settings(tmp_path))
    for role in ("viewer", "operator", "approver"):
        base.users.add(role, role, "file-user-password")
    err = io.StringIO()
    build_security(make_settings(tmp_path, env="development", dev_users=True), stderr=err)
    assert err.getvalue() == ""


def test_c03_dev_users_refused_in_production(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        build_security(make_settings(tmp_path, dev_users=True))


def test_c03_dev_users_refused_off_localhost(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        build_security(make_settings(tmp_path, env="development", dev_users=True, api_host="0.0.0.0"))  # noqa: S104


def test_c10_broken_chain_stops_startup(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    log = AuditLog(settings.audit_log)
    for i in range(3):
        log.append("t.e", actor="a", role="r", outcome="success", target=str(i))
    lines = settings.audit_log.read_text(encoding="utf-8").splitlines()
    data = json.loads(lines[1])
    data["actor"] = "mallory"
    lines[1] = json.dumps(data)
    settings.audit_log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(SecurityStartupError, match="broken at entry 1"):
        build_security(settings)


def test_c10_unreadable_audit_log_stops_startup(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, audit_log=tmp_path)  # a directory
    with pytest.raises(SecurityStartupError, match="cannot be read"):
        build_security(settings)


def test_c10_unwritable_audit_log_stops_dev_startup(tmp_path: Path) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    settings = make_settings(tmp_path, env="development", dev_users=True, audit_log=blocker / "audit.jsonl")
    # Linux already refuses to read a path below a file; Windows calls it missing and refuses the write.
    with pytest.raises(SecurityStartupError, match="the audit log cannot be (read|written)"):
        build_security(settings, stderr=io.StringIO())


def test_c10_failed_first_audit_entry_stops_dev_startup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*args: object, **kwargs: object) -> None:
        raise AuditError("x")

    monkeypatch.setattr(AuditLog, "append", broken)
    settings = make_settings(tmp_path, env="development", dev_users=True)
    with pytest.raises(SecurityStartupError, match="cannot be written"):
        build_security(settings, stderr=io.StringIO())


@pytest.mark.parametrize("which", ["users_file", "mcp_keys_file"])
def test_c01_malformed_credentials_file_stops_startup(tmp_path: Path, which: str) -> None:
    settings = make_settings(tmp_path)
    path = getattr(settings, which)
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(SecurityStartupError, match="cannot load credentials"):
        build_security(settings)


def test_record_never_raises(security: SecurityContext, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*args: object, **kwargs: object) -> None:
        raise AuditError("x")

    monkeypatch.setattr(security.audit, "append", broken)
    assert security.record("a.b", actor="a", role="r", outcome="denied") is None


def test_note_rate_limited_once_per_window(security: SecurityContext, clock: FakeClock) -> None:
    for _ in range(5):
        security.note_rate_limited("b", "k", actor="a", role="r", client_ip=None, window_s=60)
    assert [e.action for e in security.audit.tail(10)].count("rate_limited") == 1
    clock.advance(61)
    security.note_rate_limited("b", "k", actor="a", role="r", client_ip=None, window_s=60)
    assert [e.action for e in security.audit.tail(10)].count("rate_limited") == 2
