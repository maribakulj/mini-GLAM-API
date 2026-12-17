"""Lot L8-q: each public caller gets its own share of the source (decision I-61).

Spec V1 §9.2 asks for limits "globally and per subject, behind a proxy
too"; I-53 set the global one only, so one caller could fill the ceiling
of calls to the source by itself, and open the breaker with searches
slower than the time-out. Now:

* the subject (``key:<id>``, else ``ip:<address>`` with IPv6 reduced to
  its /64, else ``anonymous``; ``system`` for a call with no public
  caller) is one function, for the quota and the share alike;
* a subject holds at most ``rate_limit.public_max_inflight`` public
  requests at once (2): past it, ``429 concurrency_exceeded`` with
  ``Retry-After: 1``, at once and without touching the source; the place
  is given back once the response is sent;
* a read time-out opens the breaker only when two subjects or more had
  one in the series; a hard failure opens it as before, from anyone;
* Elasticsearch and OpenSearch no longer read ``*`` and ``~`` (prefix,
  fuzziness, proximity): the public query grammar is that of Solr.

The load tests run a real ``uvicorn`` against the stand-in of L8-b;
distinct subjects come from keys or from ``X-Forwarded-For`` sent by a
declared proxy (the loopback).
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.requests import Request

from app.adapters.circuit import CircuitBreaker
from app.adapters.elasticsearch.adapter import ElasticsearchAdapter
from app.adapters.opensearch.adapter import OpenSearchAdapter
from app.auth.dependencies import public_subject
from app.auth.subject import (
    SYSTEM,
    PublicShareMiddleware,
    current_subject,
    request_scope,
    set_public_subject,
)
from app.config.models import AppConfig
from app.connectors.errors import ConnectorError
from app.dependencies import container
from app.metrics import registry
from app.rate_limit.inflight import InflightLimiter
from app.schemas.query import NormalizedQuery
from tests._engine_standin import Engine, engine, peak_at_source, searches_so_far
from tests._publication import authorized, published, suggestion
from tests._uvicorn import UVICORN_ADMIN_KEY, running_app

# ---------------------------------------------------------------------------
# The subject
# ---------------------------------------------------------------------------


def _request(host: str | None) -> Request:
    scope: dict[str, Any] = {
        "type": "http",
        "method": "GET",
        "path": "/v1/search",
        "headers": [],
        "query_string": b"",
        "client": (host, 4321) if host is not None else None,
    }
    return Request(scope)


@pytest.mark.parametrize(
    ("host", "subject"),
    [
        ("198.51.100.7", "ip:198.51.100.7"),
        ("2001:db8:1:2::1", "ip:2001:db8:1:2::/64"),
        ("2001:db8:1:2:ffff:ffff:ffff:ffff", "ip:2001:db8:1:2::/64"),
        ("2001:db8:1:3::1", "ip:2001:db8:1:3::/64"),
        # An IPv4 caller seen through a dual-stack socket is that caller,
        # not the /64 every IPv4 address maps into.
        ("::ffff:198.51.100.7", "ip:198.51.100.7"),
        (None, "anonymous"),
    ],
)
def test_the_subject_of_an_anonymous_caller(host: str | None, subject: str) -> None:
    assert public_subject(_request(host), None) == subject


def test_a_key_is_its_own_subject_from_any_address() -> None:
    identity = SimpleNamespace(key_id="partner")
    assert public_subject(_request("198.51.100.7"), identity) == "key:partner"  # type: ignore[arg-type]
    assert public_subject(_request("2001:db8::1"), identity) == "key:partner"  # type: ignore[arg-type]


def test_a_call_with_no_public_caller_is_system() -> None:
    assert current_subject() == SYSTEM
    with request_scope():
        assert current_subject() == SYSTEM
        set_public_subject("ip:198.51.100.7")
        assert current_subject() == "ip:198.51.100.7"
    assert current_subject() == SYSTEM


def test_a_subject_outside_a_request_scope_is_refused() -> None:
    # A place taken there would never be given back.
    with pytest.raises(RuntimeError):
        set_public_subject("ip:198.51.100.7")


# ---------------------------------------------------------------------------
# The share
# ---------------------------------------------------------------------------


def test_the_share_of_a_subject() -> None:
    limiter = InflightLimiter(2)
    assert limiter.acquire("ip:a") and limiter.acquire("ip:a")
    assert not limiter.acquire("ip:a")
    # Another subject has its own share.
    assert limiter.acquire("ip:b")
    limiter.release("ip:a")
    assert limiter.acquire("ip:a")
    for subject in ("ip:a", "ip:a", "ip:b"):
        limiter.release(subject)
    # No entry is kept at zero (a stream of addresses cannot grow it).
    assert limiter.held() == {}
    limiter.release("ip:c")
    assert limiter.held() == {}
    # The configuration of the request may say otherwise.
    assert limiter.acquire("ip:a", 1) and not limiter.acquire("ip:a", 1)


def test_the_share_holds_under_threads() -> None:
    limiter = InflightLimiter(3)
    taken: list[bool] = []
    lock = threading.Lock()
    barrier = threading.Barrier(16)

    def one() -> None:
        barrier.wait()
        got = limiter.acquire("ip:a")
        with lock:
            taken.append(got)

    threads = [threading.Thread(target=one) for _ in range(16)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert taken.count(True) == 3
    assert limiter.held() == {"ip:a": 3}


class _Sends:
    def __init__(self, limiter: InflightLimiter) -> None:
        self.limiter = limiter
        self.held_while_sending: list[dict[str, int]] = []

    async def __call__(self, message: Any) -> None:
        self.held_while_sending.append(self.limiter.held())


def test_the_place_is_given_back_once_a_streamed_body_is_sent() -> None:
    limiter = InflightLimiter(2)

    async def streaming(scope: Any, receive: Any, send: Any) -> None:
        cell = set_public_subject("ip:a")
        assert limiter.acquire("ip:a")
        cell.place = "ip:a"
        await send({"type": "http.response.start", "status": 200, "headers": []})
        for chunk in (b"<a>", b"<b>", b"<c>"):
            await send({"type": "http.response.body", "body": chunk, "more_body": True})
        await send({"type": "http.response.body", "body": b"", "more_body": False})

    async def receive() -> Any:
        return {"type": "http.request", "body": b"", "more_body": False}

    sends = _Sends(limiter)
    middleware = PublicShareMiddleware(streaming, lambda: limiter)
    asyncio.run(middleware({"type": "http"}, receive, sends))
    # Held while every part of the body went out, the last one included.
    assert sends.held_while_sending == [{"ip:a": 1}] * 5
    assert limiter.held() == {}


def test_the_place_is_given_back_after_an_error() -> None:
    limiter = InflightLimiter(2)

    async def failing(scope: Any, receive: Any, send: Any) -> None:
        cell = set_public_subject("ip:a")
        assert limiter.acquire("ip:a")
        cell.place = "ip:a"
        raise RuntimeError("boom")

    async def receive() -> Any:
        return {"type": "http.request"}

    middleware = PublicShareMiddleware(failing, lambda: limiter)
    with pytest.raises(RuntimeError):
        asyncio.run(middleware({"type": "http"}, receive, _Sends(limiter)))
    assert limiter.held() == {}


def _counter(name: str) -> float:
    value = registry.get_sample_value(name)
    return float(value or 0.0)


def _share_full(subject: str = "ip:testclient") -> None:
    for _ in range(container.config.rate_limit.public_max_inflight):
        assert container.public_inflight.acquire(subject)


def test_past_its_share_a_subject_is_refused_at_once(client: TestClient) -> None:
    _share_full()
    seen = len(container.adapter.scopes)  # type: ignore[attr-defined]
    before = _counter("silene_public_concurrency_refusals_total")
    refused = client.get("/v1/search", params={"q": "x"})
    assert refused.status_code == 429, refused.text
    assert refused.json()["error"]["code"] == "concurrency_exceeded"
    assert refused.headers["retry-after"] == "1"
    # Without touching the source, and counted (no subject label).
    assert len(container.adapter.scopes) == seen  # type: ignore[attr-defined]
    assert _counter("silene_public_concurrency_refusals_total") == before + 1
    metrics = client.get("/metrics", headers={"x-api-key": container.api_keys.default_admin_key})
    assert "silene_public_concurrency_refusals_total" in metrics.text
    assert "ip:testclient" not in metrics.text
    # A refusal still counts for the quota (taken after it).
    assert len(container.rate_limiter.buckets["ip:testclient"]) == 1  # type: ignore[attr-defined]
    # The refused request held no place of its own.
    assert container.public_inflight.held() == {"ip:testclient": 2}


def test_the_quota_comes_first(client: TestClient) -> None:
    from app.rate_limit.limiter import InMemoryRateLimiter

    container.rate_limiter = InMemoryRateLimiter(max_requests=1, window_seconds=60)
    _share_full()
    assert client.get("/v1/search", params={"q": "x"}).json()["error"]["code"] == (
        "concurrency_exceeded"
    )
    assert client.get("/v1/search", params={"q": "x"}).json()["error"]["code"] == ("quota_exceeded")


@pytest.mark.parametrize(
    "path",
    [
        "/v1/search?q=x",
        "/v1/records/1",
        "/v1/facets?facet=type",
        "/v1/suggest?prefix=Te",
        "/v1/collections",
        "/v1/schema",
        "/v1/auth/whoami",
        "/v1/openapi.json",
    ],
)
def test_every_gated_public_route_takes_and_gives_back_a_place(
    client: TestClient, path: str
) -> None:
    taken = client.get(path)
    assert taken.status_code < 500, taken.text
    assert container.public_inflight.held() == {}
    _share_full()
    refused = client.get(path)
    if path == "/v1/openapi.json":
        # Past its share, the caller gets the generic document (as for
        # any refusal of the gate there).
        assert refused.status_code == 200
    else:
        assert refused.status_code == 429, (path, refused.text)
        assert refused.json()["error"]["code"] == "concurrency_exceeded"


def test_the_place_is_given_back_after_an_oai_answer_and_an_error(client: TestClient) -> None:
    config = container.config
    config.oai.enabled = True
    config.oai.datestamp_field = "modified"
    config.publication.anonymous_capabilities = ["search", "oai"]
    answer = client.get("/v1/oai", params={"verb": "Identify"})
    assert answer.status_code == 200, answer.text
    assert answer.headers["content-type"].startswith("text/xml")
    assert container.public_inflight.held() == {}
    bad = client.get("/v1/oai", params={"verb": "Nothing"})
    assert bad.status_code == 200 and "badVerb" in bad.text
    refused = client.get("/v1/search", params={"page": "-1"})
    assert refused.status_code == 400
    assert container.public_inflight.held() == {}


def test_probes_and_the_console_take_no_place(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    _share_full()
    assert client.get("/v1/livez").status_code == 200
    assert client.get("/v1/readyz").status_code in {200, 503}
    assert client.get("/admin/v1/config", headers=admin_headers).status_code == 200
    assert container.public_inflight.held() == {"ip:testclient": 2}


def test_whoami_names_the_subject_of_the_share(client: TestClient) -> None:
    assert client.get("/v1/auth/whoami").json()["subject"] == "ip:testclient"


# ---------------------------------------------------------------------------
# The configuration
# ---------------------------------------------------------------------------


def test_the_share_default_and_its_bounds() -> None:
    assert AppConfig().rate_limit.public_max_inflight == 2
    for value in (0, 21):
        with pytest.raises(ValidationError):
            AppConfig.model_validate({"rate_limit": {"public_max_inflight": value}})
    assert (
        AppConfig.model_validate(
            {"rate_limit": {"public_max_inflight": 4}}
        ).rate_limit.public_max_inflight
        == 4
    )


def test_the_share_leaves_a_place_to_the_others_in_direct_mode() -> None:
    def direct(share: int, ceiling: int) -> AppConfig:
        return AppConfig.model_validate(
            {
                "backend": {"type": "elasticsearch", "max_concurrent_requests": ceiling},
                "rate_limit": {"public_max_inflight": share},
            }
        )

    with pytest.raises(ValidationError, match="public_max_inflight"):
        direct(5, 5)
    with pytest.raises(ValidationError, match="public_max_inflight"):
        direct(3, 3)
    assert direct(4, 5).rate_limit.public_max_inflight == 4
    # A ceiling of one: a share of one is all there is.
    assert direct(1, 1).rate_limit.public_max_inflight == 1
    with pytest.raises(ValidationError):
        direct(2, 1)
    # The store Silene owns has no ceiling of calls to a source.
    mirror = AppConfig.model_validate(
        {"backend": {"type": "mirror"}, "rate_limit": {"public_max_inflight": 20}}
    )
    assert mirror.rate_limit.public_max_inflight == 20


# ---------------------------------------------------------------------------
# The breaker, on a simulated clock
# ---------------------------------------------------------------------------


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_time_outs_of_one_subject_never_open_the_breaker() -> None:
    breaker = CircuitBreaker(failure_threshold=3, open_seconds=30, clock=_Clock())
    for _ in range(20):
        breaker.record(breaker.admit(), "timeout", "ip:a")
    assert breaker.state == "closed"
    # A neutral outcome neither counts nor starts the series again.
    breaker.record(breaker.admit(), "neutral", "ip:b")
    assert breaker.state == "closed"


def test_time_outs_of_two_subjects_open_it_at_the_threshold() -> None:
    breaker = CircuitBreaker(failure_threshold=3, open_seconds=30, clock=_Clock())
    breaker.record(breaker.admit(), "timeout", "ip:a")
    breaker.record(breaker.admit(), "timeout", "ip:b")
    assert breaker.state == "closed"  # two subjects, under the threshold
    breaker.record(breaker.admit(), "timeout", "ip:a")
    assert breaker.state == "open"


def test_a_second_subject_opens_a_long_series_of_one() -> None:
    breaker = CircuitBreaker(failure_threshold=3, open_seconds=30, clock=_Clock())
    for _ in range(5):
        breaker.record(breaker.admit(), "timeout", "ip:a")
    assert breaker.state == "closed"
    breaker.record(breaker.admit(), "timeout", SYSTEM)
    assert breaker.state == "open"


def test_a_hard_failure_in_the_series_opens_it_from_one_subject() -> None:
    breaker = CircuitBreaker(failure_threshold=3, open_seconds=30, clock=_Clock())
    for _ in range(3):
        breaker.record(breaker.admit(), "failure", "ip:a")
    assert breaker.state == "open"
    other = CircuitBreaker(failure_threshold=3, open_seconds=30, clock=_Clock())
    other.record(other.admit(), "timeout", "ip:a")
    other.record(other.admit(), "failure", "ip:a")
    assert other.state == "closed"
    other.record(other.admit(), "timeout", "ip:a")
    assert other.state == "open"


def test_a_success_starts_everything_again() -> None:
    breaker = CircuitBreaker(failure_threshold=3, open_seconds=30, clock=_Clock())
    breaker.record(breaker.admit(), "failure", "ip:a")
    breaker.record(breaker.admit(), "timeout", "ip:b")
    breaker.record(breaker.admit(), "success", "ip:c")
    # The hard failure and the subjects went with the count.
    breaker.record(breaker.admit(), "timeout", "ip:a")
    breaker.record(breaker.admit(), "timeout", "ip:a")
    breaker.record(breaker.admit(), "timeout", "ip:a")
    assert breaker.state == "closed"
    breaker.record(breaker.admit(), "timeout", "ip:b")
    assert breaker.state == "open"


@pytest.mark.parametrize("outcome", ["failure", "timeout"])
def test_a_trial_reopens_on_any_failure_of_any_subject(outcome: str) -> None:
    clock = _Clock()
    breaker = CircuitBreaker(failure_threshold=1, open_seconds=5, clock=clock)
    breaker.record(breaker.admit(), "failure", "ip:a")
    assert breaker.state == "open"
    clock.now += 5
    trial = breaker.admit()
    assert trial.trial
    breaker.record(trial, outcome, "ip:z")  # type: ignore[arg-type]
    assert breaker.state == "open"
    clock.now += 5
    trial = breaker.admit()
    breaker.record(trial, "success", "ip:z")
    assert breaker.state == "closed"


class _Transport(httpx.BaseTransport):
    def __init__(self, error: BaseException | None) -> None:
        self.error = error

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if self.error is not None:
            raise self.error
        return httpx.Response(200, json={"hits": {"total": {"value": 0}, "hits": []}})


@pytest.mark.parametrize(
    ("error", "outcome"),
    [
        (httpx.ReadTimeout("slow"), "timeout"),
        (httpx.WriteTimeout("slow"), "timeout"),
        (httpx.ConnectError("refused"), "failure"),
        (httpx.ConnectTimeout("refused"), "failure"),
        (None, "success"),
    ],
)
def test_the_adapter_tells_the_breaker_the_outcome_and_its_subject(
    error: BaseException | None, outcome: str
) -> None:
    adapter = ElasticsearchAdapter(
        "http://es.local",
        "records",
        client=httpx.Client(transport=_Transport(error)),
        max_retries=0,
        retry_backoff_seconds=0.0,
    )
    told: list[tuple[str, str]] = []
    record = adapter.breaker.record

    def spy(ticket: Any, found: Any, subject: str) -> None:
        told.append((found, subject))
        record(ticket, found, subject)

    adapter.breaker.record = spy  # type: ignore[method-assign]
    with request_scope():
        set_public_subject("ip:198.51.100.7")
        try:
            adapter.search(authorized(NormalizedQuery(q="x")))
        except ConnectorError as exc:
            assert exc.kind == "unavailable"
            # Carried for the breaker, never sent: not in the details.
            assert exc.timed_out is (outcome == "timeout")
            assert "timed_out" not in exc.details
    assert told == [(outcome, "ip:198.51.100.7")]
    if error is None:
        # Outside a public request: the call is made for the system.
        adapter.search(authorized(NormalizedQuery(q="x")))
        assert told[-1] == ("success", SYSTEM)


# ---------------------------------------------------------------------------
# 7. The cost of a query: no prefix, fuzziness nor proximity on ES and OS
# ---------------------------------------------------------------------------

FLAGS = "AND|OR|NOT|PHRASE|PRECEDENCE|WHITESPACE|ESCAPE"


@pytest.mark.parametrize("adapter_class", [ElasticsearchAdapter, OpenSearchAdapter])
@pytest.mark.parametrize("q", ["mot~2", "a*", '"a b"~10', "atlas"])
def test_the_query_is_read_without_costly_operators(
    adapter_class: type[ElasticsearchAdapter], q: str
) -> None:
    adapter = adapter_class("http://es.local", "records")
    body = adapter.translate_query(authorized(NormalizedQuery(q=q)))
    sqs = body["query"]["bool"]["must"][0]["simple_query_string"]
    assert sqs["query"] == q
    assert sqs["flags"] == FLAGS
    for costly in ("PREFIX", "FUZZY", "NEAR", "SLOP", "ALL"):
        assert costly not in sqs["flags"].split("|")


def test_suggestions_are_unchanged() -> None:
    adapter = ElasticsearchAdapter("http://es.local", "records")
    sent: list[dict[str, Any]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        import json

        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"hits": {"total": {"value": 0}, "hits": []}})

    adapter.client = httpx.Client(transport=httpx.MockTransport(answer))
    adapter.suggest(suggestion("At"))
    (must,) = sent[0]["query"]["bool"]["must"]
    assert list(must) == ["match_phrase_prefix"]


# ---------------------------------------------------------------------------
# The error, in the catalogues and the contract
# ---------------------------------------------------------------------------


def test_concurrency_exceeded_is_in_every_catalogue(client: TestClient) -> None:
    from app.admin_ui.messages import errors as messages

    root = Path(__file__).resolve().parents[2]
    for lang in ("en", "fr"):
        catalogue = getattr(messages, lang.upper())
        assert "errors.concurrency_exceeded" in catalogue
        guide = (root / "docs" / "guide" / lang / "errors.md").read_text(encoding="utf-8")
        assert "`concurrency_exceeded`" in guide
    document = client.get("/v1/openapi.json").json()
    search = document["paths"]["/v1/search"]["get"]["responses"]
    assert "429" in search
    assert "concurrency_exceeded" in search["429"]["description"]
    assert "quota_exceeded" in search["429"]["description"]
    assert "Retry-After" in search["429"]["headers"]


# ---------------------------------------------------------------------------
# Through a real server
# ---------------------------------------------------------------------------


@contextmanager
def _silene(
    source: type[Engine], home: Path, *, trusted: bool = True, quota: int = 10_000, **backend: Any
) -> Iterator[str]:
    config = published(
        {
            "backend": {"url": source.url, "index": "records", **backend},
            "rate_limit": {"public_max_requests": quota, "public_window_seconds": 60},
            # The loopback is the declared proxy: X-Forwarded-For names the caller.
            "network": {"trusted_proxies": ["127.0.0.1"] if trusted else []},
        }
    )
    with running_app(config, home) as port:
        yield f"http://127.0.0.1:{port}"


def _call(
    base: str, q: str, *, caller: str | None = None, key: str | None = None
) -> dict[str, Any]:
    headers: dict[str, str] = {}
    if caller is not None:
        headers["X-Forwarded-For"] = caller
    if key is not None:
        headers["x-api-key"] = key
    with httpx.Client(base_url=base, timeout=30, trust_env=False) as client:
        response = client.get("/v1/search", params={"q": q}, headers=headers)
    body = (
        response.json()
        if response.headers.get("content-type", "").startswith("application/json")
        else {}
    )
    return {
        "status": response.status_code,
        "code": (body.get("error") or {}).get("code"),
        "retry_after": response.headers.get("retry-after"),
    }


def _together(calls: list[dict[str, Any]], base: str) -> list[dict[str, Any]]:
    """``calls`` (keyword arguments of :func:`_call`) at once; results in order."""
    results: list[dict[str, Any]] = [{} for _ in calls]
    barrier = threading.Barrier(len(calls))

    def one(n: int) -> None:
        barrier.wait()
        results[n] = _call(base, **calls[n])

    threads = [threading.Thread(target=one, args=(n,)) for n in range(len(calls))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    return results


def _breaker(base: str) -> str:
    with httpx.Client(base_url=base, timeout=10, trust_env=False) as client:
        status = client.get("/admin/v1/status", headers={"x-api-key": UVICORN_ADMIN_KEY})
    assert status.status_code == 200, status.text
    return str(status.json()["backend"]["circuit_breaker"])


def _while_held(base: str, held: list[dict[str, Any]], then: dict[str, Any]) -> dict[str, Any]:
    """``then`` called while ``held`` are at the source (slow word ``held``)."""
    results: list[dict[str, Any]] = []
    threads = [
        threading.Thread(target=lambda c=call: results.append(_call(base, **c))) for call in held
    ]
    for thread in threads:
        thread.start()
    time.sleep(0.6)
    found = _call(base, **then)
    for thread in threads:
        thread.join(30)
    assert all(r["status"] == 200 for r in results), results
    return found


def test_one_subject_holds_two_places_and_the_others_are_served(tmp_path: Path) -> None:
    with engine(delay=0.0) as source, _silene(source, tmp_path / "home") as base:
        source.slow = {"held": 1.5}
        before = searches_so_far(source)
        calls = [{"q": "held", "caller": "198.51.100.7"} for _ in range(6)]
        results: list[dict[str, Any]] = []
        worker = threading.Thread(target=lambda: results.extend(_together(calls, base)))
        worker.start()
        time.sleep(0.6)
        other = _call(base, "quick", caller="203.0.113.9")
        worker.join(60)
        searches = source.searches[before:]
    assert other["status"] == 200, other
    served = [r for r in results if r["status"] == 200]
    refused = [r for r in results if r["status"] == 429]
    assert len(served) == 2, results
    assert len(refused) == 4, results
    for refusal in refused:
        assert refusal["code"] == "concurrency_exceeded"
        assert refusal["retry_after"] == "1"
    # The refused never reached the source; the other subject did.
    assert len(searches) == 3
    assert peak_at_source([s for s in searches if s["ms"] > 1000]) <= 2


def test_time_outs_of_one_subject_leave_the_breaker_closed(tmp_path: Path) -> None:
    with (
        engine(delay=0.0) as source,
        _silene(
            source,
            tmp_path / "home",
            timeout_seconds=0.3,
            circuit_breaker={"failure_threshold": 2, "open_seconds": 30},
        ) as base,
    ):
        source.slow = {"costly": 1.0}
        for _ in range(5):
            slow = _call(base, "costly", caller="198.51.100.7")
            assert slow["status"] == 503 and slow["code"] == "backend_unavailable", slow
        assert _breaker(base) == "closed"
        assert _call(base, "quick", caller="203.0.113.9")["status"] == 200


def test_time_outs_of_two_subjects_open_the_breaker(tmp_path: Path) -> None:
    with (
        engine(delay=0.0) as source,
        _silene(
            source,
            tmp_path / "home",
            timeout_seconds=0.3,
            circuit_breaker={"failure_threshold": 2, "open_seconds": 30},
        ) as base,
    ):
        source.slow = {"costly": 1.0}
        # No call in between: the admin status reads the source, and an
        # answer would start the series again.
        assert _call(base, "costly", caller="198.51.100.7")["status"] == 503
        assert _call(base, "costly", caller="203.0.113.9")["status"] == 503
        assert _breaker(base) == "open"
        before = searches_so_far(source)
        refused = _call(base, "quick", caller="192.0.2.1")
        assert refused["status"] == 503 and refused["retry_after"], refused
        assert searches_so_far(source) == before


def test_refused_connections_of_one_subject_open_the_breaker(tmp_path: Path) -> None:
    from tests._uvicorn import free_port

    closed = type("Closed", (), {"url": f"http://127.0.0.1:{free_port()}"})
    with _silene(
        closed,  # type: ignore[arg-type]
        tmp_path / "home",
        max_retries=0,
        circuit_breaker={"failure_threshold": 2, "open_seconds": 30},
    ) as base:
        for _ in range(2):
            assert _call(base, "x", caller="198.51.100.7")["status"] == 503
        assert _breaker(base) == "open"


def test_a_slash_64_is_one_subject_for_the_share_and_the_quota(tmp_path: Path) -> None:
    with engine(delay=0.0) as source, _silene(source, tmp_path / "home", quota=4) as base:
        source.slow = {"held": 1.5}
        found = _while_held(
            base,
            [
                {"q": "held", "caller": "2001:db8:1:2::1"},
                {"q": "held", "caller": "2001:db8:1:2::2"},
            ],
            {"q": "quick", "caller": "2001:db8:1:2::3"},
        )
        assert found["status"] == 429 and found["code"] == "concurrency_exceeded", found
        # Another /64 is another subject.
        assert _call(base, "quick", caller="2001:db8:1:3::1")["status"] == 200
        # Two served and one refused from the /64 so far: one more fits the quota.
        assert _call(base, "quick", caller="2001:db8:1:2::4")["status"] == 200
        over = _call(base, "quick", caller="2001:db8:1:2::5")
        assert over["status"] == 429 and over["code"] == "quota_exceeded", over


def test_one_key_is_one_subject_from_two_addresses(tmp_path: Path) -> None:
    with engine(delay=0.0) as source, _silene(source, tmp_path / "home") as base:
        with httpx.Client(base_url=base, timeout=10, trust_env=False) as client:
            created = client.post(
                "/admin/v1/keys",
                json={"key_id": "partner"},
                headers={"x-api-key": UVICORN_ADMIN_KEY},
            )
        assert created.status_code == 201, created.text
        key = str(created.json()["key"])
        source.slow = {"held": 1.5}
        found = _while_held(
            base,
            [
                {"q": "held", "caller": "198.51.100.7", "key": key},
                {"q": "held", "caller": "203.0.113.9", "key": key},
            ],
            {"q": "quick", "caller": "192.0.2.1", "key": key},
        )
        assert found["status"] == 429 and found["code"] == "concurrency_exceeded", found
        # Without the key, that address is a subject of its own.
        assert _call(base, "quick", caller="192.0.2.1")["status"] == 200


def test_a_forwarded_address_from_an_undeclared_peer_is_ignored(tmp_path: Path) -> None:
    with engine(delay=0.0) as source, _silene(source, tmp_path / "home", trusted=False) as base:
        source.slow = {"held": 1.5}
        found = _while_held(
            base,
            [{"q": "held", "caller": "198.51.100.7"}, {"q": "held", "caller": "203.0.113.9"}],
            {"q": "quick", "caller": "192.0.2.1"},
        )
        # All three are the loopback: its share is full.
        assert found["status"] == 429 and found["code"] == "concurrency_exceeded", found
