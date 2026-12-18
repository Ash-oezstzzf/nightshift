"""Sliding-window rate limiter (C-04; T-24, T-28)."""

from __future__ import annotations

import pytest

from nightshift.security.ratelimit import RateLimiter
from tests.security.conftest import FakeClock


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(0.0)


@pytest.fixture
def limiter(clock: FakeClock) -> RateLimiter:
    return RateLimiter(clock)


def test_c04_allows_up_to_limit_then_denies_with_retry_after(limiter: RateLimiter, clock: FakeClock) -> None:
    for _ in range(3):
        assert limiter.hit("b", "k", 3, 60) == (True, 0)
        clock.advance(10)
    allowed, retry = limiter.hit("b", "k", 3, 60)
    assert not allowed
    assert retry == 30  # the first hit (t=0) leaves the window at t=60; now is t=30


def test_c04_window_slides(limiter: RateLimiter, clock: FakeClock) -> None:
    assert limiter.hit("b", "k", 2, 60)[0]
    clock.advance(30)
    assert limiter.hit("b", "k", 2, 60)[0]
    assert not limiter.hit("b", "k", 2, 60)[0]
    clock.advance(30)  # the first hit has left the window
    assert limiter.hit("b", "k", 2, 60)[0]
    assert not limiter.hit("b", "k", 2, 60)[0]


def test_c04_denied_hits_are_not_recorded(limiter: RateLimiter, clock: FakeClock) -> None:
    limiter.hit("b", "k", 1, 10)
    for _ in range(100):
        limiter.hit("b", "k", 1, 10)
    clock.advance(10)
    assert limiter.hit("b", "k", 1, 10)[0]


def test_c04_buckets_and_keys_are_separate(limiter: RateLimiter) -> None:
    assert limiter.hit("a", "k", 1, 60)[0]
    assert limiter.hit("b", "k", 1, 60)[0]
    assert limiter.hit("a", "j", 1, 60)[0]
    assert not limiter.hit("a", "k", 1, 60)[0]


def test_c04_blocked_does_not_record(limiter: RateLimiter, clock: FakeClock) -> None:
    assert limiter.blocked("b", "k", 2, 60) == (False, 0)
    limiter.hit("b", "k", 2, 60)
    assert limiter.blocked("b", "k", 2, 60) == (False, 0)
    limiter.hit("b", "k", 2, 60)
    blocked, retry = limiter.blocked("b", "k", 2, 60)
    assert blocked and retry == 60
    limiter.reset("b", "k")
    assert limiter.blocked("b", "k", 2, 60) == (False, 0)


def test_c04_key_count_is_bounded(clock: FakeClock) -> None:
    limiter = RateLimiter(clock, max_keys=100)
    for i in range(1000):
        limiter.hit("b", f"ip{i}", 5, 60)
    assert len(limiter) <= 100


def test_c04_expired_keys_are_purged_first(clock: FakeClock) -> None:
    limiter = RateLimiter(clock, max_keys=2)
    limiter.hit("b", "old", 1, 10)
    limiter.hit("b", "active", 1, 100)
    clock.advance(20)
    limiter.hit("b", "new", 1, 10)
    assert not limiter.hit("b", "active", 1, 100)[0]  # still remembered: the expired key went first


def test_c04_retry_after_is_at_least_one(clock: FakeClock) -> None:
    limiter = RateLimiter(clock)
    limiter.hit("b", "k", 1, 0.5)
    assert limiter.hit("b", "k", 1, 0.5) == (False, 1)


def test_invalid_arguments(limiter: RateLimiter) -> None:
    with pytest.raises(ValueError):
        limiter.hit("b", "k", 0, 60)
    with pytest.raises(ValueError):
        limiter.blocked("b", "k", 1, 0)
    with pytest.raises(ValueError):
        RateLimiter(max_keys=0)
