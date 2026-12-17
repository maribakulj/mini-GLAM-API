"""The second review of lot L8 (621cef4..400b614): findings F3 to F11.

Findings F1 and F2 are settled by decisions I-60 and I-61 (lots L8-p,
L8-q). Each test below failed before its fix.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from app.adapters import http_engine
from app.adapters.elasticsearch.adapter import ElasticsearchAdapter
from app.adapters.factory import build_adapter
from app.config.models import AppConfig
from app.connectors.errors import ConnectorError
from app.dependencies import container
from app.errors import AppError
from app.metrics import registry
from app.schemas.query import NormalizedQuery
from tests._publication import authorized, published

# ---------------------------------------------------------------------------
# F3. Only the live adapter publishes the gauges; previews of the live
# source share its ceiling.
# ---------------------------------------------------------------------------

LIVE_URL = "http://es.live.internal:9200"


def _gauge(name: str) -> float:
    return float(registry.get_sample_value(name) or 0.0)


def _config(url: str = LIVE_URL, **backend: Any) -> AppConfig:
    return published({"backend": {"type": "elasticsearch", "url": url, **backend}})


@pytest.fixture()
def live() -> Iterator[http_engine.HttpEngineAdapter]:
    adapter = build_adapter(_config())
    assert isinstance(adapter, http_engine.HttpEngineAdapter)
    adapter.go_live()
    previous = container.adapter
    container.adapter = adapter
    try:
        yield adapter
    finally:
        container.adapter = previous
        adapter.client.close()


def _open(adapter: http_engine.HttpEngineAdapter) -> None:
    for _ in range(adapter.breaker.failure_threshold):
        adapter.breaker.record(adapter.breaker.admit(), "failure", "system")
    assert adapter.breaker.state == "open"


def test_a_probe_adapter_never_touches_the_gauges(live: http_engine.HttpEngineAdapter) -> None:
    _open(live)
    assert _gauge("silene_backend_circuit_open") == 1.0
    probe = build_adapter(_config("http://candidate.internal:9200"))
    assert isinstance(probe, http_engine.HttpEngineAdapter)
    # Built: the live breaker is still open, and the gauge says so.
    assert _gauge("silene_backend_circuit_open") == 1.0
    _open(probe)
    probe.breaker.record(probe.breaker.admit(), "success", "system")
    assert _gauge("silene_backend_circuit_open") == 1.0
    seen: list[float] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(_gauge("silene_backend_inflight"))
        return httpx.Response(200, json={"hits": {"total": {"value": 0}, "hits": []}})

    other = build_adapter(_config("http://candidate.internal:9200"))
    assert isinstance(other, ElasticsearchAdapter)
    other.client = httpx.Client(transport=httpx.MockTransport(answer))
    before = _gauge("silene_backend_inflight")
    other.search(authorized(NormalizedQuery(q="x")))
    assert seen == [before]
    probe.client.close()


def test_the_live_adapter_publishes_the_gauges(live: http_engine.HttpEngineAdapter) -> None:
    assert _gauge("silene_backend_circuit_open") == 0.0
    _open(live)
    assert _gauge("silene_backend_circuit_open") == 1.0
    seen: list[float] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(_gauge("silene_backend_inflight"))
        return httpx.Response(200, json={"hits": {"total": {"value": 0}, "hits": []}})

    fresh = build_adapter(_config())
    assert isinstance(fresh, ElasticsearchAdapter)
    fresh.go_live()
    # A new live adapter (a new revision): its breaker closed, and said so.
    assert _gauge("silene_backend_circuit_open") == 0.0
    fresh.client = httpx.Client(transport=httpx.MockTransport(answer))
    before = _gauge("silene_backend_inflight")
    fresh.search(authorized(NormalizedQuery(q="x")))
    assert seen == [before + 1]


def _exhaust(adapter: http_engine.HttpEngineAdapter) -> int:
    taken = 0
    while adapter._places.acquire(blocking=False):
        taken += 1
    return taken


def _give_back(adapter: http_engine.HttpEngineAdapter, taken: int) -> None:
    for _ in range(taken):
        adapter._places.release()


def test_a_preview_of_the_live_source_shares_its_ceiling(
    live: http_engine.HttpEngineAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.adapters.source_load import with_live_ceiling

    monkeypatch.setattr(http_engine, "SLOT_WAIT_SECONDS", 0.05)
    calls: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, json={"hits": {"total": {"value": 0}, "hits": []}})

    preview = with_live_ceiling(build_adapter(_config(index="other")))
    assert isinstance(preview, ElasticsearchAdapter)
    preview.client = httpx.Client(transport=httpx.MockTransport(answer))
    taken = _exhaust(live)
    try:
        with pytest.raises(ConnectorError) as refused:
            preview.search(authorized(NormalizedQuery(q="x")))
        assert refused.value.code == "backend_saturated"
        assert calls == []
    finally:
        _give_back(live, taken)
    preview.search(authorized(NormalizedQuery(q="x")))
    assert len(calls) == 1
    # A candidate on another server keeps its own ceiling.
    candidate = with_live_ceiling(build_adapter(_config("http://candidate.internal:9200")))
    assert isinstance(candidate, http_engine.HttpEngineAdapter)
    assert candidate._places is not live._places


def test_each_preview_of_the_console_goes_through_the_live_ceiling(
    live: http_engine.HttpEngineAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.adapters import factory
    from app.admin_ui import capability_check, setup_service
    from app.admin_ui.setup_service import SetupDraft
    from app.publication import level_check

    # conftest stands a permissive adapter in for the publication check.
    monkeypatch.setattr(capability_check, "build_adapter", factory.build_adapter)
    built: list[http_engine.HttpEngineAdapter] = []
    real = http_engine.HttpEngineAdapter.__init__

    def spy(self: http_engine.HttpEngineAdapter, *args: Any, **kwargs: Any) -> None:
        real(self, *args, **kwargs)
        built.append(self)

    monkeypatch.setattr(http_engine.HttpEngineAdapter, "__init__", spy)
    monkeypatch.setattr(http_engine, "SLOT_WAIT_SECONDS", 0.01)
    taken = _exhaust(live)
    try:
        # The source is full: what each preview says is not the point here.
        with contextlib.suppress(AppError):
            capability_check.check_before_publish(_config())
        with contextlib.suppress(AppError):
            level_check.assess_with_new_adapter(_config())
        draft = SetupDraft(
            backend={"type": "elasticsearch", "url": LIVE_URL, "auth": {"mode": "none"}},
            source={"index": "records"},
        )
        setup_service.build_probe_adapter(draft, container.config_manager.config)
        setup_service.build_candidate_adapter(_config(), container.config_manager.config)
    finally:
        _give_back(live, taken)
    assert len(built) == 4
    assert all(adapter._places is live._places for adapter in built)


def test_the_container_makes_its_adapter_the_live_one() -> None:
    from app import dependencies

    state = dependencies._build_state(container.config_manager, config=_config())
    assert isinstance(state.adapter, http_engine.HttpEngineAdapter)
    assert state.adapter.live is True
    state.adapter.client.close()
    # Every other adapter is a probe until then.
    probe = build_adapter(_config())
    assert isinstance(probe, http_engine.HttpEngineAdapter)
    assert probe.live is False
    probe.client.close()


# ---------------------------------------------------------------------------
# F4. A spent deadline is an explicit "unavailable", never a negative
# time-out handed to the socket (a 500).
# ---------------------------------------------------------------------------


class _Calls(httpx.BaseTransport):
    def __init__(self) -> None:
        self.timeouts: list[dict[str, Any]] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.timeouts.append(dict(request.extensions.get("timeout") or {}))
        return httpx.Response(200, json={"hits": {"total": {"value": 0}, "hits": []}})


def test_an_attempt_never_gets_a_negative_time_out(monkeypatch: pytest.MonkeyPatch) -> None:
    transport = _Calls()
    adapter = ElasticsearchAdapter(
        "http://es.local",
        "records",
        client=httpx.Client(transport=transport),
        retry_deadline_seconds=1.0,
    )
    # The deadline is spent between its computation and the first attempt
    # (a slow wait for a place, a pause of the process).
    ticks = iter([1000.0])
    monkeypatch.setattr(http_engine.time, "monotonic", lambda: next(ticks, 2000.0))
    with pytest.raises(ConnectorError) as spent:
        adapter._request_with_retries("POST", "http://es.local/records/_search", json={})
    assert spent.value.kind == "unavailable"
    assert spent.value.status_code == 503
    assert transport.timeouts == []


def test_each_time_out_handed_to_an_attempt_is_positive(monkeypatch: pytest.MonkeyPatch) -> None:
    transport = _Calls()
    adapter = ElasticsearchAdapter(
        "http://es.local",
        "records",
        client=httpx.Client(transport=transport),
        retry_deadline_seconds=1.0,
    )
    adapter._request_with_retries("POST", "http://es.local/records/_search", json={})
    (timeout,) = transport.timeouts
    assert all(value is not None and 0 < value <= 1.0 for value in timeout.values()), timeout


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("timeout_seconds", 0),
        ("timeout_seconds", -1),
        ("retry_deadline_seconds", 0),
        ("retry_deadline_seconds", -5),
        ("max_retries", -1),
        ("retry_backoff_seconds", -0.1),
        ("retry_backoff_cap_seconds", -1),
    ],
)
def test_the_time_settings_of_the_source_are_bounded(field: str, value: float) -> None:
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match=field):
        AppConfig.model_validate({"backend": {field: value}})


# ---------------------------------------------------------------------------
# F5. ``--enforce`` judges 300 warm requests a kind at least, at the rate
# of the spec at least.
# ---------------------------------------------------------------------------


def test_a_low_rate_no_longer_lowers_the_sample_of_a_verdict() -> None:
    from app.perf import bench
    from tests.security.test_v1_l8a_perf import _phase, _report

    # At 1 request/s, a minute was 60 a kind: a p95 of 60 passed.
    report = _report()
    report["environment"]["rate_per_second"] = 1.0
    report["warm"]["simple"] = _phase(60, 0, 90.0)
    report["warm"]["faceted"] = _phase(60, 0, 200.0)
    found = bench.assess(report)
    assert found["scale"]["required_per_kind"] == 300
    assert found["scale"]["ok"] is False
    assert found["met"] is False


def test_enforce_is_refused_below_the_rate_of_the_spec(tmp_path: Any) -> None:
    from app.perf.__main__ import main

    with pytest.raises(SystemExit) as refused:
        main(
            [
                "--rate", "4.9", "--enforce", "--records", "20", "--duration", "0.2",
                "--cold-requests", "1", "--home", str(tmp_path / "home"),
                "--out", str(tmp_path / "out"),
            ]
        )  # fmt: skip
    assert refused.value.code == 2


def test_both_performance_jobs_meet_the_floor() -> None:
    import itertools
    import shlex
    from pathlib import Path

    import yaml

    from app.perf import bench

    root = Path(__file__).resolve().parents[2]
    workflow = yaml.safe_load((root / ".github/workflows/perf.yml").read_text(encoding="utf-8"))
    for name in ("gate", "nightly"):
        (step,) = [s for s in workflow["jobs"][name]["steps"] if "app.perf" in s.get("run", "")]
        words = shlex.split(step["run"].replace("\\\n", " "))
        options = dict(itertools.pairwise(words))
        rate = float(options["--rate"])
        duration = options["--duration"]
        if duration.startswith("$"):
            duration = step["env"]["DURATION"].split("'")[1]
        assert "--enforce" in words
        assert rate >= bench.SPEC_RATE_PER_SECOND, name
        # Half of the warm requests are of each kind.
        assert rate * float(duration) / 2 >= bench.MIN_WARM_PER_KIND, name


# ---------------------------------------------------------------------------
# F7. Only the slash redirect Starlette builds on the ``Host`` header is
# moved onto the declared address; nginx passes the port on and its plain
# HTTP redirect names the declared origin.
# ---------------------------------------------------------------------------

ON_A_PORT = "https://silene.test:8443"


def _relinking_app() -> Any:
    from fastapi import FastAPI
    from fastapi.responses import RedirectResponse
    from fastapi.testclient import TestClient

    from app.config.models import NetworkConfig
    from app.network.middleware import EdgeMiddleware

    network = NetworkConfig(public_base_url=ON_A_PORT, trusted_proxies=["127.0.0.1"])
    app = FastAPI()

    @app.get("/search")
    def search() -> dict[str, str]:
        return {}

    @app.get("/folder/")
    def folder() -> dict[str, str]:
        return {}

    @app.get("/manifest")
    def manifest() -> RedirectResponse:
        # A IIIF manifest kept on the same host name as Silene, as a
        # record's ``links.iiif_manifest`` may name it.
        return RedirectResponse("https://silene.test/iiif/1/manifest", status_code=302)

    @app.get("/same-place")
    def same_place() -> RedirectResponse:
        # A handler's own 307 towards a URL built on the Host, but not the
        # slash redirect: not Silene's to move.
        return RedirectResponse("https://silene.test/elsewhere/", status_code=307)

    app.add_middleware(EdgeMiddleware, network_config=lambda: network)
    return TestClient(app, client=("127.0.0.1", 1234))


PROXIED = {"host": "silene.test", "x-forwarded-proto": "https"}


def test_the_slash_redirect_reaches_the_declared_port() -> None:
    client = _relinking_app()
    moved = client.get("/search/?q=a&b=c", headers=PROXIED, follow_redirects=False)
    assert moved.status_code == 307
    assert moved.headers["location"] == f"{ON_A_PORT}/search?q=a&b=c"
    added = client.get("/folder?x=1", headers=PROXIED, follow_redirects=False)
    assert added.status_code == 307
    assert added.headers["location"] == f"{ON_A_PORT}/folder/?x=1"


def test_a_redirect_of_a_handler_on_the_same_host_is_left_alone() -> None:
    client = _relinking_app()
    away = client.get("/manifest", headers=PROXIED, follow_redirects=False)
    assert away.status_code == 302
    assert away.headers["location"] == "https://silene.test/iiif/1/manifest"
    own = client.get("/same-place", headers=PROXIED, follow_redirects=False)
    assert own.headers["location"] == "https://silene.test/elsewhere/"


def test_the_nginx_configuration_keeps_the_declared_port() -> None:
    from app.network import snippets

    rendered = snippets.render_all(ON_A_PORT, "127.0.0.1:8000")
    nginx = rendered["nginx"]
    # ``$host`` drops the port: the client's Host goes through whole.
    assert "proxy_set_header Host $http_host;" in nginx
    directives = [line for line in nginx.splitlines() if not line.strip().startswith("#")]
    assert not [line for line in directives if "$host" in line]
    # Plain HTTP goes to the declared origin, never to a name the client sent.
    assert "return 301 https://silene.test:8443$request_uri;" in nginx
    assert "Redirect permanent / https://silene.test:8443/" in rendered["apache"]


# ---------------------------------------------------------------------------
# F8. IPv4 inside IPv6 (NAT64, 6to4, Teredo) is classified as its IPv4;
# more metadata and special-purpose ranges.
# ---------------------------------------------------------------------------


def _teredo(server: str, client: str, port: int = 40000) -> str:
    import ipaddress

    value = (
        (0x20010000 << 96)
        | (int(ipaddress.IPv4Address(server)) << 64)
        | ((port ^ 0xFFFF) << 32)
        | (int(ipaddress.IPv4Address(client)) ^ 0xFFFFFFFF)
    )
    return str(ipaddress.IPv6Address(value))


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        # NAT64, the well-known prefix (RFC 6052) and the local-use one (RFC 8215).
        ("64:ff9b::a9fe:a9fe", "refused"),
        ("64:ff9b::a00:1", "internal"),
        ("64:ff9b::7f00:1", "internal"),
        ("64:ff9b::5db8:d822", "public"),
        ("64:ff9b:1::a9fe:a9fe", "refused"),
        ("64:ff9b:1::c0a8:101", "internal"),
        ("64:ff9b:1::5db8:d822", "public"),
        # 6to4 (RFC 3056): the IPv4 follows 2002::/16.
        ("2002:a9fe:a9fe::1", "refused"),
        ("2002:a00:1::1", "internal"),
        ("2002:5db8:d822::1", "public"),
        # Teredo (RFC 4380): the server, and the client, obfuscated.
        (_teredo("93.184.216.34", "169.254.169.254"), "refused"),
        (_teredo("93.184.216.34", "10.1.2.3"), "internal"),
        (_teredo("10.0.0.1", "93.184.216.34"), "internal"),
        (_teredo("93.184.216.34", "198.51.100.7"), "public"),
        # Alibaba Cloud's metadata, inside the carrier-grade NAT range.
        ("100.100.100.200", "refused"),
        ("100.100.100.199", "internal"),
        # IETF protocol assignments (RFC 6890), 192.0.0.192 among them.
        ("192.0.0.1", "refused"),
        ("192.0.0.192", "refused"),
        ("::ffff:192.0.0.170", "refused"),
        # Benchmarking (RFC 2544): never on the internet.
        ("198.18.0.1", "internal"),
        ("198.19.255.254", "internal"),
        ("198.20.0.1", "public"),
    ],
)
def test_addresses_are_classified_by_the_ipv4_they_carry(address: str, expected: str) -> None:
    from app.network import egress

    assert egress.classify(address) == expected


def test_a_public_name_answering_a_nat64_metadata_address_is_refused() -> None:
    from app.network import egress

    def resolver(_host: str, _port: int) -> list[str]:
        return ["64:ff9b::a9fe:a9fe"]

    guard = egress.DestinationGuard(egress.Perimeter(), resolver)
    with pytest.raises(egress.DestinationRefused) as refused:
        guard.checked("source.example.org", 443)
    assert refused.value.details["why"] == "special_address"

    def rebinding(_host: str, _port: int) -> list[str]:
        return ["2002:a00:1::1"]

    with pytest.raises(egress.DestinationRefused) as internal:
        egress.DestinationGuard(egress.Perimeter(), rebinding).checked("source.example.org", 443)
    assert internal.value.details["why"] == "internal_not_confirmed"
    assert egress.preflight("https://source.example.org", resolver=rebinding) == (
        "needs_confirmation"
    )


# ---------------------------------------------------------------------------
# F9. The static egress test sees the ways around it; the guard checks it
# is really installed.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "source",
    [
        "import httpx\nhttpx.get('http://source')",
        "import httpx\nhttpx.request('GET', 'http://source')",
        "import httpx\nwith httpx.stream('GET', 'http://source') as r:\n    pass",
        "import httpx as h\nh.Client()",
        "from httpx import Client as Plain\nPlain()",
        "from httpx import AsyncClient",
        "from httpx import post",
        "import functools\nimport httpx\nopen_ = functools.partial(httpx.Client, timeout=1)",
        "import httpx\nopen_ = getattr(httpx, 'Cli' + 'ent')",
        "import urllib.request\nurllib.request.urlopen('http://source')",
        "from urllib.request import urlopen",
        "from urllib import request",
        "import http.client",
        "from http import client",
        "import requests",
    ],
)
def test_the_egress_scan_sees_each_way_around_the_factory(source: str) -> None:
    from tests._egress_scan import scan

    assert scan(source, "app/x.py"), source


def test_the_egress_scan_leaves_annotations_and_other_modules_alone() -> None:
    from tests._egress_scan import scan

    typed = (
        "import httpx\nfrom http import HTTPStatus\nfrom urllib.parse import urlsplit\n"
        "def f(c: httpx.Client | None) -> httpx.Response:\n"
        "    x: httpx.Client = c\n    return c.get('/')\n"
    )
    assert scan(typed, "app/x.py") == []


def test_the_closed_list_names_functions_not_files() -> None:
    from pathlib import Path

    from tests._egress_scan import ALLOWED, scan_tree

    root = Path(__file__).resolve().parents[2]
    assert set(scan_tree(root)) == ALLOWED
    assert all(where != "<module>" for _path, where, _what in ALLOWED)


def test_the_adapters_and_detection_take_a_source_client() -> None:
    import inspect

    from app.adapters.solr.adapter import SolrAdapter
    from app.connectors import detection
    from app.network.egress import SourceClient

    for target in (
        http_engine.HttpEngineAdapter.__init__,
        ElasticsearchAdapter.__init__,
        SolrAdapter.__init__,
        detection.detect,
    ):
        # The annotations are text (``from __future__ import annotations``)
        # and some names exist only for the type checker: read the text,
        # and check that the name is the guarded class in the module.
        annotation = inspect.signature(target).parameters["client"].annotation
        assert annotation == "SourceClient | None", inspect.getsourcefile(target)
        assert vars(inspect.getmodule(target))["SourceClient"] is SourceClient


def test_the_guard_fails_loudly_when_httpcore_moved_its_backend(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.network import egress

    class Renamed:
        """A pool whose backend attribute was renamed by a new httpcore."""

        def __init__(self) -> None:
            self._backend = object()

    class Transport(httpx.HTTPTransport):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self._pool = Renamed()  # type: ignore[assignment]

    monkeypatch.setattr(egress.httpx, "HTTPTransport", Transport)
    with pytest.raises(RuntimeError, match="destination guard"):
        egress.source_client(perimeter=egress.Perimeter())


def test_the_guard_fails_loudly_when_a_connection_ignores_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpcore

    from app.network import egress

    class Ignoring(httpcore.ConnectionPool):
        """A pool that keeps the attribute but builds its connections without it."""

        def create_connection(self, origin: httpcore.Origin) -> httpcore.ConnectionInterface:
            return httpcore.HTTPConnection(origin=origin, network_backend=httpcore.SyncBackend())

    class Transport(httpx.HTTPTransport):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self._pool = Ignoring()

    monkeypatch.setattr(egress.httpx, "HTTPTransport", Transport)
    with pytest.raises(RuntimeError, match="destination guard"):
        egress.source_client(perimeter=egress.Perimeter())


def test_a_source_client_really_connects_through_the_guard() -> None:
    import httpcore

    from app.network import egress

    client = egress.source_client(perimeter=egress.Perimeter())
    try:
        pool = client._transport._pool  # type: ignore[attr-defined]
        made = pool.create_connection(httpcore.Origin(b"https", b"source.example.org", 443))
        assert isinstance(made._network_backend, egress.GuardedBackend)
    finally:
        client.close()


# ---------------------------------------------------------------------------
# F10. Ready only while the publication serves (decision I-59, OPS-05).
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "ready"),
    [
        ("unpublished", False),
        ("suspended", False),
        ("private", True),
        ("partners", True),
        ("public", True),
    ],
)
def test_readyz_is_ready_only_while_the_publication_serves(
    monkeypatch: pytest.MonkeyPatch, status: str, ready: bool
) -> None:
    from fastapi.testclient import TestClient

    from app.main import app
    from app.public_api import routes

    asked: list[bool] = []

    def backend_ready() -> bool:
        asked.append(True)
        return True

    monkeypatch.setattr(routes, "_backend_ready", backend_ready)
    publication = container.config.publication.model_copy(update={"status": status})
    monkeypatch.setattr(container.config, "publication", publication)
    answer = TestClient(app).get("/v1/readyz")
    assert answer.status_code == (200 if ready else 503), status
    if not ready:
        assert answer.json()["error"]["code"] == "not_ready"
        assert status not in answer.text
        # Nothing is asked of the source for a publication that does not serve.
        assert asked == []


def test_the_kubernetes_example_says_what_readiness_follows() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    manifest = (root / "deploy/k8s/silene.yaml").read_text(encoding="utf-8")
    assert "not published or suspended" in manifest
    install = (root / "INSTALL.md").read_text(encoding="utf-8")
    assert "removes the pod from the Service's endpoints" in install


# ---------------------------------------------------------------------------
# F11. One connect time-out for the whole name: its resolution and every
# address share it.
# ---------------------------------------------------------------------------


class _SlowConnect:
    """An inner network backend whose every connection times out, after the time it is given."""

    def __init__(self) -> None:
        self.given: list[float | None] = []

    def connect_tcp(self, host: str, port: int, timeout: float | None = None, **_: Any) -> Any:
        import time

        import httpcore

        self.given.append(timeout)
        time.sleep(timeout or 0)
        raise httpcore.ConnectTimeout(f"{host} did not answer")

    def sleep(self, seconds: float) -> None:
        pass


def _guarded(addresses: list[str], inner: Any, resolver: Any = None) -> Any:
    from app.network import egress

    guard = egress.DestinationGuard(
        egress.Perimeter.of("http://source.internal", "internal"),
        resolver or (lambda _h, _p: list(addresses)),
    )
    return egress.GuardedBackend(guard, inner)


def test_the_addresses_of_a_name_share_one_connect_time_out() -> None:
    import time

    import httpcore

    inner = _SlowConnect()
    backend = _guarded(["10.0.0.1", "10.0.0.2", "10.0.0.3"], inner)
    started = time.monotonic()
    with pytest.raises(httpcore.ConnectTimeout):
        backend.connect_tcp("source.internal", 9200, timeout=0.6)
    spent = time.monotonic() - started
    # Before: 0.6 s for each address, 1.8 s in all.
    assert spent < 0.6 + 0.25, spent
    assert len(inner.given) == 3
    first = inner.given[0]
    assert first is not None and 0.15 < first <= 0.2 + 1e-6
    assert sum(t or 0 for t in inner.given) <= 0.6 + 1e-6


def test_an_address_that_fails_at_once_leaves_its_time_to_the_next() -> None:
    import httpcore

    given: list[float | None] = []

    class RefusedThenSlow(_SlowConnect):
        def connect_tcp(self, host: str, port: int, timeout: float | None = None, **_: Any) -> Any:
            given.append(timeout)
            if len(given) == 1:
                raise httpcore.ConnectError("refused")
            return super().connect_tcp(host, port, timeout)

    backend = _guarded(["10.0.0.1", "10.0.0.2"], RefusedThenSlow())
    with pytest.raises(httpcore.ConnectTimeout):
        backend.connect_tcp("source.internal", 9200, timeout=0.4)
    assert given[0] is not None and given[0] <= 0.2 + 1e-6
    assert given[1] is not None and given[1] > 0.3


def test_name_resolution_is_bounded_by_the_connect_time_out() -> None:
    import threading
    import time

    import httpcore

    release = threading.Event()

    def hanging(_host: str, _port: int) -> list[str]:
        release.wait(10)
        return ["10.0.0.1"]

    inner = _SlowConnect()
    backend = _guarded([], inner, resolver=hanging)
    started = time.monotonic()
    try:
        with pytest.raises(httpcore.ConnectTimeout, match="resolution"):
            backend.connect_tcp("source.internal", 9200, timeout=0.3)
    finally:
        release.set()
    assert time.monotonic() - started < 0.3 + 0.25
    assert inner.given == []


def test_without_a_time_out_each_address_is_tried_as_before() -> None:
    import httpcore

    given: list[float | None] = []

    class Refusing(_SlowConnect):
        def connect_tcp(self, host: str, port: int, timeout: float | None = None, **_: Any) -> Any:
            given.append(timeout)
            raise httpcore.ConnectError("refused")

    backend = _guarded(["10.0.0.1", "10.0.0.2"], Refusing())
    with pytest.raises(httpcore.ConnectError):
        backend.connect_tcp("source.internal", 9200, timeout=None)
    assert given == [None, None]
