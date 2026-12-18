"""MCP keys (C-09)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from nightshift.security.keys import KEY_RE, KeysFileError, KeyStore, KeyStoreError


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "keys.json"


def test_c09_add_returns_key_once_and_stores_only_sha256(path: Path) -> None:
    store = KeyStore(path)
    key = store.add("ops-bot")
    assert KEY_RE.match(key)
    raw = path.read_text(encoding="utf-8")
    assert key not in raw
    assert hashlib.sha256(key.encode()).hexdigest() in raw
    assert [k.name for k in store.list()] == ["ops-bot"]
    assert "sha256" not in store.list()[0].model_dump()
    assert len(store) == 1


def test_c09_verify(path: Path) -> None:
    store = KeyStore(path)
    a = store.add("a-bot")
    b = store.add("b-bot")
    assert store.verify(a) == "a-bot"
    assert store.verify(b) == "b-bot"
    assert KeyStore(path).verify(a) == "a-bot"
    for bad in (None, "", "nsk_short", a + "x", a[:-1] + ("A" if a[-1] != "A" else "B"), "Bearer " + a, 42):
        assert store.verify(bad) is None  # type: ignore[arg-type]


def test_c09_revoke(path: Path) -> None:
    store = KeyStore(path)
    key = store.add("ops-bot")
    store.revoke("ops-bot")
    assert store.verify(key) is None
    with pytest.raises(KeyStoreError, match="no key"):
        store.revoke("ops-bot")


def test_c09_revocation_by_cli_reaches_running_api(path: Path) -> None:
    api = KeyStore(path)
    key = KeyStore(path).add("ops-bot")
    assert api.verify(key) == "ops-bot"
    KeyStore(path).revoke("ops-bot")
    assert api.verify(key) is None


def test_c09_names_are_checked_and_unique(path: Path) -> None:
    store = KeyStore(path)
    store.add("ops-bot")
    with pytest.raises(KeyStoreError, match="already exists"):
        store.add("ops-bot")
    for bad in ("", "Ops", "a b", "x" * 65):
        with pytest.raises(KeyStoreError):
            store.add(bad)


@pytest.mark.parametrize(
    "content",
    [
        "nope",
        '{"version": 9, "keys": []}',
        '{"version": 1, "keys": [{"name": "a", "sha256": "xyz", "created_at": "t"}]}',
        '{"version": 1, "keys": [{"name": "a", "sha256": "' + "0" * 64 + '", "created_at": "t", "plain": "k"}]}',
    ],
)
def test_c09_malformed_file_is_a_startup_error(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    with pytest.raises(KeysFileError):
        KeyStore(path)


def test_c09_duplicate_names_in_file(path: Path) -> None:
    KeyStore(path).add("a")
    data = json.loads(path.read_text(encoding="utf-8"))
    data["keys"].append(data["keys"][0])
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(KeysFileError, match="twice"):
        KeyStore(path)


def test_c09_file_broken_while_running_fails_closed(path: Path, tmp_path: Path) -> None:
    api = KeyStore(path)
    key = api.add("a")
    path.write_text("{", encoding="utf-8")
    assert api.verify(key) is None
    assert len(api) == 0
    with pytest.raises(KeysFileError):
        api.add("b")
    with pytest.raises(KeysFileError, match="cannot read"):
        KeyStore(tmp_path)


def test_memory_only_store() -> None:
    store = KeyStore(None)
    key = store.add("a")
    assert store.verify(key) == "a"
    assert store.list()[0].name == "a"
