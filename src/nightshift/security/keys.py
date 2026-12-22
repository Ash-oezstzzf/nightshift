"""MCP bearer keys (C-09).

A key is "nsk_" plus 43 URL-safe characters (256 bits), shown once when created. Only its SHA-256
is stored: keys are high-entropy, so a fast hash is enough and lets every request be checked cheaply.
`verify` compares against every stored hash with `hmac.compare_digest` and never stops early, so the
time taken does not say which key, if any, nearly matched. Revocation through the CLI is picked up by
a running API on the next request (the file is reloaded when it changes).
"""

from __future__ import annotations

import builtins
import hashlib
import hmac
import logging
import re
import secrets
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from nightshift.security._fileio import StoreFileError, atomic_write_json, file_stamp, read_json_file
from nightshift.security.users import USERNAME_PATTERN

log = logging.getLogger(__name__)

KEY_PREFIX = "nsk_"
KEY_RE = re.compile(r"^nsk_[A-Za-z0-9_-]{43}\Z")
NAME_RE = re.compile(USERNAME_PATTERN)
FILE_VERSION = 1


class KeyStoreError(ValueError):
    """A key operation is not possible (duplicate name, unknown key, bad name)."""


class KeysFileError(KeyStoreError, StoreFileError):
    """The keys file exists but is malformed. At startup this stops the service."""


class KeyInfo(BaseModel):
    """What may be shown about a key: never the key or its hash."""

    model_config = ConfigDict(frozen=True)

    name: str
    created_at: str


class _KeyRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    name: str = Field(pattern=USERNAME_PATTERN)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    created_at: str = Field(max_length=40)


class _KeysFile(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    version: int
    keys: list[_KeyRecord]


def _digest(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _parse(data: Any) -> dict[str, _KeyRecord]:
    try:
        parsed = _KeysFile.model_validate(data)
    except ValidationError as exc:
        raise KeysFileError("the keys file does not have the expected shape") from exc
    if parsed.version != FILE_VERSION:
        raise KeysFileError(f"unsupported keys file version {parsed.version}")
    records: dict[str, _KeyRecord] = {}
    for record in parsed.keys:
        if record.name in records:
            raise KeysFileError("the keys file lists a key name twice")
        records[record.name] = record
    return records


class KeyStore:
    """MCP keys from a JSON file (or memory only when `path` is None)."""

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self._lock = threading.RLock()
        self._keys: dict[str, _KeyRecord] = {}
        self._stamp: tuple[int, int] | None = None
        self._broken = False
        if path is not None:
            self._load()

    def _load(self) -> None:
        if self.path is None:
            return
        try:
            data = read_json_file(self.path)
        except StoreFileError as exc:
            raise KeysFileError(str(exc)) from exc
        stamp = file_stamp(self.path)
        self._keys = {} if data is None else _parse(data)
        self._stamp = stamp
        self._broken = False

    def _maybe_reload(self) -> None:
        if self.path is None or file_stamp(self.path) == self._stamp:
            return
        try:
            self._load()
        except KeysFileError:
            log.error("keys file changed and is now unreadable; refusing all MCP keys", extra={"file": self.path.name})
            self._keys = {}
            self._broken = True
            self._stamp = file_stamp(self.path)

    def _save(self) -> None:
        if self.path is None:
            return
        records = [r.model_dump(mode="json") for r in sorted(self._keys.values(), key=lambda r: r.name)]
        atomic_write_json(self.path, {"version": FILE_VERSION, "keys": records})
        self._stamp = file_stamp(self.path)

    def _require_writable(self) -> None:
        self._maybe_reload()
        if self._broken:
            raise KeysFileError("the keys file is malformed; fix or restore it first")

    def add(self, name: str) -> str:
        """Create a key and return it in plain text. This is the only time it is available."""
        if not isinstance(name, str) or not NAME_RE.fullmatch(name):
            raise KeyStoreError("key names are 1 to 64 characters: a-z, 0-9, '.', '_' or '-'")
        key = KEY_PREFIX + secrets.token_urlsafe(32)
        record = _KeyRecord(name=name, sha256=_digest(key), created_at=datetime.now(UTC).isoformat(timespec="seconds"))
        with self._lock:
            self._require_writable()
            if name in self._keys:
                raise KeyStoreError(f"a key named {name!r} already exists; revoke it first")
            self._keys[name] = record
            self._save()
        return key

    def verify(self, key: str | None) -> str | None:
        """The key's name if `key` is a current key, else None. Constant time over all stored keys."""
        if not isinstance(key, str) or not KEY_RE.match(key):
            return None
        digest = _digest(key)
        with self._lock:
            self._maybe_reload()
            records = list(self._keys.values())
        found: str | None = None
        for record in records:
            if hmac.compare_digest(digest, record.sha256):
                found = record.name
        return found

    def revoke(self, name: str) -> None:
        with self._lock:
            self._require_writable()
            if name not in self._keys:
                raise KeyStoreError(f"no key named {name!r}")
            del self._keys[name]
            self._save()

    def list(self) -> builtins.list[KeyInfo]:
        with self._lock:
            self._maybe_reload()
            return [
                KeyInfo(name=r.name, created_at=r.created_at) for r in sorted(self._keys.values(), key=lambda r: r.name)
            ]

    def __len__(self) -> int:
        with self._lock:
            self._maybe_reload()
            return len(self._keys)
