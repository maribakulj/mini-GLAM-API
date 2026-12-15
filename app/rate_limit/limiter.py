"""In-memory sliding-window rate limiter.

The store is a per-subject deque of timestamps. ``allow(subject)`` evicts any
timestamp older than ``window_seconds`` and accepts the request if fewer than
``max_requests`` remain. This is the simplest shape that matches the public
and admin-login policies: the class is synchronous and lock-protected.

Audit 2026-12 (P3.5): subjects whose window has fully elapsed are evicted
(on access, and by a sweep at most once per window), so a stream of
distinct client IPs cannot grow the dict without bound; ``inherit``
carries live windows across a config reload.
"""

from __future__ import annotations

import threading
import time
from collections import deque

# Conservative defaults used when a caller omits explicit limits. Production
# values are driven by ``RateLimitConfig`` through the dependency container.
DEFAULT_MAX_REQUESTS_PER_WINDOW = 60
DEFAULT_WINDOW_SECONDS = 60


class InMemoryRateLimiter:
    def __init__(
        self,
        max_requests: int = DEFAULT_MAX_REQUESTS_PER_WINDOW,
        window_seconds: int = DEFAULT_WINDOW_SECONDS,
    ) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.buckets: dict[str, deque[float]] = {}
        self._lock = threading.Lock()
        self._last_sweep = time.monotonic()

    def allow(self, subject: str, limit: int | None = None) -> bool:
        """Count one request for ``subject``; ``limit`` overrides ``max_requests``."""
        maximum = self.max_requests if limit is None else limit
        now = time.monotonic()
        with self._lock:
            self._maybe_sweep(now)
            bucket = self.buckets.get(subject)
            if bucket is None:
                bucket = self.buckets[subject] = deque()
            self._prune(bucket, now)
            if len(bucket) >= maximum:
                return False
            bucket.append(now)
            return True

    def inherit(self, previous: object) -> None:
        """Adopt the live windows of the limiter this one replaces."""
        if not isinstance(previous, InMemoryRateLimiter):
            return
        with previous._lock:
            snapshot = {k: deque(v) for k, v in previous.buckets.items()}
        with self._lock:
            self.buckets.update(snapshot)

    def _prune(self, bucket: deque[float], now: float) -> None:
        while bucket and now - bucket[0] > self.window_seconds:
            bucket.popleft()

    def _maybe_sweep(self, now: float) -> None:
        if now - self._last_sweep < self.window_seconds:
            return
        self._last_sweep = now
        stale = [k for k, b in self.buckets.items() if not b or now - b[-1] > self.window_seconds]
        for key in stale:
            del self.buckets[key]
