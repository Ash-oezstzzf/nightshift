"""In-memory sliding-window rate limiter (C-04).

Each (bucket, key) pair keeps the times of its recent allowed hits, at most `limit` of them, so memory
per key is bounded by the limit. The number of keys is bounded too: when full, expired keys are purged
and then the least recently used are dropped. Dropping a key forgets its history, which errs towards
allowing a request; the cap is far above what one on-call team produces, so in practice it only
matters under a flood, where R-02 (a reverse proxy) is the real answer.
"""

from __future__ import annotations

import math
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable

Clock = Callable[[], float]


class RateLimiter:
    def __init__(self, clock: Clock = time.monotonic, *, max_keys: int = 10_000) -> None:
        if max_keys < 1:
            raise ValueError("max_keys must be positive")
        self._clock = clock
        self._max_keys = max_keys
        self._lock = threading.Lock()
        self._hits: OrderedDict[tuple[str, str], tuple[float, deque[float]]] = OrderedDict()

    @staticmethod
    def _check_args(limit: int, window_s: float) -> None:
        if limit < 1 or window_s <= 0:
            raise ValueError("limit and window must be positive")

    def _window(self, bucket: str, key: str, window_s: float, now: float, *, create: bool) -> deque[float] | None:
        entry = self._hits.get((bucket, key))
        if entry is None:
            if not create:
                return None
            self._make_room(now)
            entry = (window_s, deque())
            self._hits[(bucket, key)] = entry
        else:
            self._hits.move_to_end((bucket, key))
        times = entry[1]
        while times and times[0] <= now - window_s:
            times.popleft()
        return times

    def _make_room(self, now: float) -> None:
        if len(self._hits) < self._max_keys:
            return
        for k, (window_s, times) in list(self._hits.items()):
            if not times or times[-1] <= now - window_s:
                del self._hits[k]
        while len(self._hits) >= self._max_keys:
            self._hits.popitem(last=False)

    @staticmethod
    def _retry_after(times: deque[float], window_s: float, now: float) -> int:
        return max(1, math.ceil(times[0] + window_s - now))

    def hit(self, bucket: str, key: str, limit: int, window_s: float) -> tuple[bool, int]:
        """Record one attempt. Returns (allowed, retry_after_s); a denied attempt is not recorded."""
        self._check_args(limit, window_s)
        now = self._clock()
        with self._lock:
            times = self._window(bucket, key, window_s, now, create=True)
            if times is None:  # pragma: no cover - create=True always returns a window
                return False, 1
            if len(times) >= limit:
                return False, self._retry_after(times, window_s, now)
            times.append(now)
            return True, 0

    def blocked(self, bucket: str, key: str, limit: int, window_s: float) -> tuple[bool, int]:
        """Whether the next hit would be denied, without recording anything (for lockouts)."""
        self._check_args(limit, window_s)
        now = self._clock()
        with self._lock:
            times = self._window(bucket, key, window_s, now, create=False)
            if times is None or len(times) < limit:
                return False, 0
            return True, self._retry_after(times, window_s, now)

    def reset(self, bucket: str, key: str) -> None:
        with self._lock:
            self._hits.pop((bucket, key), None)

    def __len__(self) -> int:
        with self._lock:
            return len(self._hits)
