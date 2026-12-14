"""Per-IP lockout after repeated 401s on the public API (Sprint 18).

The request-rate limiter caps total traffic per subject. Credential
stuffing against ``/v1/*`` (a ``partners`` or ``private`` publication) looks like
*valid* traffic from the limiter's point of view but triggers 401s
each time. This counter tracks 401 responses per client IP within a
sliding window; once the threshold is crossed the middleware shortcuts
further requests from the same IP with 429 until the window expires.

Thread-safe via an RLock; in-process by design (multi-worker
deployments should pair this with the Redis rate limiter — Sprint 12
enforces that combo).
"""

from __future__ import annotations

import threading
import time
from collections import deque


class PublicAuthLockout:
    """Sliding-window 401 counter keyed by client IP."""

    def __init__(self, *, threshold: int, window_seconds: int) -> None:
        self.threshold = max(0, int(threshold))
        self.window_seconds = max(1, int(window_seconds))
        self._events: dict[str, deque[float]] = {}
        self._lock = threading.RLock()
        self._last_sweep = time.monotonic()

    def record_failure(self, subject: str) -> None:
        """Store a 401 timestamp for ``subject`` (typically the client IP)."""
        if self.threshold <= 0:
            return
        now = time.monotonic()
        with self._lock:
            self._maybe_sweep(now)
            bucket = self._events.get(subject)
            if bucket is None:
                bucket = self._events[subject] = deque()
            self._evict(bucket, now)
            bucket.append(now)

    def is_locked(self, subject: str) -> bool:
        """Return True when ``subject`` has crossed the 401 threshold."""
        if self.threshold <= 0:
            return False
        with self._lock:
            bucket = self._events.get(subject)
            if not bucket:
                return False
            now = time.monotonic()
            self._evict(bucket, now)
            if not bucket:
                del self._events[subject]
                return False
            return len(bucket) >= self.threshold

    def reset(self, subject: str) -> None:
        with self._lock:
            self._events.pop(subject, None)

    def inherit(self, previous: PublicAuthLockout | None) -> None:
        """Keep the failure history of the lockout this one replaces."""
        if previous is None or previous is self:
            return
        with previous._lock:
            snapshot = {k: deque(v) for k, v in previous._events.items()}
        with self._lock:
            self._events.update(snapshot)

    def _maybe_sweep(self, now: float) -> None:
        # Drop subjects with no failure inside the window, at most once per
        # window, so distinct IPs cannot grow the dict without bound.
        if now - self._last_sweep < self.window_seconds:
            return
        self._last_sweep = now
        cutoff = now - self.window_seconds
        stale = [k for k, b in self._events.items() if not b or b[-1] <= cutoff]
        for key in stale:
            del self._events[key]

    def _evict(self, bucket: deque[float], now: float) -> None:
        cutoff = now - self.window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
