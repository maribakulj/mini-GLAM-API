"""Calls in flight per public subject (decision I-61, SEC-13, spec V1 §9.2).

The quota limits how many requests a subject makes in a window; this
limits how many it has open at once, so that one caller can no longer
fill the ceiling of calls to the source (``backend.max_concurrent_requests``)
by itself. A place is taken without waiting: a subject past its share is
refused at once (``429 concurrency_exceeded``). In memory and per process,
like the ceiling: with several workers the effective share is the number of workers times
``rate_limit.public_max_inflight``.
"""

from __future__ import annotations

import threading

DEFAULT_PUBLIC_MAX_INFLIGHT = 2


class InflightLimiter:
    def __init__(self, maximum: int = DEFAULT_PUBLIC_MAX_INFLIGHT) -> None:
        self.maximum = max(1, int(maximum))
        self._held: dict[str, int] = {}
        self._lock = threading.Lock()

    def acquire(self, subject: str, maximum: int | None = None) -> bool:
        """Take a place for ``subject``; ``False`` when its share is full.

        ``maximum`` overrides the limiter's own (the configuration of the
        request, which a reload may have changed).
        """
        limit = self.maximum if maximum is None else max(1, int(maximum))
        with self._lock:
            held = self._held.get(subject, 0)
            if held >= limit:
                return False
            self._held[subject] = held + 1
            return True

    def release(self, subject: str) -> None:
        """Give back a place of ``subject``; its entry goes at zero."""
        with self._lock:
            held = self._held.get(subject, 0) - 1
            if held > 0:
                self._held[subject] = held
            else:
                self._held.pop(subject, None)

    def held(self) -> dict[str, int]:
        """The places held now, by subject (a copy)."""
        with self._lock:
            return dict(self._held)
