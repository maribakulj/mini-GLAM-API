"""Lot L8-m: outbound connections to a source (decision I-58; SEC-11, TST-10).

Every HTTP client towards a source comes from
:func:`app.network.egress.source_client`, whose transport resolves the
name at each new connection, checks every address and connects to a
checked one:

* link-local (cloud metadata), unspecified, multicast, broadcast and
  reserved addresses are always refused, IPv4 inside IPv6 too;
* the class of a host is declared, never learned (decision I-60, lot
  L8-p, which rewrote the tests below that assumed the class of the
  first resolution): a public name that resolves to an internal address
  is refused, at the first resolution as at a later one (DNS rebinding),
  with no connection opened;
* a certificate the system does not trust fails the TLS handshake
  before any header: the source's credentials never leave;
* a static test keeps every ``httpx.Client(`` of ``app/`` inside the
  factory or a closed list of clients that never reach a source.
"""

from __future__ import annotations

import ast
import shutil
import ssl
import subprocess
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpcore
import pytest
from fastapi.testclient import TestClient

from app.adapters.elasticsearch.adapter import ElasticsearchAdapter
from app.admin_ui.assistant import detect
from app.admin_ui.assistant.state import Found
from app.config.models import BackendAuthConfig
from app.connectors.errors import ConnectorError
from app.network import egress
from app.network.egress import (
    DestinationRefused,
    GuardedBackend,
    Perimeter,
    classify,
    source_client,
)

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "app"

# ---------------------------------------------------------------------------
# Addresses
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("169.254.169.254", "refused"),
        ("fe80::1", "refused"),
        ("fe80::1%eth0", "refused"),
        ("0.0.0.0", "refused"),
        ("::", "refused"),
        ("224.0.0.1", "refused"),
        ("ff02::1", "refused"),
        ("255.255.255.255", "refused"),
        ("240.0.0.1", "refused"),
        ("fd00:ec2::254", "refused"),
        # IPv4 written inside IPv6 is judged as the IPv4 it carries.
        ("::ffff:169.254.169.254", "refused"),
        ("::169.254.169.254", "refused"),
        ("::ffff:127.0.0.1", "internal"),
        ("127.0.0.1", "internal"),
        ("::1", "internal"),
        ("10.0.0.5", "internal"),
        ("172.16.3.4", "internal"),
        ("192.168.1.10", "internal"),
        ("100.64.0.1", "internal"),
        ("fd12:3456::1", "internal"),
        ("93.184.216.34", "public"),
        ("2606:4700::1111", "public"),
    ],
)
def test_each_address_has_its_class(address: str, expected: str) -> None:
    assert classify(address) == expected


# ---------------------------------------------------------------------------
# The guarded network backend, on a simulated resolver
# ---------------------------------------------------------------------------


class _Resolver:
    def __init__(self, *answers: list[str]) -> None:
        self.answers = list(answers)
        self.asked: list[str] = []

    def __call__(self, host: str, port: int) -> list[str]:
        self.asked.append(host)
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


class _Backend(httpcore.NetworkBackend):
    """Records the connections instead of opening them."""

    def __init__(self) -> None:
        self.connected: list[tuple[str, int]] = []

    def connect_tcp(self, host: str, port: int, *args: Any, **kwargs: Any) -> Any:
        self.connected.append((host, port))
        return httpcore.MockStream([])


def _guarded(
    *answers: list[str], perimeter: Perimeter | None = None
) -> tuple[GuardedBackend, _Backend, _Resolver]:
    resolver = _Resolver(*answers)
    inner = _Backend()
    guard = egress.DestinationGuard(perimeter or Perimeter(), resolver)
    return GuardedBackend(guard, inner), inner, resolver


def test_a_public_name_rebound_to_loopback_is_refused_without_a_connection() -> None:
    backend, inner, resolver = _guarded(["93.184.216.34"], ["127.0.0.1"])
    backend.connect_tcp("source.example.org", 443)
    assert inner.connected == [("93.184.216.34", 443)]
    with pytest.raises(DestinationRefused) as refused:
        backend.connect_tcp("source.example.org", 443)
    assert inner.connected == [("93.184.216.34", 443)]
    # Resolved at each new connection, never cached.
    assert resolver.asked == ["source.example.org"] * 2
    error = refused.value
    assert isinstance(error, ConnectorError)
    assert (error.kind, error.code, error.status_code) == (
        "unavailable",
        "backend_unavailable",
        503,
    )
    # I-60: a public name answering an internal address was not confirmed.
    assert error.details == {
        "reason": "destination_refused",
        "why": "internal_not_confirmed",
        "address_class": "internal",
    }


def test_a_mixed_answer_with_an_internal_address_is_refused_too() -> None:
    backend, inner, _ = _guarded(["93.184.216.34"], ["93.184.216.34", "10.0.0.1"])
    backend.connect_tcp("source.example.org", 80)
    with pytest.raises(DestinationRefused):
        backend.connect_tcp("source.example.org", 80)
    assert len(inner.connected) == 1


