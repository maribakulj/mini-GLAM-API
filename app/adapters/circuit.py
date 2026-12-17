"""A simple circuit breaker for the calls to a source (decision I-53, SEC-13).

Three states:

* ``closed``: every call goes through; consecutive failures are counted,
  and any answer from the source starts the count again;
* ``open``: reached at ``failure_threshold`` consecutive failures; every
  call is refused for ``open_seconds``, without touching the source;
* ``half_open``: once ``open_seconds`` have passed, one trial call goes
  through, the others are refused as open; a successful trial closes,
  a failed one opens again for the whole time.

Only the trial decides while the breaker is not closed: a call admitted
before it opened, answering late, neither closes it nor lengthens it.
What counts as a failure is the caller's business
(:class:`~app.adapters.http_engine.HttpEngineAdapter`): ``unavailable``
outcomes, never a 4xx nor a refusal of Silene's own.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

State = Literal["closed", "open", "half_open"]
Outcome = Literal["success", "failure", "neutral"]

# What a refused caller is told to wait while a trial runs: the trial
# answers within the deadline, and Retry-After counts whole seconds.
TRIAL_RETRY_AFTER_SECONDS = 1.0


@dataclass(frozen=True)
class Ticket:
    """The breaker's answer to one call."""

    allowed: bool
    trial: bool = False
    # Seconds the refused caller should wait (0 when allowed).
    retry_after: float = 0.0


class CircuitBreaker:
    def __init__(
        self,
        failure_threshold: int,
        open_seconds: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        on_change: Callable[[State], None] | None = None,
    ) -> None:
        self.failure_threshold = max(1, int(failure_threshold))
        self.open_seconds = max(0.0, float(open_seconds))
        self._clock = clock
        self._on_change = on_change
        self._lock = threading.Lock()
        self._state: State = "closed"
        self._failures = 0
        self._opened_at = 0.0
        self._trial_running = False

    @property
    def state(self) -> State:
        with self._lock:
            return self._state

    def _set(self, state: State) -> None:
        # Under the lock.
        if state != self._state:
            self._state = state
            if self._on_change is not None:
                self._on_change(state)

    def _left(self) -> float:
        return max(0.0, self._opened_at + self.open_seconds - self._clock())

    def blocked_for(self) -> float | None:
        """Seconds a call would be refused for now; ``None``: it may try.

        Changes nothing: a caller asks before waiting for a place, so an
        open breaker refuses at once.
        """
        with self._lock:
            if self._state == "open":
                left = self._left()
                return left if left > 0 else None
            if self._state == "half_open" and self._trial_running:
                return TRIAL_RETRY_AFTER_SECONDS
            return None

    def admit(self) -> Ticket:
        with self._lock:
            if self._state == "closed":
                return Ticket(allowed=True)
            if self._state == "open":
                left = self._left()
                if left > 0:
                    return Ticket(allowed=False, retry_after=left)
                self._set("half_open")
            if self._trial_running:
                return Ticket(allowed=False, retry_after=TRIAL_RETRY_AFTER_SECONDS)
            self._trial_running = True
            return Ticket(allowed=True, trial=True)

    def record(self, ticket: Ticket, outcome: Outcome) -> None:
        """What the admitted call ended with."""
        if not ticket.allowed:
            return
        with self._lock:
            if ticket.trial:
                self._trial_running = False
                if outcome == "success":
                    self._failures = 0
                    self._set("closed")
                elif outcome == "failure":
                    self._opened_at = self._clock()
                    self._set("open")
                return
            if self._state != "closed":
                # Admitted before the breaker opened: only the trial decides.
                return
            if outcome == "success":
                self._failures = 0
            elif outcome == "failure":
                self._failures += 1
                if self._failures >= self.failure_threshold:
                    self._opened_at = self._clock()
                    self._set("open")
