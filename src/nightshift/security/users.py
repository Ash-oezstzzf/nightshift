"""The users file: usernames, roles and scrypt hashes (C-01, C-03).

The file is JSON written only by this module (through the CLI), atomically, with owner-only
permissions. The running API notices when the CLI changes the file (by its size and modification
time) and reloads it, so disabling a user or changing a password takes effect without a restart; the
session check then ends that user's sessions. A malformed file at startup is an error; a file that
becomes malformed while running makes every lookup fail closed (nobody is authenticated) until fixed.

Development users (`persist=False`) live only in memory and are never written to the file.
"""

from __future__ import annotations

import builtins
import contextlib
import hashlib
import logging
import re
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from nightshift.contracts import ROLES, Role
from nightshift.security._fileio import StoreFileError, atomic_write_json, file_lock, file_stamp, read_json_file
from nightshift.security.passwords import hash_password, is_valid_hash

log = logging.getLogger(__name__)

USERNAME_PATTERN = r"^[a-z0-9._-]{1,64}$"
USERNAME_RE = re.compile(USERNAME_PATTERN)
FILE_VERSION = 1
LOCK_TIMEOUT_S = 10.0


class UserStoreError(ValueError):
    """A users-file operation the caller asked for is not possible (unknown user, duplicate, ...)."""


class UsersFileError(UserStoreError, StoreFileError):
    """The users file exists but is malformed. At startup this stops the service."""


class User(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    username: str = Field(pattern=USERNAME_PATTERN)
    role: Role
    password_hash: str = Field(min_length=1, max_length=512)
    disabled: bool = False
    temporary: bool = False  # set by an administrator: the person must replace the password when they sign in

    @property
    def credential_tag(self) -> str:
        """Fingerprint of the current password hash. Sessions remember it, so a password change ends them."""
        return hashlib.sha256(self.password_hash.encode("ascii", "replace")).hexdigest()[:32]


class _UsersFile(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    version: int
    users: list[User]


def check_username(username: str) -> str:
    if not isinstance(username, str) or not USERNAME_RE.fullmatch(username):
        raise UserStoreError("usernames are 1 to 64 characters: a-z, 0-9, '.', '_' or '-'")
    return username


def _check_role(role: str) -> Role:
    if role not in ROLES:
        raise UserStoreError(f"role must be one of {', '.join(ROLES)}")
    return role  # type: ignore[return-value]


def _parse(data: Any) -> dict[str, User]:
    try:
        parsed = _UsersFile.model_validate(data)
    except ValidationError as exc:
        raise UsersFileError("the users file does not have the expected shape") from exc
    if parsed.version != FILE_VERSION:
        raise UsersFileError(f"unsupported users file version {parsed.version}")
    users: dict[str, User] = {}
    for user in parsed.users:
        if user.username in users:
            raise UsersFileError("the users file lists a username twice")
        if not is_valid_hash(user.password_hash):
            raise UsersFileError("the users file holds a password hash in an unknown format")
        users[user.username] = user
    return users


class UserStore:
    """Users from a JSON file (or memory only when `path` is None)."""

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self._lock = threading.RLock()
        self._users: dict[str, User] = {}
        self._ephemeral: dict[str, User] = {}
        self._stamp: tuple[int, int] | None = None
        self._broken = False
        if path is not None:
            self._load()  # raises UsersFileError at startup

    def _load(self) -> None:
        if self.path is None:
            return
        try:
            data = read_json_file(self.path)
        except StoreFileError as exc:
            raise UsersFileError(str(exc)) from exc
        stamp = file_stamp(self.path)
        self._users = {} if data is None else _parse(data)
        self._stamp = stamp
        self._broken = False

    def _maybe_reload(self) -> None:
        if self.path is None or file_stamp(self.path) == self._stamp:
            return
        try:
            self._load()
        except UsersFileError:
            # Fail closed: nobody authenticates until the file is fixed.
            log.error("users file changed and is now unreadable; refusing all logins", extra={"file": self.path.name})
            self._users = {}
            self._broken = True
            self._stamp = file_stamp(self.path)

    def _save(self) -> None:
        if self.path is None:
            return
        data = {
            "version": FILE_VERSION,
            "users": [u.model_dump(mode="json") for u in sorted(self._users.values(), key=lambda u: u.username)],
        }
        atomic_write_json(self.path, data)
        self._stamp = file_stamp(self.path)

    @contextlib.contextmanager
    def _writing(self) -> Iterator[None]:
        """Hold the store for one change. The lock file keeps the command line tool and the API from
        overwriting each other's change to the users file."""
        with self._lock, contextlib.ExitStack() as held:
            if self.path is not None:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                held.enter_context(file_lock(self.path.with_name(self.path.name + ".lock"), LOCK_TIMEOUT_S))
            self._maybe_reload()
            if self._broken:
                raise UsersFileError("the users file is malformed; fix or restore it first")
            yield

    def get(self, username: str) -> User | None:
        """The user, or None if unknown (or the file is broken). Disabled users are returned as such."""
        with self._lock:
            self._maybe_reload()
            if self._broken:
                return None
            return self._users.get(username) or self._ephemeral.get(username)

    def list(self) -> builtins.list[User]:
        with self._lock:
            self._maybe_reload()
            merged = {**self._ephemeral, **self._users}
            return [merged[name] for name in sorted(merged)]

    def add(self, username: str, role: str, password: str, *, persist: bool = True, temporary: bool = False) -> User:
        """Add a user. The password must meet the policy; only its scrypt hash is kept."""
        check_username(username)
        checked_role = _check_role(role)
        password_hash = hash_password(password, username=username)
        with self._writing():
            if username in self._users or username in self._ephemeral:
                raise UserStoreError(f"user {username!r} already exists")
            user = User(username=username, role=checked_role, password_hash=password_hash, temporary=temporary)
            if persist:
                self._users[username] = user
                self._save()
            else:
                self._ephemeral[username] = user
            return user

    def _replace(self, user: User) -> None:
        if user.username in self._users:
            self._users[user.username] = user
            self._save()
        else:
            self._ephemeral[user.username] = user

    def _existing(self, username: str) -> User:
        user = self._users.get(username) or self._ephemeral.get(username)
        if user is None:
            raise UserStoreError(f"no user named {username!r}")
        return user

    def set_password(self, username: str, password: str, *, temporary: bool = False) -> User:
        """Set a new password (and re-enable nothing: a disabled user stays disabled)."""
        password_hash = hash_password(password, username=username)
        with self._writing():
            user = self._existing(username).model_copy(update={"password_hash": password_hash, "temporary": temporary})
            self._replace(user)
            return user

    def set_disabled(self, username: str, disabled: bool) -> User:
        with self._writing():
            user = self._existing(username).model_copy(update={"disabled": disabled})
            self._replace(user)
            return user

    def disable(self, username: str) -> User:
        return self.set_disabled(username, True)

    def set_role(self, username: str, role: str) -> User:
        """Change the role. Running sessions end at their next request, so nobody keeps an old role."""
        checked_role = _check_role(role)
        with self._writing():
            user = self._existing(username).model_copy(update={"role": checked_role})
            self._replace(user)
            return user
