"""The administration CLI: python -m nightshift.security (C-01, C-03, C-09, C-10)."""

from __future__ import annotations

import io
import json
import re
from pathlib import Path

import pytest

from nightshift.security.__main__ import main
from nightshift.security.audit import AuditLog
from nightshift.security.keys import KeyStore
from nightshift.security.passwords import verify_password
from nightshift.security.users import UserStore


class Run:
    def __init__(self, tmp_path: Path) -> None:
        self.users = tmp_path / "users.json"
        self.keys = tmp_path / "keys.json"
        self.audit = tmp_path / "audit.jsonl"

    def __call__(self, *args: str, stdin: str = "") -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        code = main(
            ["--users-file", str(self.users), "--keys-file", str(self.keys), "--audit-log", str(self.audit), *args],
            stdin=io.StringIO(stdin),
            stdout=out,
            stderr=err,
        )
        return code, out.getvalue(), err.getvalue()

    def actions(self) -> list[str]:
        return [e.action for e in AuditLog(self.audit).tail(100)]


@pytest.fixture
def run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Run:
    for name in ("NIGHTSHIFT_ENV", "NIGHTSHIFT_USERS_FILE", "NIGHTSHIFT_MCP_KEYS_FILE", "NIGHTSHIFT_AUDIT_LOG"):
        monkeypatch.delenv(name, raising=False)
    return Run(tmp_path)


def test_c01_users_add_generates_and_prints_password_once(run: Run) -> None:
    code, out, _ = run("users", "add", "alma", "--role", "approver")
    assert code == 0
    password = re.search(r"Password \(shown once, store it now\): (\S+)", out)
    assert password is not None
    user = UserStore(run.users).get("alma")
    assert user is not None and user.role == "approver"
    assert verify_password(password.group(1), user.password_hash)
    assert user.password_hash not in out
    assert password.group(1) not in run.audit.read_text(encoding="utf-8")
    assert run.actions() == ["user.added"]


def test_c01_users_add_with_password_stdin(run: Run) -> None:
    code, out, _ = run("users", "add", "otto", "--role", "operator", "--password-stdin", stdin="chosen-password-1\n")
    assert code == 0
    assert "chosen-password-1" not in out
    assert "Password" not in out
    user = UserStore(run.users).get("otto")
    assert user is not None and verify_password("chosen-password-1", user.password_hash)


def test_c01_weak_stdin_password_refused(run: Run) -> None:
    code, _, err = run("users", "add", "otto", "--role", "operator", "--password-stdin", stdin="short\n")
    assert code == 1
    assert "12 to 128" in err
    assert not run.users.exists()


def test_c01_users_list_disable_set_password(run: Run) -> None:
    run("users", "add", "vera", "--role", "viewer")
    run("users", "add", "otto", "--role", "operator")
    code, out, _ = run("users", "list")
    assert code == 0
    assert out.splitlines() == ["otto\toperator\tactive", "vera\tviewer\tactive"]
    assert "scrypt" not in out
    assert run("users", "disable", "vera")[0] == 0
    assert "vera\tviewer\tdisabled" in run("users", "list")[1]
    code, out, _ = run("users", "set-password", "otto", "--password-stdin", stdin="new-window-ladder-123\r\n")
    assert code == 0
    user = UserStore(run.users).get("otto")
    assert user is not None and verify_password("new-window-ladder-123", user.password_hash)
    code, out, _ = run("users", "set-password", "otto")
    assert code == 0 and "shown once" in out
    assert run.actions() == [
        "user.added",
        "user.added",
        "user.disabled",
        "user.password_changed",
        "user.password_changed",
    ]


def test_enable_and_set_role(run: Run) -> None:
    run("users", "add", "vera", "--role", "viewer")
    run("users", "disable", "vera")
    assert run("users", "enable", "vera")[0] == 0
    assert run("users", "set-role", "vera", "--role", "approver")[0] == 0
    assert run("users", "list")[1].splitlines() == ["vera\tapprover\tactive"]
    assert run.actions()[-2:] == ["user.enabled", "user.role_changed"]
    assert run("users", "enable", "ghost")[0] == 1
    assert run("users", "set-role", "vera", "--role", "root")[0] == 2