@pytest.mark.parametrize(
    ("host", "answer"),
    [
        ("169.254.169.254", ["169.254.169.254"]),
        ("fe80::1", ["fe80::1"]),
        ("metadata.example.org", ["169.254.169.254"]),
        ("mixed.example.org", ["93.184.216.34", "169.254.169.254"]),
    ],
)
def test_special_addresses_are_refused_even_at_the_first_resolution(
    host: str, answer: list[str]
) -> None:
    backend, inner, _ = _guarded(answer)
    with pytest.raises(DestinationRefused) as refused:
        backend.connect_tcp(host, 80)
    assert inner.connected == []
    assert refused.value.details["why"] == "special_address"


# I-60 (lot L8-p): ``catalogue.intranet``, a qualified name, was admitted
# here by its first resolution; it now needs ``address_scope: internal``
# (tests/security/test_v1_l8p_perimeter.py), and ``catalogue.internal``,
# a reserved private name, takes its place.
@pytest.mark.parametrize(
    ("host", "answer"),
    [("localhost", ["127.0.0.1", "::1"]), ("catalogue.internal", ["10.0.0.5"])],
)
def test_an_internal_source_from_the_first_resolution_is_admitted(
    host: str, answer: list[str]
) -> None:
    backend, inner, _ = _guarded(answer)
    backend.connect_tcp(host, 9200)
    backend.connect_tcp(host, 9200)
    assert [c[0] for c in inner.connected] == [answer[0], answer[0]]
    assert backend.guard.address_class(host) == "internal"


def test_internal_then_public_is_refused() -> None:
    # I-60 (lot L8-p) refuses the deviation both ways: admitted under I-58,
    # a public answer for an internal host would send its credentials out.
    backend, inner, _ = _guarded(["10.0.0.5"], ["93.184.216.34"])
    backend.connect_tcp("catalogue.internal", 80)
    with pytest.raises(DestinationRefused) as refused:
        backend.connect_tcp("catalogue.internal", 80)
    assert [c[0] for c in inner.connected] == ["10.0.0.5"]
    assert refused.value.details["why"] == "public_not_expected"


def test_the_next_address_is_tried_when_one_does_not_answer() -> None:
    class _FirstDown(_Backend):
        def connect_tcp(self, host: str, port: int, *args: Any, **kwargs: Any) -> Any:
            self.connected.append((host, port))
            if len(self.connected) == 1:
                raise httpcore.ConnectError("refused")
            return httpcore.MockStream([])

    inner = _FirstDown()
    backend = GuardedBackend(
        egress.DestinationGuard(Perimeter(), _Resolver(["::1", "127.0.0.1"])), inner
    )
    backend.connect_tcp("localhost", 80)
    assert [c[0] for c in inner.connected] == ["::1", "127.0.0.1"]


def test_a_name_that_does_not_resolve_is_a_connection_error() -> None:
    def fails(host: str, port: int) -> list[str]:
        raise OSError("no such name")

    backend = GuardedBackend(egress.DestinationGuard(Perimeter(), fails), _Backend())
    with pytest.raises(httpcore.ConnectError):
        backend.connect_tcp("nowhere.invalid", 80)


# ---------------------------------------------------------------------------
# Through a client, and through the adapter
# ---------------------------------------------------------------------------


class _Recorder(BaseHTTPRequestHandler):
    seen: list[dict[str, str]]

    def log_message(self, *_: Any) -> None:
        return

    def do_GET(self) -> None:
        type(self).seen.append(dict(self.headers))
        body = b'{"version": {"number": "8.15.3"}}'
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_POST = do_GET


@contextmanager
def _server(context: ssl.SSLContext | None = None) -> Iterator[tuple[int, list[dict[str, str]]]]:
    handler = type("Recorder", (_Recorder,), {"seen": []})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    if context is not None:
        server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1], handler.seen
    finally:
        server.shutdown()
        server.server_close()


def test_a_source_client_reaches_a_checked_address_and_keeps_the_host_name() -> None:
    resolver = _Resolver(["127.0.0.1"])
    # I-60 (lot L8-p): a qualified name answering loopback is confirmed internal.
    perimeter = Perimeter.of("http://source.test", "internal")
    with (
        _server() as (port, seen),
        source_client(perimeter=perimeter, timeout=5, resolver=resolver) as client,
    ):
        response = client.get(f"http://source.test:{port}/")
    assert response.status_code == 200
    assert resolver.asked == ["source.test"]
    # The Host header is the name, not the address connected to.
    assert seen[0]["Host"] == f"source.test:{port}"
    assert egress.address_class(client, "source.test") == "internal"


def test_a_source_client_never_uses_an_environment_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    # The proxy would resolve the name itself: the destination could not be checked.
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(name, "")
    with _server() as (port, seen), source_client(perimeter=Perimeter(), timeout=5) as client:
        assert client.get(f"http://127.0.0.1:{port}/").status_code == 200
    assert len(seen) == 1


