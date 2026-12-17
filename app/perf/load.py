"""Closed-loop load through the real server (lot L8-b).

Spec V1 §15.1 ("Charge source") asks that a load test never pushes
Silene past its configured ceilings and that it degrades in a controlled
way: a refusal is a 429 or a 503 that says when to come back, never a
500, a reset connection or a hang. :func:`closed_loop` starts
``clients`` threads, each with its own connection, that send their next
request as soon as the previous one answered, for ``seconds``;
:func:`summarize` reads what came back against the quota.

The sliding-window limiter of :mod:`app.rate_limit.limiter` admits at
most ``quota`` requests of one subject in any ``window`` seconds: over a
phase shorter than the window, the answers served can never exceed the
quota, whatever came before.
"""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

# Statuses of a controlled refusal (spec V1 §15.1): each must carry Retry-After.
REFUSALS = frozenset({429, 503})


@dataclass(frozen=True)
class Outcome:
    status: int  # 0: no answer (timeout, connection error)
    ms: float
    retry_after: bool
    # Silene's X-Request-ID: pairs an answer with what the source saw.
    request_id: str | None = None


Params = list[tuple[str, str]]


def closed_loop(
    base: str,
    *,
    clients: int,
    seconds: float,
    path: str,
    params_for: Callable[[int], Params],
    timeout: float = 30.0,
) -> list[Outcome]:
    """``clients`` concurrent callers on ``path`` for ``seconds``."""
    outcomes: list[Outcome] = []
    lock = threading.Lock()
    counter = iter(range(1 << 62))
    deadline = time.perf_counter() + seconds

    def caller() -> None:
        with httpx.Client(base_url=base, timeout=timeout) as client:
            while time.perf_counter() < deadline:
                with lock:
                    n = next(counter)
                began = time.perf_counter()
                request_id: str | None = None
                try:
                    response = client.get(path, params=tuple(params_for(n)))
                    status = response.status_code
                    retry_after = "retry-after" in response.headers
                    request_id = response.headers.get("x-request-id")
                except httpx.HTTPError:
                    status, retry_after = 0, False
                ms = (time.perf_counter() - began) * 1000
                with lock:
                    outcomes.append(Outcome(status, ms, retry_after, request_id))

    threads = [threading.Thread(target=caller, daemon=True) for _ in range(max(1, clients))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(seconds + timeout + 5)
    return outcomes


def _p95(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)], 1)


def summarize(
    outcomes: list[Outcome], *, seconds: float, clients: int, quota: int, window: float
) -> dict[str, Any]:
    """What the load got back, and whether it stayed controlled."""
    statuses: dict[str, int] = {}
    for outcome in outcomes:
        statuses[str(outcome.status)] = statuses.get(str(outcome.status), 0) + 1
    served = [o for o in outcomes if o.status == 200]
    refused = [o for o in outcomes if o.status in REFUSALS]
    unexpected = len(outcomes) - len(served) - len(refused)
    bare = sum(1 for o in refused if not o.retry_after)
    checks = {
        # Over a phase shorter than the window, the quota bounds what is served.
        "within_quota": seconds < window and len(served) <= quota,
        # The quota was really exceeded: otherwise the phase proved nothing.
        "quota_reached": bool(refused),
        "no_unexpected": unexpected == 0,
        "refusals_say_when": bare == 0,
    }
    return {
        "clients": clients,
        "seconds": seconds,
        "quota": quota,
        "window_seconds": window,
        "requests": len(outcomes),
        "served": len(served),
        "refused": len(refused),
        "unexpected": unexpected,
        "refusals_without_retry_after": bare,
        "statuses": dict(sorted(statuses.items())),
        "answered_per_second": round(len(outcomes) / seconds, 1) if seconds else None,
        "served_p95_ms": _p95([o.ms for o in served]),
        "refused_p95_ms": _p95([o.ms for o in refused]),
        "checks": checks,
        "ok": all(checks.values()),
    }