def test_cli_errors_are_messages_not_tracebacks(run: Run) -> None:
    code, _, err = run("users", "disable", "ghost")
    assert code == 1
    assert err.startswith("error: ")
    assert "Traceback" not in err
    run("users", "add", "vera", "--role", "viewer")
    assert run("users", "add", "vera", "--role", "viewer")[0] == 1


def test_cli_usage_errors(run: Run) -> None:
    assert run("users", "add", "x", "--role", "root")[0] == 2
    assert run()[0] == 2
    assert run("audit", "tail", "-n", "0")[0] == 1


def test_cli_needs_configured_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NIGHTSHIFT_USERS_FILE", raising=False)
    monkeypatch.delenv("NIGHTSHIFT_MCP_KEYS_FILE", raising=False)
    monkeypatch.setenv("NIGHTSHIFT_AUDIT_LOG", str(tmp_path / "a.jsonl"))
    err = io.StringIO()
    assert main(["users", "list"], stdout=io.StringIO(), stderr=err) == 1
    assert "NIGHTSHIFT_USERS_FILE" in err.getvalue()
    assert main(["keys", "list"], stdout=io.StringIO(), stderr=err) == 1


def test_cli_bad_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NIGHTSHIFT_ENV", "staging")
    err = io.StringIO()
    assert main(["users", "list"], stdout=io.StringIO(), stderr=err) == 2
    assert "NIGHTSHIFT_ENV" in err.getvalue()


def test_c09_keys_add_list_revoke(run: Run) -> None:
    code, out, _ = run("keys", "add", "ops-bot")
    assert code == 0
    key = out.strip().split()[-1]
    assert KeyStore(run.keys).verify(key) == "ops-bot"
    assert key not in run.keys.read_text(encoding="utf-8")
    code, out, _ = run("keys", "list")
    assert out.startswith("ops-bot\t")
    assert key not in out
    assert run("keys", "revoke", "ops-bot")[0] == 0
    assert KeyStore(run.keys).verify(key) is None
    assert run("keys", "revoke", "ops-bot")[0] == 1
    assert run.actions() == ["key.added", "key.revoked"]


def test_c10_audit_verify_and_tail(run: Run) -> None:
    run("keys", "add", "a")
    run("keys", "add", "b")
    code, out, _ = run("audit", "verify")
    assert code == 0 and "intact: 2 entries" in out
    code, out, _ = run("audit", "tail", "-n", "1")
    assert code == 0
    assert json.loads(out)["target"] == "b"


def _break(path: Path) -> None:
    lines = path.read_text(encoding="utf-8").splitlines()
    data = json.loads(lines[0])
    data["actor"] = "mallory"
    lines[0] = json.dumps(data)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_c10_audit_verify_reports_broken_chain(run: Run) -> None:
    run("keys", "add", "a")
    _break(run.audit)
    code, out, _ = run("audit", "verify")
    assert code == 1
    assert "BROKEN at entry 0" in out


def test_c10_new_chain_keeps_the_broken_log(run: Run, tmp_path: Path) -> None:
    run("keys", "add", "a")
    code, _, err = run("audit", "new-chain", "--keep-broken")
    assert code == 1 and "intact" in err  # nothing to replace
    _break(run.audit)
    code, _, err = run("audit", "new-chain")
    assert code == 1 and "--keep-broken" in err
    code, out, _ = run("audit", "new-chain", "--keep-broken")
    assert code == 0
    kept = [p for p in tmp_path.iterdir() if p.name.startswith("audit.jsonl.broken-")]
    assert len(kept) == 1
    assert "mallory" in kept[0].read_text(encoding="utf-8")
    log = AuditLog(run.audit)
    assert log.verify() == (True, None)
    entry = log.tail(1)[0]
    assert entry.action == "audit.chain_restarted"
    assert entry.details == {"previous_file": kept[0].name, "first_bad_seq": "0"}


def test_cli_reports_unauditable_change(run: Run, tmp_path: Path) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    out, err = io.StringIO(), io.StringIO()
    code = main(
        ["--keys-file", str(run.keys), "--audit-log", str(blocker / "audit.jsonl"), "keys", "add", "a"],
        stdout=out,
        stderr=err,
    )
    assert code == 1
    assert "could not be audited" in err.getvalue()
    assert "shown once" in out.getvalue()  # the key was created, so it is shown
