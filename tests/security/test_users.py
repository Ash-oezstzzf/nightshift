"""The users file (C-01, C-03)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from nightshift.security.passwords import PasswordPolicyError, verify_password
from nightshift.security.users import UsersFileError, UserStore, UserStoreError

PW = "a-good-long-password"


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "state" / "users.json"


def test_c01_missing_file_means_no_users(path: Path) -> None:
    store = UserStore(path)
    assert store.list() == []
    assert store.get("vera") is None
    assert not path.exists()


def test_c01_add_persists_only_the_hash(path: Path) -> None:
    store = UserStore(path)
    user = store.add("vera", "viewer", PW)
    assert user.role == "viewer"
    raw = path.read_text(encoding="utf-8")
    assert PW not in raw
    data = json.loads(raw)
    assert data["version"] == 1
    assert data["users"][0]["password_hash"].startswith("scrypt$")
    reloaded = UserStore(path).get("vera")
    assert reloaded is not None
    assert verify_password(PW, reloaded.password_hash)
    if os.name != "nt":  # pragma: no cover - POSIX only
        assert path.stat().st_mode & 0o777 == 0o600
    assert not [p for p in path.parent.iterdir() if p.name.endswith(".tmp")]


@pytest.mark.parametrize("name", ["", "Vera", "a" * 65, "../x", "a b", "a/b"])
def test_c01_usernames_are_checked(path: Path, name: str) -> None:
    with pytest.raises(UserStoreError):
        UserStore(path).add(name, "viewer", PW)


def test_c01_roles_are_checked(path: Path) -> None:
    with pytest.raises(UserStoreError, match="role"):
        UserStore(path).add("vera", "admin", PW)


def test_c01_weak_password_refused(path: Path) -> None:
    with pytest.raises(PasswordPolicyError):
        UserStore(path).add("vera", "viewer", "short")


def test_c01_duplicates_refused(path: Path) -> None:
    store = UserStore(path)
    store.add("vera", "viewer", PW)
    with pytest.raises(UserStoreError, match="exists"):
        store.add("vera", "operator", PW)


def test_c01_set_password_and_disable(path: Path) -> None:
    store = UserStore(path)
    before = store.add("otto", "operator", PW)
    after = store.set_password("otto", "another-long-password")
    assert after.credential_tag != before.credential_tag
    disabled = store.disable("otto")
    assert disabled.disabled
    other = UserStore(path).get("otto")
    assert other is not None and other.disabled
    with pytest.raises(UserStoreError, match="no user"):
        store.disable("ghost")
    with pytest.raises(UserStoreError, match="no user"):
        store.set_password("ghost", PW)


def test_c03_ephemeral_users_are_never_written(path: Path) -> None:
    store = UserStore(path)
    store.add("viewer", "viewer", PW, persist=False)
    store.add("alma", "approver", PW)
    assert [u.username for u in store.list()] == ["alma", "viewer"]
    assert "viewer" not in path.read_text(encoding="utf-8")
    store.set_password("viewer", "another-long-password")
    store.disable("viewer")
    user = store.get("viewer")
    assert user is not None and user.disabled
    assert "viewer" not in path.read_text(encoding="utf-8")


def test_memory_only_store() -> None:
    store = UserStore(None)
    store.add("vera", "viewer", PW)
    assert store.get("vera") is not None


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        "[]",
        '{"version": 2, "users": []}',
        '{"version": 1, "users": [], "extra": 1}',
        '{"version": 1, "users": [{"username": "a", "role": "root", "password_hash": "x"}]}',
        '{"version": 1, "users": [{"username": "a", "role": "viewer", "password_hash": "plain"}]}',
    ],
)
def test_c01_malformed_file_is_a_startup_error(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True)
    path.write_text(content, encoding="utf-8")
    with pytest.raises(UsersFileError):
        UserStore(path)


def test_c01_duplicate_names_in_file(path: Path) -> None:
    store = UserStore(path)
    store.add("vera", "viewer", PW)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["users"].append(data["users"][0])
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(UsersFileError, match="twice"):
        UserStore(path)


def test_c01_oversized_or_unreadable_file(path: Path, tmp_path: Path) -> None:
    path.parent.mkdir(parents=True)
    path.write_bytes(b" " * (5 * 1024 * 1024 + 10))
    with pytest.raises(UsersFileError, match="larger"):
        UserStore(path)
    with pytest.raises(UsersFileError, match="cannot read"):
        UserStore(tmp_path)  # a directory


def test_c01_changes_by_another_process_are_picked_up(path: Path) -> None:
    api = UserStore(path)
    UserStore(path).add("vera", "viewer", PW)
    assert api.get("vera") is not None
    UserStore(path).disable("vera")
    user = api.get("vera")
    assert user is not None and user.disabled


def test_c01_file_broken_while_running_fails_closed(path: Path) -> None:
    api = UserStore(path)
    api.add("vera", "viewer", PW)
    path.write_text("{broken", encoding="utf-8")
    assert api.get("vera") is None
    with pytest.raises(UsersFileError):
        api.add("otto", "operator", PW)
    UserStore(path.with_name("other.json")).add("vera", "viewer", PW)
    path.write_text(path.with_name("other.json").read_text(encoding="utf-8"), encoding="utf-8")
    assert api.get("vera") is not None  # recovers once the file is fixed
