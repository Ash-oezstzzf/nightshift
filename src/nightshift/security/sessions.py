"""Server-side sessions (C-05).

The browser holds only the raw session ID (256 bits from `secrets.token_urlsafe(32)`); the store
keeps its SHA-256, so a memory dump or log line with a store key cannot be replayed as a cookie.
Sessions end after `idle_s` without use or `absolute_s` after login, whichever comes first. The store
is bounded: beyond `max_sessions` (or `max_per_user` for one user) the oldest sessions are dropped,
so a login flood cannot grow memory without limit (T-28).
"""

from __future__ import annotations

import hashlib
import re
import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass

from nightshift.contracts import Role, SessionInfo, UserInfo
from nightshift.security.users import User

Clock = Callable[[], float]
RAW_ID_RE = re.compile(r"^[A-Za-z0-9_-]{43}\Z")


def hash_session_id(raw_id: str) -> str:
    return hashlib.sha256(raw_id.encode("ascii")).hexdigest()


@dataclass(slots=True)
class Session:
    id_hash: str
    username: str
    role: Role
    csrf_token: str
    created_at: float
    last_seen: float
    must_change_password: bool = False
    credential_tag: str = ""  # User.credential_tag at login; a different tag later means the password changed

    def info(self) -> SessionInfo:
        return SessionInfo(
            user=UserInfo(username=self.username, role=self.role),
            csrf_token=self.csrf_token,
            must_change_password=self.must_change_password,
        )


class SessionStore:
    def __init__(
        self,
        idle_s: float,
        absolute_s: float,
        clock: Clock = time.time,
        *,
        max_sessions: int = 10_000,
        max_per_user: int = 20,
    ) -> None:
        if idle_s <= 0 or absolute_s <= 0 or max_sessions < 1 or max_per_user < 1:
            raise ValueError("session limits must be positive")
        self.idle_s = idle_s
        self.absolute_s = absolute_s
        self._clock = clock
        self._max = max_sessions
        self._max_per_user = max_per_user
        self._lock = threading.Lock()
        self._sessions: OrderedDict[str, Session] = OrderedDict()  # creation order: oldest first

    def _expired(self, session: Session, now: float) -> bool:
        return now - session.last_seen > self.idle_s or now - session.created_at > self.absolute_s

    def create(self, user: User) -> tuple[str, Session]:
        """A new session with a fresh ID and CSRF token. Returns the raw ID (for the cookie) and the session."""
        raw_id = secrets.token_urlsafe(32)
        now = self._clock()
        session = Session(
            id_hash=hash_session_id(raw_id),
            username=user.username,
            role=user.role,
            csrf_token=secrets.token_urlsafe(32),
            created_at=now,
            last_seen=now,
            must_change_password=user.temporary,
            credential_tag=user.credential_tag,
        )
        with self._lock:
            mine = [h for h, s in self._sessions.items() if s.username == user.username]
            for h in mine[: max(0, len(mine) - self._max_per_user + 1)]:
                del self._sessions[h]
            self._sessions[session.id_hash] = session
            if len(self._sessions) > self._max:
                self._purge_locked(now)
            while len(self._sessions) > self._max:
                self._sessions.popitem(last=False)
        return raw_id, session

    def get(self, raw_id: str | None) -> Session | None:
        """The live session for a raw ID, touching its idle timer; None when unknown or expired."""
        if not isinstance(raw_id, str) or not RAW_ID_RE.match(raw_id):
            return None
        id_hash = hash_session_id(raw_id)
        now = self._clock()
        with self._lock:
            session = self._sessions.get(id_hash)
            if session is None:
                return None
            if self._expired(session, now):
                del self._sessions[id_hash]
                return None
            session.last_seen = now
            return session

    def is_live(self, id_hash: str) -> bool:
        """Whether a session still exists and has not expired. Does not touch its idle timer."""
        now = self._clock()
        with self._lock:
            session = self._sessions.get(id_hash)
            return session is not None and not self._expired(session, now)

    def destroy(self, raw_id: str | None) -> bool:
        if not isinstance(raw_id, str) or not RAW_ID_RE.match(raw_id):
            return False
        return self.destroy_hash(hash_session_id(raw_id))

    def destroy_hash(self, id_hash: str) -> bool:
        with self._lock:
            return self._sessions.pop(id_hash, None) is not None

    def destroy_user(self, username: str) -> int:
        """End every session of a user (disabled, password changed). Returns how many ended."""
        with self._lock:
            doomed = [h for h, s in self._sessions.items() if s.username == username]
            for h in doomed:
                del self._sessions[h]
            return len(doomed)

    def _purge_locked(self, now: float) -> None:
        for h in [h for h, s in self._sessions.items() if self._expired(s, now)]:
            del self._sessions[h]

    def __len__(self) -> int:
        with self._lock:
            return len(self._sessions)
