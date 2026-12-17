"""Prometheus metrics registry and helpers.

All metrics live in a dedicated ``CollectorRegistry`` so the test suite can
reset it between runs; in production the default registry is fine but tests
that instantiate the FastAPI app repeatedly would otherwise raise
``Duplicated timeseries`` errors from the global registry.
"""

from __future__ import annotations

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

# Shared registry used by both app middleware and the /metrics endpoint.
registry = CollectorRegistry()

# --- HTTP request metrics ----------------------------------------------------

request_count = Counter(
    "silene_requests_total",
    "Total HTTP requests handled by Silene.",
    labelnames=("endpoint", "method", "status"),
    registry=registry,
)

request_duration = Histogram(
    "silene_request_duration_seconds",
    "HTTP request latency in seconds.",
    labelnames=("endpoint", "method"),
    # Buckets tuned for typical Silene latency (ms range) with a long tail.
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
    registry=registry,
)

# --- Backend and policy counters --------------------------------------------

backend_errors = Counter(
    "silene_backend_errors_total",
    "Backend call failures grouped by error code.",
    labelnames=("error_code",),
    registry=registry,
)

# The load Silene puts on a source in direct mode (decision I-53, SEC-13:
# "coût source observable"). Per process: with several workers, sum them.
backend_inflight = Gauge(
    "silene_backend_inflight",
    "Calls to the source holding a place of backend.max_concurrent_requests.",
    registry=registry,
)

backend_circuit_open = Gauge(
    "silene_backend_circuit_open",
    "1 while the circuit breaker towards the source refuses calls, else 0.",
    registry=registry,
)

public_concurrency_refusals = Counter(
    "silene_public_concurrency_refusals_total",
    "Public requests refused because their subject held rate_limit.public_max_inflight already.",
    registry=registry,
)

backend_refusals = Counter(
    "silene_backend_refusals_total",
    "Calls refused without touching the source (saturated, circuit_open).",
    labelnames=("reason",),
    registry=registry,
)

rate_limit_hits = Counter(
    "silene_rate_limit_hits_total",
    "Number of requests rejected by a rate limiter.",
    labelnames=("scope",),
    registry=registry,
)

# Silent-failure visibility: pre-Sprint-10 two fail-open paths swallowed
# errors without surfacing a metric — a broken Redis or a corrupted
# SQLite could go unnoticed until traffic spiked. These counters let
# the Prometheus alerts notice.

rate_limit_redis_errors = Counter(
    "silene_rate_limit_redis_errors_total",
    "Redis errors swallowed by the rate limiter's fail-open path.",
    labelnames=("scope",),
    registry=registry,
)

usage_persist_errors = Counter(
    "silene_usage_persist_errors_total",
    "Failures while writing a usage_events row from the audit middleware.",
    registry=registry,
)


def render_latest() -> tuple[bytes, str]:
    """Return (body, content-type) for the ``/metrics`` endpoint response."""
    return generate_latest(registry), CONTENT_TYPE_LATEST