def test_the_console_explains_a_refused_destination() -> None:
    from app.user_errors import catalogue_key

    # I-60 (lot L8-p): each refusal is explained by why it refused.
    error = DestinationRefused("special_address", "refused")
    key = catalogue_key(error.code, error.details)
    assert key == "errors.backend_unavailable.address_class"
    for why in ("internal_not_confirmed", "public_not_expected"):
        error = DestinationRefused(why, "internal")
        assert catalogue_key(error.code, error.details) == f"errors.backend_unavailable.{why}"


def test_a_refused_destination_is_a_503_for_the_adapter_without_detail_publicly() -> None:
    client = source_client(
        perimeter=Perimeter(), timeout=5, resolver=_Resolver(["169.254.169.254"])
    )
    adapter = ElasticsearchAdapter("http://metadata.test", "records", client=client)
    with pytest.raises(ConnectorError) as raised:
        adapter.detect()
    assert raised.value.status_code == 503
    assert raised.value.details["reason"] == "destination_refused"


def test_every_source_client_comes_from_the_factory() -> None:
    """Only the closed list opens an ``httpx.Client`` of its own (I-58)."""
    allowed = {
        # Silene itself (its own address, checked by the network assistant).
        "app/network/probe.py",
        # The factory.
        "app/network/egress.py",
        # GitHub's release API, a fixed host.
        "app/admin_api/releases.py",
        # The local loopback of an update.
        "app/update/install.py",
    }
    offenders = []
    for path in sorted(APP.rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if rel in allowed or rel.startswith("app/perf/"):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
                if name in {"Client", "AsyncClient", "HTTPTransport"}:
                    offenders.append(f"{rel}:{node.lineno}")
    assert not offenders, offenders
    # And the eight clients towards a source do use it.
    for rel in (
        "app/adapters/http_engine.py",
        "app/connectors/detection.py",
        "app/admin_ui/setup_service.py",
        "app/admin_ui/assistant/detect.py",
        "app/admin_ui/assistant/collections.py",
        "app/importers/oaipmh.py",
        "app/mapping/sample.py",
        "app/sync/task.py",
    ):
        assert "source_client(" in (ROOT / rel).read_text(encoding="utf-8"), rel


# ---------------------------------------------------------------------------
# A certificate the system does not trust
# ---------------------------------------------------------------------------


def _self_signed(tmp_path: Path) -> ssl.SSLContext:
    openssl = shutil.which("openssl")
    if openssl is None:
        pytest.skip("openssl is not installed")
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    subprocess.run(
        [
            openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
            "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
            "-keyout", str(key), "-out", str(cert),
        ],
        check=True,
        capture_output=True,
    )  # fmt: skip
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    return context


def test_an_untrusted_certificate_stops_before_any_credential(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "s3cret-canary-password"
    monkeypatch.setenv("SILENE_BACKEND_PASSWORD", secret)
    # Only the system's trust store: no test CA bundle.
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    auth = BackendAuthConfig(
        mode="basic", username="reader", password_env="SILENE_BACKEND_PASSWORD"
    )
    with _server(_self_signed(tmp_path)) as (port, seen):
        url = f"https://127.0.0.1:{port}"
        adapter = ElasticsearchAdapter(url, "records", auth_config=auth, max_retries=0)
        with pytest.raises(ConnectorError) as raised:
            adapter.detect()
    assert seen == []  # no request, so no Authorization header, ever arrived
    error = raised.value
    assert error.status_code == 503
    diagnostic = f"{error.message} {error.details}"
    assert "certificate" in diagnostic.lower()
    assert secret not in diagnostic and "reader" not in diagnostic
    assert url not in diagnostic


# ---------------------------------------------------------------------------
# The assistant says when the source is on the local network
# ---------------------------------------------------------------------------


def test_the_assistant_notes_a_source_on_the_local_network() -> None:
    with _server() as (port, _):
        found = detect.find_source(f"http://127.0.0.1:{port}/")
    assert found.local_network is True


def test_the_connect_screen_says_it_without_asking(
    client: TestClient, admin_ui_session: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.security.test_v1_l6f_wizard import _unpublished

    # The assistant replaces nothing published (L6-f): start unpublished.
    _unpublished()
    for local, lang, text in (
        (True, "en", "Source on the local network."),
        (True, "fr", "Source sur le réseau local."),
        (False, "en", None),
    ):
        found = Found("http://catalogue.intranet/oai", "oai", product="oai-pmh")
        found.local_network = local
        # I-60 (lot L8-p): find_source also takes the declared scope.
        monkeypatch.setattr(detect, "find_source", lambda address, _f=found, **_kw: _f)
        page = client.post(
            f"/admin/ui/setup/connect/detect?lang={lang}",
            data={"csrf_token": admin_ui_session, "address": "http://catalogue.intranet/oai"},
        )
        assert page.status_code == 200, page.text
        if text is None:
            assert 'id="assistant-local-network"' not in page.text
        else:
            assert 'id="assistant-local-network"' in page.text
            assert text in page.text
