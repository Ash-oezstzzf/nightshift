"""Server-side sessions (C-05; T-02, T-03, T-28)."""

from __future__ import annotations

import hashlib

import pytest

from nightshift.security.passwords import hash_password
from nightshift.security.sessions import SessionStore
from nightshift.security.users import User
from tests.security.conftest import FakeClock

HASH = hash_password("a-good-long-password")


def user(name: str = "vera", role: str = "viewer") -> User:
    return User(username=name, role=role, password_hash=HASH)  # type: ignore[arg-type]


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def store(clock: FakeClock) -> SessionStore:
    return SessionStore(idle_s=1800, absolute_s=43_200, clock=clock)


def test_c05_ids_are_random_and_only_hashes_are_kept(store: SessionStore) -> None:
    raw, session = store.create(user())
    assert len(raw) == 43  # 256 bits, URL-safe
    assert session.id_hash == hashlib.sha256(raw.encode()).hexdigest()
    assert raw not in repr(store._sessions)  # noqa: SLF001 - checking what is kept
    raw2, session2 = store.create(user())
    assert raw2 != raw
    assert session2.csrf_token != session.csrf_token
    assert len(session.csrf_token) >= 40
    assert store.get(raw) is session


def test_c05_idle_expiry(store: SessionStore, clock: FakeClock) -> None:
    raw, _ = store.create(user())
    clock.advance(1700)
    assert store.get(raw) is not None  # touching resets the idle timer
    clock.advance(1700)
    assert store.get(raw) is not None
    clock.advance(1801)
    assert store.get(raw) is None
    assert len(store) == 0


def test_c05_absolute_expiry_even_when_active(store: SessionStore, clock: FakeClock) -> None:
    raw, _ = store.create(user())
    for _ in range(24):
        clock.advance(1800)
        assert store.get(raw) is not None
    clock.advance(1)
    assert store.get(raw) is None


def test_c05_destroy_and_destroy_user(store: SessionStore) -> None:
    raw1, _ = store.create(user("vera"))
    raw2, _ = store.create(user("vera"))
    raw3, _ = store.create(user("otto", "operator"))
    assert store.destroy(raw1)
    assert not store.destroy(raw1)
    assert store.get(raw1) is None
    assert store.destroy_user("vera") == 1
    assert store.get(raw2) is None
    assert store.get(raw3) is not None


@pytest.mark.parametrize("bad", [None, "", "short", "x" * 43 + "!", "../../" + "a" * 37, 5])
def test_c05_malformed_ids_are_rejected(store: SessionStore, bad: object) -> None:
    assert store.get(bad) is None  # type: ignore[arg-type]
    assert store.destroy(bad) is False  # type: ignore[arg-type]


def test_c05_store_is_bounded(clock: FakeClock) -> None:
    store = SessionStore(idle_s=60, absolute_s=600, clock=clock, max_sessions=3, max_per_user=10)
    raws = [store.create(user(f"u{i}"))[0] for i in range(5)]
    assert len(store) == 3
    assert store.get(raws[0]) is None and store.get(raws[1]) is None
    assert store.get(raws[4]) is not None


def test_c05_store_purges_expired_before_evicting(clock: FakeClock) -> None:
    store = SessionStore(idle_s=60, absolute_s=600, clock=clock, max_sessions=2)
    old = store.create(user("a"))[0]
    keep = store.create(user("b"))[0]
    clock.advance(30)
    store.get(keep)
    clock.advance(40)  # `old` is idle-expired, `keep` is not
    newest = store.create(user("c"))[0]
    assert store.get(old) is None
    assert store.get(keep) is not None
    assert store.get(newest) is not None


def test_c05_sessions_per_user_are_bounded(clock: FakeClock) -> None:
    store = SessionStore(idle_s=60, absolute_s=600, clock=clock, max_per_user=2)
    first = store.create(user())[0]
    store.create(user())
    store.create(user())
    assert len(store) == 2
    assert store.get(first) is None


def test_c05_is_live_does_not_keep_a_session_alive(store: SessionStore, clock: FakeClock) -> None:
    raw, session = store.create(user())
    clock.advance(store.idle_s - 1)
    assert store.is_live(session.id_hash)
    clock.advance(2)
    assert not store.is_live(session.id_hash)
    assert store.get(raw) is None
    assert not store.is_live("unknown")


def test_session_info(store: SessionStore) -> None:
    _, session = store.create(user("alma", "approver"))
    info = session.info()
    assert info.user.username == "alma"
    assert info.user.role == "approver"
    assert info.csrf_token == session.csrf_token


def test_invalid_limits() -> None:
    with pytest.raises(ValueError, match="positive"):
        SessionStore(idle_s=0, absolute_s=1)
