"""Lot L8-l: the load Silene sends to a source (decision I-53; SEC-13, §15.1).

Spec V1 SEC-13 names concurrency, a global budget, a circuit breaker and
bounded retries; §15.1 ("Charge source") asks that Silene never goes
past its configured ceilings. In direct mode (Elasticsearch, OpenSearch,
Solr: :class:`~app.adapters.http_engine.HttpEngineAdapter`):

* at most ``backend.max_concurrent_requests`` calls at the source per
  process; a call waits for a place at most one second, then fails with
  ``503 backend_saturated`` and ``Retry-After: 1``, without touching the
  source;
* a circuit breaker counts consecutive ``unavailable`` failures
  (transport, time-out, 5xx and 429 after retries; never a 4xx nor a
  refusal), opens at ``failure_threshold``, refuses every call for
  ``open_seconds`` (503 ``backend_unavailable``, ``Retry-After`` the
  seconds left), then lets one trial through;
* a read or write time-out is not retried (the source may still be
  working); a refused connection is;
* each attempt gets ``min(timeout_seconds, what is left of
  retry_deadline_seconds)``: a call lasts at most the deadline plus the
  second of waiting for a place.

The load tests run a real ``uvicorn`` against the stand-in of lot L8-b,
which can also be a source that does not abandon a search when Silene
leaves it (as Solr may).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from app.adapters.circuit import CircuitBreaker
from app.adapters.elasticsearch.adapter import ElasticsearchAdapter
from app.adapters.factory import build_adapter
from app.adapters.source_load import source_ceiling
from app.config.models import AppConfig, BackendConfig
from app.connectors.errors import CONNECTOR_ERROR_KINDS, ConnectorError, allowed_codes
from app.metrics import backend_circuit_open, backend_inflight, backend_refusals, registry
from app.publication.widening import NEUTRAL_FIELDS
from app.schemas.query import NormalizedQuery
from tests._engine_standin import Engine, engine, peak_at_source, searches_so_far
from tests._publication import authorized, published
from tests._uvicorn import UVICORN_ADMIN_KEY, running_app

# ---------------------------------------------------------------------------
# The circuit breaker, on a simulated clock
# ---------------------------------------------------------------------------

# Decision I-61 (lot L8-q): ``record`` also takes the subject the call was
# made for. Hard failures open the breaker from one subject, as here.
SUBJECT = "ip:198.51.100.7"


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_the_breaker_opens_at_the_threshold_of_consecutive_failures() -> None:
    clock = _Clock()
    breaker = CircuitBreaker(failure_threshold=3, open_seconds=30, clock=clock)
    for _ in range(2):
        ticket = breaker.admit()
        assert ticket.allowed and not ticket.trial
        breaker.record(ticket, "failure", SUBJECT)
    assert breaker.state == "closed"
    # A success in between starts the count again.
    breaker.record(breaker.admit(), "success", SUBJECT)
    for _ in range(2):
        breaker.record(breaker.admit(), "failure", SUBJECT)
    assert breaker.state == "closed"
    breaker.record(breaker.admit(), "failure", SUBJECT)
    assert breaker.state == "open"
    refused = breaker.admit()
    assert not refused.allowed
    assert refused.retry_after == pytest.approx(30)
    clock.now += 12.2
    assert breaker.blocked_for() == pytest.approx(17.8)
    assert breaker.admit().retry_after == pytest.approx(17.8)


def test_after_the_open_time_one_trial_only_then_it_decides() -> None:
    clock = _Clock()
    breaker = CircuitBreaker(failure_threshold=1, open_seconds=5, clock=clock)
    breaker.record(breaker.admit(), "failure", SUBJECT)
    assert breaker.state == "open"
    clock.now += 5
    assert breaker.blocked_for() is None
    trial = breaker.admit()
    assert trial.allowed and trial.trial
    assert breaker.state == "half_open"
    # Others are refused as open while the trial runs.
    other = breaker.admit()
    assert not other.allowed and other.retry_after >= 1
    assert breaker.blocked_for() is not None
    # A failed trial opens again, for the whole time.
    breaker.record(trial, "failure", SUBJECT)
    assert breaker.state == "open"
    assert breaker.admit().retry_after == pytest.approx(5)
    clock.now += 5
    trial = breaker.admit()
    breaker.record(trial, "success", SUBJECT)
    assert breaker.state == "closed"
    assert breaker.admit().allowed


def test_a_trial_that_ended_neither_way_frees_the_next_trial() -> None:
    clock = _Clock()
    breaker = CircuitBreaker(failure_threshold=1, open_seconds=1, clock=clock)
    breaker.record(breaker.admit(), "failure", SUBJECT)
    clock.now += 1
    trial = breaker.admit()
    breaker.record(trial, "neutral", SUBJECT)
    assert breaker.state == "half_open"
    assert breaker.admit().trial


def test_a_late_answer_does_not_close_an_open_breaker() -> None:
    clock = _Clock()
    breaker = CircuitBreaker(failure_threshold=2, open_seconds=10, clock=clock)
    early = breaker.admit()  # admitted while closed, answers late
    breaker.record(breaker.admit(), "failure", SUBJECT)
    breaker.record(breaker.admit(), "failure", SUBJECT)
    assert breaker.state == "open"
    breaker.record(early, "success", SUBJECT)
    assert breaker.state == "open"
    clock.now += 3
    breaker.record(early, "failure", SUBJECT)
    # Nor does a late failure lengthen the open time.
    assert breaker.blocked_for() == pytest.approx(7)


# ---------------------------------------------------------------------------
# The adapter, on a mock transport
# ---------------------------------------------------------------------------


class _Transport(httpx.BaseTransport):
    def __init__(self, behaviour: Any) -> None:
        self.behaviour = behaviour
        self.calls = 0
        self.timeouts: list[dict[str, float | None]] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        self.timeouts.append(dict(request.extensions.get("timeout") or {}))
        result = self.behaviour(request)
        if isinstance(result, BaseException):
            raise result
        return result  # type: ignore[no-any-return]


def _adapter(behaviour: Any, **kwargs: Any) -> tuple[ElasticsearchAdapter, _Transport]:
    transport = _Transport(behaviour)
    settings: dict[str, Any] = {"retry_backoff_seconds": 0.0, "max_retries": 2, **kwargs}
    adapter = ElasticsearchAdapter(
        "http://es.local", "records", client=httpx.Client(transport=transport), **settings
    )
    return adapter, transport


def _search(adapter: ElasticsearchAdapter) -> Any:
    return adapter.search(authorized(NormalizedQuery(q="x")))


_HITS = {"hits": {"total": {"value": 0, "relation": "eq"}, "hits": []}}


@pytest.mark.parametrize("error", [httpx.ReadTimeout, httpx.WriteTimeout])
def test_a_read_or_write_time_out_is_not_retried(error: type[httpx.TimeoutException]) -> None:
    adapter, transport = _adapter(lambda r: error("slow", request=r))
    with pytest.raises(ConnectorError) as raised:
        _search(adapter)
    assert raised.value.kind == "unavailable"
    assert transport.calls == 1


@pytest.mark.parametrize(
    "error", [httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout, httpx.ReadError]
)
def test_a_refused_connection_is_retried(error: type[httpx.TransportError]) -> None:
    adapter, transport = _adapter(lambda r: error("refused", request=r))
    with pytest.raises(ConnectorError) as raised:
        _search(adapter)
    assert raised.value.kind == "unavailable"
    assert transport.calls == 3


def test_a_4xx_never_counts_for_the_breaker() -> None:
    adapter, transport = _adapter(
        lambda r: httpx.Response(400, json={"error": "bad"}), failure_threshold=2
    )
    for _ in range(6):
        with pytest.raises(ConnectorError) as raised:
            _search(adapter)
        assert raised.value.code == "backend_rejected_request"
    assert transport.calls == 6
    assert adapter.breaker.state == "closed"


def test_a_5xx_after_retries_and_a_transport_failure_count() -> None:
    adapter, transport = _adapter(lambda r: httpx.Response(503, json={}), failure_threshold=2)
    for _ in range(2):
        with pytest.raises(ConnectorError):
            _search(adapter)
    assert transport.calls == 2 * 3
    assert adapter.breaker.state == "open"
    # Open: refused at once, without touching the source.
    with pytest.raises(ConnectorError) as raised:
        _search(adapter)
    assert transport.calls == 6
    assert raised.value.status_code == 503
    assert raised.value.code == "backend_unavailable"
    assert raised.value.details == {"reason": "circuit_open"}
    assert int(raised.value.headers["Retry-After"]) >= 1
    # readyz says not ready, without a request to the source.
    assert adapter.ready() is False
    assert transport.calls == 6


def test_a_429_after_retries_counts_too() -> None:
    adapter, _ = _adapter(lambda r: httpx.Response(429, json={}), failure_threshold=1)
    with pytest.raises(ConnectorError) as raised:
        _search(adapter)
    assert raised.value.code == "backend_quota_exceeded"
    assert adapter.breaker.state == "open"


def test_each_attempt_gets_what_is_left_of_the_deadline() -> None:
    def slow(request: httpx.Request) -> Any:
        time.sleep(0.15)
        return httpx.ConnectError("refused", request=request)

    adapter, transport = _adapter(
        slow, timeout_seconds=15.0, max_retries=10, retry_deadline_seconds=0.4
    )
    with pytest.raises(ConnectorError):
        _search(adapter)
    # Never the full 15 s: each attempt is cut to the time left.
    budgets = [t.get("read") for t in transport.timeouts]
    assert budgets and all(b is not None and b <= 0.4 + 1e-6 for b in budgets), budgets
    assert budgets == sorted(budgets, reverse=True)
    # No attempt starts with the budget spent.
    assert transport.calls <= 3


def test_a_call_lasts_at_most_the_deadline_plus_the_wait_for_a_place() -> None:
    # A transport that sleeps its whole read time-out, as a hung source.
    def hung(request: httpx.Request) -> Any:
        timeout = request.extensions["timeout"]["read"]
        time.sleep(timeout)
        return httpx.ReadTimeout("hung", request=request)

    adapter, transport = _adapter(hung, timeout_seconds=15.0, retry_deadline_seconds=0.5)
    began = time.monotonic()
    with pytest.raises(ConnectorError):
        _search(adapter)
    assert time.monotonic() - began <= 0.5 + 1.0
    assert transport.calls == 1


def test_a_call_past_the_ceiling_waits_one_second_then_is_refused() -> None:
    release = threading.Event()
    entered = threading.Semaphore(0)

    def held(request: httpx.Request) -> Any:
        entered.release()
        release.wait(10)
        return httpx.Response(200, json=_HITS)

    # Second review of L8, F3: only the live adapter publishes the gauges
    # read below, so this one is built live.
    adapter, transport = _adapter(held, max_concurrent_requests=2, live=True)
    workers = [threading.Thread(target=_search, args=(adapter,)) for _ in range(2)]
    for worker in workers:
        worker.start()
    for _ in range(2):
        assert entered.acquire(timeout=5)
    try:
        refusals = backend_refusals.labels(reason="saturated")._value.get()
        began = time.monotonic()
        with pytest.raises(ConnectorError) as raised:
            _search(adapter)
        waited = time.monotonic() - began
        assert 0.9 <= waited <= 2.0, waited
        assert raised.value.kind == "saturated"
        assert raised.value.code == "backend_saturated"
        assert raised.value.status_code == 503
        assert raised.value.headers["Retry-After"] == "1"
        assert transport.calls == 2
        assert backend_refusals.labels(reason="saturated")._value.get() == refusals + 1
        assert _gauge("silene_backend_inflight") >= 2
        # A refusal does not count for the breaker.
        assert adapter.breaker.state == "closed"
    finally:
        release.set()
        for worker in workers:
            worker.join(5)


def _gauge(name: str) -> float:
    value = registry.get_sample_value(name)
    assert value is not None, name
    return value


def test_the_metrics_follow_the_breaker() -> None:
    # Second review of L8, F3: only the live adapter publishes the gauges.
    adapter, _ = _adapter(lambda r: httpx.Response(502, json={}), failure_threshold=1, live=True)
    assert _gauge("silene_backend_circuit_open") == 0
    with pytest.raises(ConnectorError):
        _search(adapter)
    assert _gauge("silene_backend_circuit_open") == 1
    before = backend_refusals.labels(reason="circuit_open")._value.get()
    with pytest.raises(ConnectorError):
        _search(adapter)
    assert backend_refusals.labels(reason="circuit_open")._value.get() == before + 1
    assert backend_inflight is not None and backend_circuit_open is not None


# ---------------------------------------------------------------------------
# Configuration and taxonomy
# ---------------------------------------------------------------------------


def test_the_defaults_and_their_bounds() -> None:
    backend = BackendConfig()
    assert backend.max_concurrent_requests == 5
    assert backend.circuit_breaker.failure_threshold == 5
    assert backend.circuit_breaker.open_seconds == 30
    for bad in (
        {"max_concurrent_requests": 0},
        {"max_concurrent_requests": 51},
        {"circuit_breaker": {"failure_threshold": 0}},
        {"circuit_breaker": {"failure_threshold": 101}},
        {"circuit_breaker": {"open_seconds": 0.5}},
        {"circuit_breaker": {"open_seconds": 601}},
        {"circuit_breaker": {"unknown": 1}},
    ):
        with pytest.raises(ValidationError):
            BackendConfig.model_validate(bad)
    BackendConfig.model_validate(
        {"max_concurrent_requests": 50, "circuit_breaker": {"failure_threshold": 100}}
    )


@pytest.mark.parametrize(
    "block",
    [
        {"max_concurrent_requests": 7},
        {"circuit_breaker": {"failure_threshold": 9}},
        {"circuit_breaker": {"open_seconds": 60}},
    ],
)
def test_a_mirror_block_refuses_the_source_load_settings(block: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="mirror"):
        BackendConfig.model_validate({"type": "mirror", **block})
    BackendConfig.model_validate({"type": "mirror"})


def test_the_factory_hands_the_settings_to_the_adapter() -> None:
    config = AppConfig.model_validate(
        {
            "backend": {
                "max_concurrent_requests": 3,
                "circuit_breaker": {"failure_threshold": 4, "open_seconds": 12},
            }
        }
    )
    adapter = build_adapter(config)
    assert adapter.max_concurrent_requests == 3  # type: ignore[attr-defined]
    assert adapter.breaker.failure_threshold == 4  # type: ignore[attr-defined]
    assert adapter.breaker.open_seconds == 12  # type: ignore[attr-defined]


def test_the_settings_publish_nothing() -> None:
    for path in (
        "backend.max_concurrent_requests",
        "backend.circuit_breaker.failure_threshold",
        "backend.circuit_breaker.open_seconds",
    ):
        assert path in NEUTRAL_FIELDS


def test_the_effective_ceiling_counts_the_workers(monkeypatch: pytest.MonkeyPatch) -> None:
    config = AppConfig.model_validate({"backend": {"max_concurrent_requests": 4}})
    monkeypatch.setenv("SILENE_WORKERS", "3")
    assert source_ceiling(config) == {"per_process": 4, "workers": 3, "effective": 12}
    assert source_ceiling(AppConfig.model_validate({"backend": {"type": "mirror"}})) is None


def test_saturated_is_a_kind_of_its_own_with_its_503() -> None:
    assert "saturated" in CONNECTOR_ERROR_KINDS
    assert allowed_codes("saturated") == ("backend_saturated",)
    error = ConnectorError("saturated", "busy")
    assert error.status_code == 503


# ---------------------------------------------------------------------------
# Through a real server
# ---------------------------------------------------------------------------


@contextmanager
def _silene(source: type[Engine], home: Path, **backend: Any) -> Iterator[str]:
    # Decision I-61 (lot L8-q) changed these tests: one address now has a
    # share of 2 calls at once, so the callers are distinct subjects, each
    # named by X-Forwarded-For from the loopback, a declared proxy (the
    # bounds of I-53 under test hold for distinct subjects). A ceiling of 2
    # leaves a share of 1.
    ceiling = int(backend.get("max_concurrent_requests", 5))
    config = published(
        {
            "backend": {"url": source.url, "index": "records", **backend},
            # Far above what these tests send: the quota is not under test.
            "rate_limit": {
                "public_max_requests": 10_000,
                "public_window_seconds": 60,
                "public_max_inflight": min(2, max(1, ceiling - 1)),
            },
            "network": {"trusted_proxies": ["127.0.0.1"]},
        }
    )
    with running_app(config, home) as port:
        yield f"http://127.0.0.1:{port}"


def _call(base: str, n: int, timeout: float = 30.0) -> dict[str, Any]:
    began = time.perf_counter()
    with httpx.Client(base_url=base, timeout=timeout) as client:
        # One subject per caller (decision I-61, see _silene).
        caller = f"198.51.{n // 250}.{n % 250 + 1}"
        response = client.get(
            "/v1/search", params={"q": f"word{n}"}, headers={"X-Forwarded-For": caller}
        )
    body = (
        response.json()
        if response.headers.get("content-type", "").startswith("application/json")
        else {}
    )
    return {
        "status": response.status_code,
        "code": (body.get("error") or {}).get("code") if isinstance(body, dict) else None,
        "retry_after": response.headers.get("retry-after"),
        "seconds": time.perf_counter() - began,
    }


def _at_once(base: str, count: int, first: int = 0) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    lock = threading.Lock()

    def one(n: int) -> None:
        found = _call(base, n)
        with lock:
            results.append(found)

    threads = [threading.Thread(target=one, args=(first + n,)) for n in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    return results


def test_sixteen_callers_never_open_more_searches_than_the_ceiling(tmp_path: Path) -> None:
    ceiling = 3
    with (
        engine(delay=1.5) as source,
        _silene(source, tmp_path / "home", max_concurrent_requests=ceiling) as base,
    ):
        before = searches_so_far(source)
        results = _at_once(base, 16)
        time.sleep(0.2)
        searches = source.searches[before:]
    assert len(results) == 16
    served = [r for r in results if r["status"] == 200]
    saturated = [r for r in results if r["code"] == "backend_saturated"]
    assert served and saturated, results
    assert len(served) + len(saturated) == 16, results
    for refusal in saturated:
        assert refusal["status"] == 503
        assert refusal["retry_after"] == "1"
        # Waited for a place one second at most.
        assert refusal["seconds"] < 3.0, refusal
    # A refused call never reached the source: one search per answer served.
    assert len(searches) == len(served)
    assert peak_at_source(searches) <= ceiling


def test_a_source_that_does_not_abandon_is_left_alone_by_the_breaker(tmp_path: Path) -> None:
    ceiling, threshold, open_seconds, timeout = 2, 2, 3.0, 0.4
    with (
        engine(delay=1.0, abandons=False) as source,
        _silene(
            source,
            tmp_path / "home",
            max_concurrent_requests=ceiling,
            timeout_seconds=timeout,
            circuit_breaker={"failure_threshold": threshold, "open_seconds": open_seconds},
        ) as base,
    ):
        before = searches_so_far(source)
        first = _at_once(base, 8)
        opened = time.perf_counter()
        assert {r["status"] for r in first} == {503}, first
        assert all(r["retry_after"] for r in first)
        # Each search runs its full second at the source, whatever Silene
        # did: never more open at once than the ceiling plus the threshold.
        time.sleep(1.2)
        assert peak_at_source(source.searches[before:]) <= ceiling + threshold
        # Open: nothing reaches the source.
        during = searches_so_far(source)
        while time.perf_counter() - opened < open_seconds - 0.8:
            refused = _call(base, 100)
            assert refused["status"] == 503 and refused["code"] == "backend_unavailable"
            assert int(refused["retry_after"]) >= 1
            time.sleep(0.2)
        assert searches_so_far(source) == during
        # The source recovers (slower than nothing, faster than the time-out).
        source.delay = 0.25
        time.sleep(max(0.0, open_seconds + 0.3 - (time.perf_counter() - opened)))
        trial = _at_once(base, 4, first=200)
        time.sleep(0.3)
        # One trial only reached the source; the others were refused as open.
        assert searches_so_far(source) == during + 1, source.searches[during:]
        assert sorted(r["status"] for r in trial) == [200, 503, 503, 503], trial
        # The trial succeeded: closed again.
        assert _call(base, 300)["status"] == 200


def test_a_slow_call_ends_within_the_deadline_and_the_wait(tmp_path: Path) -> None:
    deadline = 1.0
    with (
        engine(delay=5.0) as source,
        _silene(
            source,
            tmp_path / "home",
            timeout_seconds=15.0,
            retry_deadline_seconds=deadline,
        ) as base,
    ):
        before = searches_so_far(source)
        found = _call(base, 1)
        time.sleep(0.3)
        attempts = source.searches[before:]
    assert found["status"] == 503 and found["retry_after"], found
    # Plus one second for Silene and the wait for a place.
    assert found["seconds"] <= deadline + 1.0 + 1.0, found
    assert len(attempts) == 1


def test_the_readiness_probe_is_not_ready_once_the_breaker_opens(tmp_path: Path) -> None:
    with (
        engine(delay=0.0, status=503) as source,
        _silene(
            source,
            tmp_path / "home",
            max_retries=0,
            circuit_breaker={"failure_threshold": 1, "open_seconds": 60},
        ) as base,
    ):
        assert _call(base, 1)["status"] == 503
        before = searches_so_far(source)
        with httpx.Client(base_url=base, timeout=10) as client:
            ready = client.get("/v1/readyz")
        assert ready.status_code == 503
        assert searches_so_far(source) == before
        # The admin status shows the ceiling beside its effective value
        # and the breaker's state, still without calling the source.
        with httpx.Client(base_url=base, timeout=10) as client:
            status = client.get("/admin/v1/status", headers={"x-api-key": UVICORN_ADMIN_KEY})
        assert status.status_code == 200, status.text
        backend = status.json()["backend"]
        assert backend["concurrency"] == {"per_process": 5, "workers": 1, "effective": 5}
        assert backend["circuit_breaker"] == "open"
        assert searches_so_far(source) == before
    # Written to the log at start (I-53: "écrit au journal au démarrage").
    log = (tmp_path / "home" / "uvicorn.log").read_text(encoding="utf-8", errors="replace")
    assert "source_concurrency_ceiling" in log
