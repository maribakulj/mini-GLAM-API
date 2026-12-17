"""Lot L7-b: network publication of a server install (spec V1 §4.2, I-13).

Host header injection, forwarded headers from untrusted peers, links on
the declared public address, HSTS and cookie flags, the network
assistant (declaration, lockout guard, checks) and the proxy snippets.
Decisions I-16 (``network`` block), I-17 (loopback names) and I-18 (HSTS).
"""

from __future__ import annotations

import argparse
import re
from typing import Any

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.config.models import AppConfig, NetworkConfig
from app.dependencies import container
from app.network import probe, service, snippets
from app.network.address import (
    TrustedPeers,
    forwarded_client,
    host_allowed,
    host_of,
    is_loopback_peer,
    loopback_exception,
    parse_public_base_url,
)
from app.network.middleware import EdgeMiddleware

PUBLIC = "https://collections.example.org"


def _declare(**kwargs: Any) -> NetworkConfig:
    network = NetworkConfig(**kwargs)
    container.config_manager.config.network = network
    if network.public_scheme == "https":
        container.config_manager.config.auth.admin_cookie_secure = True
    return network


def _client(peer: str = "testclient") -> TestClient:
    from app.main import app

    return TestClient(app, client=(peer, 50000))


# ---------------------------------------------------------------------------
# Configuration model
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://Collections.Example.org/", "https://collections.example.org"),
        ("https://collections.example.org:443", "https://collections.example.org"),
        ("http://collections.example.org:8080", "http://collections.example.org:8080"),
        ("http://[2001:db8::1]:8080", "http://[2001:db8::1]:8080"),
    ],
)
def test_public_base_url_is_normalised(raw: str, expected: str) -> None:
    assert parse_public_base_url(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "collections.example.org",
        "ftp://collections.example.org",
        "https://u:p@collections.example.org",
        "https://collections.example.org/silene",
        "https://collections.example.org/?a=1",
        "https://collections.example.org/#x",
        "https://exa mple.org",
        "https://-bad-.org",
    ],
)
def test_public_base_url_refuses_anything_but_an_origin(raw: str) -> None:
    with pytest.raises(ValidationError):
        NetworkConfig(public_base_url=raw)


def test_trusted_proxies_are_addresses_or_networks() -> None:
    network = NetworkConfig(trusted_proxies=["127.0.0.1", "10.1.2.3/8", "::1"])
    assert network.trusted_proxies == ["127.0.0.1", "10.0.0.0/8", "::1"]
    for bad in (["proxy.local"], ["testclient"], ["*", "127.0.0.1"]):
        with pytest.raises(ValidationError):
            NetworkConfig(trusted_proxies=bad)
    assert NetworkConfig(trusted_proxies=["*"]).trusted_proxies == ["*"]


def test_allowed_hosts_are_host_names() -> None:
    network = NetworkConfig(allowed_hosts=["WWW.Example.org", "*.example.org", "[::1]"])
    assert network.allowed_hosts == ["www.example.org", "*.example.org", "::1"]
    for bad in (["https://example.org"], ["example.org:8000"], ["*"]):
        with pytest.raises(ValidationError):
            NetworkConfig(allowed_hosts=bad)


def test_https_requires_a_declared_proxy_and_secure_cookies() -> None:
    with pytest.raises(ValidationError, match="does not terminate TLS"):
        AppConfig.model_validate({"network": {"public_base_url": PUBLIC}})
    with pytest.raises(ValidationError, match="admin_cookie_secure"):
        AppConfig.model_validate(
            {
                "network": {"public_base_url": PUBLIC, "trusted_proxies": ["127.0.0.1"]},
                "auth": {"admin_cookie_secure": False},
            }
        )
    cfg = AppConfig.model_validate(
        {"network": {"public_base_url": PUBLIC, "trusted_proxies": ["127.0.0.1"]}}
    )
    # The loopback names are no longer answered unconditionally (I-17).
    assert cfg.network.effective_allowed_hosts() == ["collections.example.org"]
    # Plain HTTP (an intranet) is allowed without a proxy.
    AppConfig.model_validate({"network": {"public_base_url": "http://silene.intra"}})


def test_example_config_documents_the_network_fields() -> None:
    from pathlib import Path

    text = (Path(__file__).resolve().parents[2] / "examples" / "config.yaml").read_text()
    for name in ("network:", "public_base_url", "trusted_proxies", "allowed_hosts"):
        assert name in text
    assert not re.search(r"^proxy:", text, re.M)
    assert not re.search(r"^\s*#?\s*base_url:", text, re.M)  # oai.base_url is gone (I-16)


def test_a_proxy_block_is_refused_with_a_message_naming_network() -> None:
    # Decision I-16: renamed without a silent migration.
    with pytest.raises(ValidationError, match="renamed 'network'") as err:
        AppConfig.model_validate({"proxy": {"trusted_proxies": ["127.0.0.1"]}})
    assert "network" in str(err.value)


def test_a_proxy_block_stops_the_config_from_loading(tmp_path: Any) -> None:
    from app.config.manager import ConfigManager

    path = tmp_path / "config" / "silene.yaml"  # a legacy file (lot L6-b)
    path.parent.mkdir()
    path.write_text("proxy:\n  trusted_proxies: ['127.0.0.1']\n")
    with pytest.raises(Exception, match="network"):
        ConfigManager(tmp_path, require_existing=True)


def test_shipped_configs_use_the_network_block() -> None:
    from pathlib import Path

    import yaml

    root = Path(__file__).resolve().parents[2]
    example = yaml.safe_load((root / "examples" / "config.yaml").read_text())
    AppConfig.model_validate(example)
    manifests = list(yaml.safe_load_all((root / "deploy" / "k8s" / "silene.yaml").read_text()))
    config_map = next(m for m in manifests if m and m["kind"] == "ConfigMap")
    AppConfig.model_validate(yaml.safe_load(config_map["data"]["silene.yaml"]))


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("header", "host"),
    [
        ("Example.org", "example.org"),
        ("example.org:8443", "example.org"),
        ("[::1]:8000", "::1"),
        ("[::1]", "::1"),
        ("example.org:abc", None),
        ("a:b:c", None),
        ("[::1]x", None),
        ("", None),
    ],
)
def test_host_of(header: str, host: str | None) -> None:
    assert host_of(header) == host


def test_host_allowed_with_wildcards() -> None:
    patterns = ["collections.example.org", "*.example.net"]
    assert host_allowed("collections.example.org:443", patterns)
    assert host_allowed("a.example.net", patterns)
    assert not host_allowed("example.net", patterns)
    assert not host_allowed("collections.example.org.evil.test", patterns)
    assert not host_allowed(None, patterns)


def test_forwarded_client_is_read_right_to_left() -> None:
    trusted = TrustedPeers(["10.0.0.0/8"])
    # The client forged the left-most value; the proxy appended the real one.
    assert forwarded_client("6.6.6.6, 203.0.113.9", trusted) == "203.0.113.9"
    assert forwarded_client("203.0.113.9, 10.0.0.2", trusted) == "203.0.113.9"
    assert forwarded_client("10.0.0.3, 10.0.0.2", trusted) == "10.0.0.3"
    assert forwarded_client("203.0.113.9:4711", trusted) == "203.0.113.9"
    assert forwarded_client("[2001:db8::5]:80", trusted) == "2001:db8::5"
    assert forwarded_client(" , ", trusted) is None
    assert "x" not in TrustedPeers(["10.0.0.0/8"])
    assert 7 not in TrustedPeers(["*"])
    assert "x" in TrustedPeers(["*"])
    assert not TrustedPeers([])


# ---------------------------------------------------------------------------
# Edge middleware on a bare application
# ---------------------------------------------------------------------------


def _echo_app(network: NetworkConfig) -> FastAPI:
    app = FastAPI()

    @app.get("/echo")
    def echo(request: Request) -> dict[str, str]:
        client = request.client
        return {"client": client.host if client else "", "scheme": request.url.scheme}

    app.add_middleware(EdgeMiddleware, network_config=lambda: network)
    return app


def test_forwarded_headers_from_an_untrusted_peer_are_ignored() -> None:
    network = NetworkConfig(trusted_proxies=["10.0.0.0/8"])
    client = TestClient(_echo_app(network), client=("198.51.100.7", 1234))
    body = client.get(
        "/echo", headers={"x-forwarded-for": "1.2.3.4", "x-forwarded-proto": "https"}
    ).json()
    assert body == {"client": "198.51.100.7", "scheme": "http"}


def test_forwarded_headers_from_a_trusted_proxy_are_applied() -> None:
    network = NetworkConfig(trusted_proxies=["10.0.0.0/8"])
    client = TestClient(_echo_app(network), client=("10.0.0.2", 1234))
    body = client.get(
        "/echo",
        headers={"x-forwarded-for": "6.6.6.6, 203.0.113.9", "x-forwarded-proto": "https"},
    ).json()
    assert body == {"client": "203.0.113.9", "scheme": "https"}
    # A proto that is not http(s) is ignored; Forwarded (RFC 7239) is never read.
    body = client.get(
        "/echo", headers={"x-forwarded-proto": "gopher", "forwarded": "for=1.1.1.1;proto=https"}
    ).json()
    assert body == {"client": "10.0.0.2", "scheme": "http"}


def test_every_x_forwarded_for_line_is_read_right_to_left() -> None:
    """A client's forged line first, the proxy's appended line second (review of L7).

    Reading the first line alone would take the forged address for the client.
    """
    network = NetworkConfig(trusted_proxies=["10.0.0.0/8"])
    client = TestClient(_echo_app(network), client=("10.0.0.2", 1234))
    body = client.get(
        "/echo",
        headers=[("x-forwarded-for", "6.6.6.6"), ("x-forwarded-for", "203.0.113.9")],
    ).json()
    assert body["client"] == "203.0.113.9"
    body = client.get(
        "/echo",
        headers=[("x-forwarded-for", "6.6.6.6, 7.7.7.7"), ("x-forwarded-for", "10.0.0.9")],
    ).json()
    assert body["client"] == "7.7.7.7"


def test_no_trusted_proxy_means_no_rewrite_even_from_loopback() -> None:
    client = TestClient(_echo_app(NetworkConfig()), client=("127.0.0.1", 1234))
    body = client.get(
        "/echo", headers={"x-forwarded-for": "1.2.3.4", "x-forwarded-proto": "https"}
    ).json()
    assert body == {"client": "127.0.0.1", "scheme": "http"}


def test_edge_passes_lifespan_through() -> None:
    network = NetworkConfig(public_base_url="http://collections.example.org")
    with TestClient(_echo_app(network), base_url="http://collections.example.org") as client:
        assert client.get("/echo").status_code == 200


# ---------------------------------------------------------------------------
# Host header injection on the real application
# ---------------------------------------------------------------------------


def test_host_header_injection_is_refused_with_a_typed_error() -> None:
    _declare(public_base_url=PUBLIC, trusted_proxies=["127.0.0.1"])
    client = _client()
    response = client.get("/v1/livez", headers={"host": "evil.example"})
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "invalid_host"
    assert error["request_id"] == response.headers["X-Request-ID"]
    assert "evil" not in response.text
    for path in ("/admin/login", "/v1/search?q=x", "/"):
        assert client.get(path, headers={"host": "evil.example"}).status_code == 400


@pytest.mark.parametrize("host", ["collections.example.org", "COLLECTIONS.example.org:443"])
def test_declared_hosts_are_answered(host: str) -> None:
    _declare(public_base_url=PUBLIC, trusted_proxies=["127.0.0.1"])
    assert _client().get("/v1/livez", headers={"host": host}).status_code == 200


# ---------------------------------------------------------------------------
# Loopback names once an address is declared (decision I-17)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("peer", ["127.0.0.1", "::1", "127.8.9.10", "::ffff:127.0.0.1"])
@pytest.mark.parametrize("host", ["localhost", "127.0.0.1:8000", "[::1]:8000"])
def test_loopback_name_from_a_loopback_peer_without_relay(peer: str, host: str) -> None:
    _declare(public_base_url=PUBLIC, trusted_proxies=["127.0.0.1"])
    assert _client(peer).get("/v1/livez", headers={"host": host}).status_code == 200


@pytest.mark.parametrize("peer", ["testclient", "198.51.100.7", "172.17.0.1", "::ffff:10.0.0.1"])
def test_loopback_name_from_any_other_peer_is_refused(peer: str) -> None:
    _declare(public_base_url=PUBLIC, trusted_proxies=["127.0.0.1"])
    response = _client(peer).get("/v1/livez", headers={"host": "localhost"})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_host"


@pytest.mark.parametrize(
    "relay",
    [
        {"x-forwarded-for": "203.0.113.9"},
        {"x-forwarded-proto": "https"},
        {"x-forwarded-host": "localhost"},
        {"forwarded": "for=203.0.113.9"},
        {"x-real-ip": "203.0.113.9"},
        # Apache httpd (mod_proxy) and Varnish add Via (RFC 9110 §7.6.3).
        {"via": "1.1 proxy.example.org"},
    ],
)
def test_loopback_name_relayed_by_a_local_proxy_is_refused(relay: dict[str, str]) -> None:
    # nginx with ``proxy_set_header Host $host`` on the same machine passes
    # an outside ``Host: localhost`` on: the raw peer is 127.0.0.1, but the
    # relay headers give it away.
    _declare(public_base_url=PUBLIC, trusted_proxies=["127.0.0.1"])
    response = _client("127.0.0.1").get("/v1/livez", headers={"host": "localhost", **relay})
    assert response.status_code == 400


def test_the_raw_peer_decides_not_the_forwarded_client() -> None:
    # A trusted proxy rewriting the client to 127.0.0.1 does not make it local.
    _declare(public_base_url=PUBLIC, trusted_proxies=["10.0.0.0/8"])
    response = _client("10.0.0.2").get(
        "/v1/livez", headers={"host": "localhost", "x-forwarded-for": "127.0.0.1"}
    )
    assert response.status_code == 400


def test_localhost_listed_explicitly_is_answered_from_any_peer() -> None:
    _declare(public_base_url=PUBLIC, trusted_proxies=["127.0.0.1"], allowed_hosts=["localhost"])
    for peer in ("testclient", "172.17.0.1", "127.0.0.1"):
        client = _client(peer)
        assert client.get("/v1/livez", headers={"host": "localhost"}).status_code == 200
    relayed = _client("127.0.0.1").get(
        "/v1/livez", headers={"host": "localhost", "x-forwarded-for": "203.0.113.9"}
    )
    assert relayed.status_code == 200


def test_loopback_predicate_is_pure() -> None:
    assert is_loopback_peer("127.0.0.1") and is_loopback_peer("::1")
    assert is_loopback_peer("::ffff:127.0.0.1")
    for peer in (None, "", "testclient", "10.0.0.1", "::ffff:10.0.0.1", "0.0.0.0"):
        assert not is_loopback_peer(peer)
    assert loopback_exception("localhost:8000", "127.0.0.1", ["host", "user-agent"])
    assert loopback_exception("[::1]", "::1", [])
    assert not loopback_exception("example.org", "127.0.0.1", [])
    assert not loopback_exception("localhost", "127.0.0.1", ["Host", "X-Real-IP"])
    assert not loopback_exception(None, "127.0.0.1", [])


def test_extra_allowed_host_without_public_address() -> None:
    _declare(allowed_hosts=["silene.example.org"])
    client = _client()
    assert client.get("/v1/livez", headers={"host": "silene.example.org"}).status_code == 200
    # No public address declared: no loopback exception either.
    assert client.get("/v1/livez", headers={"host": "localhost"}).status_code == 400


def test_nothing_declared_answers_any_host(client: TestClient) -> None:
    assert client.get("/v1/livez", headers={"host": "anything.test"}).status_code == 200


# ---------------------------------------------------------------------------
# Links on the public address
# ---------------------------------------------------------------------------


@pytest.fixture
def oai_on() -> None:
    cfg = container.config_manager.config
    cfg.oai.enabled = True
    cfg.publication.anonymous_capabilities = ["search", "oai"]
    cfg.oai.datestamp_field = "modified"
    cfg.oai.repository_identifier = "collections.example.org"
    cfg.oai.admin_email = "oai@example.org"
    cfg.oai.direct_completeness_acknowledged = True
    cfg.publication.status = "public"


def test_oai_base_url_is_the_declared_public_address(oai_on: None) -> None:
    _declare(
        public_base_url=PUBLIC,
        trusted_proxies=["127.0.0.1"],
        allowed_hosts=["www.collections.example.org"],
    )
    response = _client().get(
        "/v1/oai", params={"verb": "Identify"}, headers={"host": "www.collections.example.org"}
    )
    assert response.status_code == 200
    assert f"<baseURL>{PUBLIC}/v1/oai</baseURL>" in response.text
    assert "www.collections" not in response.text


def test_oai_base_url_never_reflects_an_unchecked_host(oai_on: None, client: TestClient) -> None:
    response = client.get("/v1/oai", params={"verb": "Identify"}, headers={"host": "evil.test"})
    assert response.status_code == 200
    assert "evil.test" not in response.text
    # Workstation mode: the socket that accepted the request.
    assert "<baseURL>http://testserver/v1/oai</baseURL>" in response.text


def test_oai_base_url_uses_a_checked_host(oai_on: None, client: TestClient) -> None:
    _declare(allowed_hosts=["silene.example.org"])
    response = client.get(
        "/v1/oai", params={"verb": "Identify"}, headers={"host": "silene.example.org"}
    )
    assert "<baseURL>http://silene.example.org/v1/oai</baseURL>" in response.text


def test_public_origin_socket_fallbacks() -> None:
    from starlette.requests import Request as StarletteRequest

    from app.network.links import public_origin

    def request(server: tuple[str, int] | None, scheme: str = "http") -> StarletteRequest:
        return StarletteRequest(
            {"type": "http", "scheme": scheme, "server": server, "path": "/", "headers": []}
        )

    network = NetworkConfig()
    assert public_origin(request(("127.0.0.1", 8765)), network) == "http://127.0.0.1:8765"
    assert public_origin(request(("::1", 443), "https"), network) == "https://[::1]"
    assert public_origin(request(None), network) == "http://localhost"


# ---------------------------------------------------------------------------
# HSTS and cookie flags
# ---------------------------------------------------------------------------


def test_hsts_only_when_https_is_declared(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SILENE_ENV", "production")
    client = _client()
    assert "Strict-Transport-Security" not in client.get("/v1/livez").headers
    _declare(public_base_url="http://silene.intra", trusted_proxies=["127.0.0.1"])
    response = _client("127.0.0.1").get(
        "/v1/livez", headers={"host": "silene.intra", "x-forwarded-proto": "https"}
    )
    assert "Strict-Transport-Security" not in response.headers
    _declare(public_base_url=PUBLIC, trusted_proxies=["127.0.0.1"])
    response = _client("127.0.0.1").get(
        "/v1/livez", headers={"host": "collections.example.org", "x-forwarded-proto": "https"}
    )
    assert response.headers["Strict-Transport-Security"] == "max-age=31536000"


def test_hsts_never_over_plain_http(monkeypatch: pytest.MonkeyPatch) -> None:
    # Decision I-18, RFC 6797 §7.2: the effective scheme must be https.
    _declare(public_base_url=PUBLIC, trusted_proxies=["127.0.0.1"])
    host = {"host": "collections.example.org"}
    # Through the trusted proxy without X-Forwarded-Proto: plain HTTP.
    assert (
        "Strict-Transport-Security"
        not in _client("127.0.0.1").get("/v1/livez", headers=host).headers
    )
    # An untrusted peer claiming https is not believed.
    spoofed = _client("198.51.100.7").get(
        "/v1/livez", headers={**host, "x-forwarded-proto": "https"}
    )
    assert "Strict-Transport-Security" not in spoofed.headers
    # The loopback health check of ``update apply``.
    health = _client("127.0.0.1").get("/v1/livez", headers={"host": "127.0.0.1:8000"})
    assert health.status_code == 200
    assert "Strict-Transport-Security" not in health.headers


def test_cookies_are_https_only_when_https_is_declared(admin_headers: dict[str, str]) -> None:
    _declare(public_base_url=PUBLIC, trusted_proxies=["127.0.0.1"])
    client = _client()
    host = {"host": "collections.example.org"}
    login = client.post(
        "/admin/login",
        data={"api_key": admin_headers["x-api-key"]},
        headers=host,
        follow_redirects=False,
    )
    assert login.status_code == 303
    assert "secure" in login.headers["set-cookie"].lower()
    lang = client.get("/?lang=fr", headers=host)
    assert "secure" in lang.headers["set-cookie"].lower()


def test_cookies_are_not_marked_https_only_on_plain_http() -> None:
    _declare(public_base_url="http://silene.intra")
    lang = _client().get("/?lang=fr", headers={"host": "silene.intra"})
    assert "secure" not in lang.headers["set-cookie"].lower()


# ---------------------------------------------------------------------------
# Location headers on the declared address (L8-n, TST-20)
# ---------------------------------------------------------------------------


def _redirecting_app(network: NetworkConfig) -> FastAPI:
    from fastapi.responses import RedirectResponse

    app = FastAPI()

    @app.get("/search")
    def search() -> dict[str, str]:
        return {}

    @app.get("/elsewhere")
    def elsewhere() -> RedirectResponse:
        return RedirectResponse("https://iiif.example.org/manifest/1", status_code=302)

    @app.get("/relative")
    def relative() -> RedirectResponse:
        return RedirectResponse("/search?q=a", status_code=303)

    app.add_middleware(EdgeMiddleware, network_config=lambda: network)
    return app


def test_a_location_built_on_the_host_header_carries_the_declared_address() -> None:
    # Found by the real nginx of L8-n: nginx passes ``Host $host`` (no
    # port), and Starlette's slash redirect is built on that header, so
    # the port of https://silene.test:8443 was lost.
    network = NetworkConfig(
        public_base_url="https://silene.test:8443", trusted_proxies=["127.0.0.1"]
    )
    client = TestClient(_redirecting_app(network), client=("127.0.0.1", 1234))
    proxied = {"host": "silene.test", "x-forwarded-proto": "https"}
    moved = client.get("/search/?q=a", headers=proxied, follow_redirects=False)
    assert moved.status_code == 307
    assert moved.headers["location"] == "https://silene.test:8443/search?q=a"
    # Somewhere else, or relative: left as it is.
    away = client.get("/elsewhere", headers=proxied, follow_redirects=False)
    assert away.headers["location"] == "https://iiif.example.org/manifest/1"
    near = client.get("/relative", headers=proxied, follow_redirects=False)
    assert near.headers["location"] == "/search?q=a"


def test_a_location_on_the_loopback_or_undeclared_keeps_its_origin() -> None:
    declared = NetworkConfig(
        public_base_url="https://silene.test:8443", trusted_proxies=["127.0.0.1"]
    )
    tunnel = TestClient(_redirecting_app(declared), client=("127.0.0.1", 1234))
    # The SSH tunnel to the loopback stays on the loopback.
    moved = tunnel.get("/search/", headers={"host": "127.0.0.1:8000"}, follow_redirects=False)
    assert moved.headers["location"] == "http://127.0.0.1:8000/search"
    undeclared = TestClient(_redirecting_app(NetworkConfig()), client=("198.51.100.7", 1))
    moved = undeclared.get("/search/", headers={"host": "x.example"}, follow_redirects=False)
    assert moved.headers["location"] == "http://x.example/search"


# ---------------------------------------------------------------------------
# Probe tokens
# ---------------------------------------------------------------------------


def test_probe_tokens_are_signed_and_short_lived() -> None:
    token = probe.mint(now=1000.0)
    assert probe.verify(token, now=1000.0)
    assert not probe.verify(token, now=1000.0 + probe.TOKEN_TTL_SECONDS + 1)
    expires, nonce, sig = token.split(".")
    assert not probe.verify(f"{int(expires) + 999}.{nonce}.{sig}", now=1000.0)
    assert not probe.verify("garbage", now=1000.0)
    assert not probe.verify("x.y.z", now=1000.0)


def test_probe_answer_only_for_a_valid_token() -> None:
    _declare(public_base_url=PUBLIC, trusted_proxies=["127.0.0.1"])
    client = _client("127.0.0.1")
    headers = {"host": "collections.example.org", "x-forwarded-proto": "https"}
    forged = client.get("/v1/livez", headers={**headers, probe.PROBE_HEADER: "1.2.3"})
    assert probe.SEEN_HEADER not in forged.headers
    valid = client.get("/v1/livez", headers={**headers, probe.PROBE_HEADER: probe.mint()})
    assert probe.parse_seen(valid.headers[probe.SEEN_HEADER]) == {
        "scheme": "https",
        "via-trusted-proxy": "yes",
    }


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------


def _through_app(peer: str, extra: dict[str, str]) -> probe.Fetch:
    """A fetcher that reaches the real app as a network at ``peer`` would."""

    def fetch(url: str, headers: dict[str, str]) -> httpx.Response:
        host = url.split("/")[2]
        path = "/" + url.split("/", 3)[3]
        return _client(peer).get(path, headers={**headers, "host": host, **extra})

    return fetch


def _statuses(report: probe.NetworkReport) -> dict[str, tuple[str, str]]:
    return {c.name: (c.status, c.reason) for c in report.checks}


def test_checks_pass_through_a_declared_proxy() -> None:
    network = _declare(public_base_url=PUBLIC, trusted_proxies=["127.0.0.1"])
    report = probe.run_checks(
        network,
        resolver=lambda host: ["192.0.2.10"],
        fetcher=_through_app("127.0.0.1", {"x-forwarded-proto": "https"}),
    )
    assert report.ok, report.as_dict()
    assert report.as_dict()["ok"] is True


def test_checks_detect_a_proxy_without_forwarded_proto() -> None:
    network = _declare(public_base_url=PUBLIC, trusted_proxies=["127.0.0.1"])
    report = probe.run_checks(
        network, resolver=lambda host: ["192.0.2.10"], fetcher=_through_app("127.0.0.1", {})
    )
    assert _statuses(report)["forwarded"] == ("failed", "scheme_mismatch")
    assert not report.ok


def test_checks_detect_an_undeclared_proxy_address() -> None:
    network = _declare(public_base_url="http://silene.intra", trusted_proxies=["10.9.9.9"])
    report = probe.run_checks(
        network, resolver=lambda host: ["192.0.2.10"], fetcher=_through_app("127.0.0.1", {})
    )
    assert _statuses(report)["forwarded"] == ("failed", "proxy_not_trusted")


def test_checks_direct_http_without_proxy() -> None:
    network = _declare(public_base_url="http://192.0.2.10:8000")
    report = probe.run_checks(network, fetcher=_through_app("198.51.100.1", {}))
    assert _statuses(report)["dns"] == ("ok", "ip_address")
    assert report.ok


def test_checks_stop_at_the_first_failure_and_say_what_did_not_run() -> None:
    network = NetworkConfig(public_base_url=PUBLIC, trusted_proxies=["127.0.0.1"])

    def unresolved(host: str) -> list[str]:
        raise OSError("no such host")

    report = probe.run_checks(network, resolver=unresolved)
    assert _statuses(report) == {
        "address": ("ok", ""),
        "dns": ("failed", "unresolved"),
        "reach": ("not_run", ""),
        "identity": ("not_run", ""),
        "forwarded": ("not_run", ""),
    }
    report = probe.run_checks(NetworkConfig())
    assert _statuses(report)["address"] == ("failed", "not_declared")


@pytest.mark.parametrize(
    ("exc", "reason"),
    [
        (httpx.ConnectTimeout("t"), "timeout"),
        (httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED]"), "tls_failed"),
        (httpx.ConnectError("Connection refused"), "unreachable"),
    ],
)
def test_check_transport_failures(exc: Exception, reason: str) -> None:
    network = NetworkConfig(public_base_url=PUBLIC, trusted_proxies=["127.0.0.1"])

    def fail(url: str, headers: dict[str, str]) -> httpx.Response:
        raise exc

    report = probe.run_checks(network, resolver=lambda h: ["192.0.2.1"], fetcher=fail)
    assert _statuses(report)["reach"] == ("failed", reason)


@pytest.mark.parametrize(
    ("status", "headers", "check", "reason"),
    [
        (301, {}, "reach", "redirected"),
        (502, {}, "reach", "bad_status"),
        (200, {}, "identity", "not_this_silene"),
    ],
)
def test_check_answers_that_are_not_this_silene(
    status: int, headers: dict[str, str], check: str, reason: str
) -> None:
    network = NetworkConfig(public_base_url=PUBLIC, trusted_proxies=["127.0.0.1"])
    report = probe.run_checks(
        network,
        resolver=lambda h: ["192.0.2.1"],
        fetcher=lambda url, h: httpx.Response(status, headers=headers),
    )
    assert _statuses(report)[check] == ("failed", reason)


def test_report_is_recorded_for_the_declared_address_only(tmp_path: Any) -> None:
    path = tmp_path / "report.json"
    report = probe.NetworkReport(PUBLIC, "now", [probe.Check("address", "ok")])
    probe.save_report(path, report)
    assert probe.load_report(path, PUBLIC)["ok"] is True  # type: ignore[index]
    assert probe.load_report(path, "https://other.example.org") is None
    assert probe.load_report(tmp_path / "absent.json", PUBLIC) is None


# ---------------------------------------------------------------------------
# Assistant pages
# ---------------------------------------------------------------------------


def test_network_page_requires_login(client: TestClient) -> None:
    assert client.get("/admin/ui/network", follow_redirects=False).status_code == 303
    assert client.post("/admin/ui/network", follow_redirects=False).status_code == 303
    assert client.post("/admin/ui/network/check", follow_redirects=False).status_code == 303


def test_network_page_refuses_a_post_without_csrf(
    client: TestClient, admin_ui_session: str
) -> None:
    response = client.post("/admin/ui/network", data={"public_base_url": PUBLIC})
    assert response.status_code == 403


def test_network_page_renders_in_french(client: TestClient, admin_ui_session: str) -> None:
    page = client.get("/admin/ui/network?lang=fr")
    assert page.status_code == 200
    assert "Adresse publique" in page.text
    assert "Aucune adresse publique déclarée" in page.text


def test_declaration_is_saved_and_applied(client: TestClient, admin_ui_session: str) -> None:
    container.config_manager.config.auth.admin_cookie_secure = True
    response = client.post(
        "/admin/ui/network",
        data={
            "csrf_token": admin_ui_session,
            "public_base_url": "https://Collections.Example.org/",
            "behind_proxy": "yes",
            "trusted_proxies": "127.0.0.1, 10.0.0.0/8",
            "allowed_hosts": "testserver",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text
    network = container.config_manager.config.network
    assert network.public_base_url == PUBLIC
    assert network.trusted_proxies == ["127.0.0.1", "10.0.0.0/8"]
    page = client.get("/admin/ui/network?saved=1")
    assert "Ready locally, external publication not validated." in page.text
    assert "server_name collections.example.org;" in page.text
    assert "reverse_proxy 127.0.0.1:" in page.text
    dashboard = client.get("/admin/ui")
    assert f"HTTPS is declared ({PUBLIC}) but was not checked" in dashboard.text


def test_declaration_that_would_lock_the_console_out_is_refused(
    client: TestClient, admin_ui_session: str
) -> None:
    container.config_manager.config.auth.admin_cookie_secure = True
    response = client.post(
        "/admin/ui/network",
        data={
            "csrf_token": admin_ui_session,
            "public_base_url": PUBLIC,
            "behind_proxy": "yes",
            "trusted_proxies": "127.0.0.1",
        },
    )
    assert response.status_code == 400
    assert "would be refused" in response.text
    assert container.config_manager.config.network.public_base_url is None


def test_lockout_guard_applies_the_loopback_rule() -> None:
    # Decision I-17: the same predicate as the edge, on the raw peer.
    container.config_manager.config.auth.admin_cookie_secure = True
    candidate = service.candidate_config(
        container.config_manager.config, service.Declaration(PUBLIC, True, ["127.0.0.1"], [])
    )
    # An SSH tunnel: loopback peer, no relay.
    service.refuse_lockout(candidate, "localhost:8000", "127.0.0.1", ["host"])
    # A published Docker port: the bridge gateway is not the loopback.
    with pytest.raises(Exception, match="published Docker port") as err:
        service.refuse_lockout(candidate, "localhost:8000", "172.17.0.1", ["host"])
    assert getattr(err.value, "details", {}).get("field") == "allowed_hosts"
    # Through a proxy on this server that relays Host: localhost.
    with pytest.raises(Exception, match="would be refused"):
        service.refuse_lockout(candidate, "localhost", "127.0.0.1", ["x-forwarded-for"])
    listed = service.candidate_config(
        container.config_manager.config,
        service.Declaration(PUBLIC, True, ["127.0.0.1"], ["localhost"]),
    )
    service.refuse_lockout(listed, "localhost:8000", "172.17.0.1", ["host"])


def test_network_page_warns_about_hsts_when_https(
    client: TestClient, admin_ui_session: str
) -> None:
    page = client.get("/admin/ui/network")
    assert "network-hsts-warning" not in page.text
    _declare(public_base_url=PUBLIC, trusted_proxies=["127.0.0.1"], allowed_hosts=["testserver"])
    page = client.get("/admin/ui/network")
    assert 'id="network-hsts-warning"' in page.text
    assert "lock those returning visitors out for a year" in page.text
    page_fr = client.get("/admin/ui/network?lang=fr")
    assert "bloquerait ces visiteurs pendant un an" in page_fr.text
    _declare(public_base_url="http://silene.intra", allowed_hosts=["testserver"])
    assert "network-hsts-warning" not in client.get("/admin/ui/network").text


@pytest.mark.parametrize(
    ("data", "needle"),
    [
        ({"public_base_url": ""}, "Enter the public address"),
        ({"public_base_url": PUBLIC, "behind_proxy": "yes"}, "address of the reverse proxy"),
        ({"public_base_url": PUBLIC, "behind_proxy": "no"}, "does not terminate TLS"),
        ({"public_base_url": "https://x.org/path", "behind_proxy": "no"}, "must not carry a path"),
    ],
)
def test_invalid_declarations_are_explained(
    client: TestClient, admin_ui_session: str, data: dict[str, str], needle: str
) -> None:
    response = client.post("/admin/ui/network", data={"csrf_token": admin_ui_session, **data})
    assert response.status_code == 400
    assert needle in response.text
    assert container.config_manager.config.network.public_base_url is None


def test_checks_run_from_the_page_and_mark_the_address_verified(
    client: TestClient, admin_ui_session: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _declare(public_base_url=PUBLIC, trusted_proxies=["127.0.0.1"], allowed_hosts=["testserver"])
    monkeypatch.setattr(probe, "resolve", lambda host: ["192.0.2.10"])
    monkeypatch.setattr(probe, "fetch", _through_app("127.0.0.1", {"x-forwarded-proto": "https"}))
    page = client.post("/admin/ui/network/check", data={"csrf_token": admin_ui_session})
    assert page.status_code == 200
    assert page.text.count("Passed") == 5
    assert service.state(container.config_manager.config)["state"] == "external_verified"
    assert f"HTTPS declared and checked from this server: {PUBLIC}." in client.get("/admin/ui").text


def test_snippet_upstream_is_validated(client: TestClient, admin_ui_session: str) -> None:
    _declare(public_base_url="http://silene.intra", allowed_hosts=["testserver"])
    page = client.get("/admin/ui/network?upstream=10.0.0.5:9000")
    assert "proxy_pass http://10.0.0.5:9000;" in page.text
    bad = client.get("/admin/ui/network?upstream=nope")
    assert "must be host:port" in bad.text


# ---------------------------------------------------------------------------
# Snippets
# ---------------------------------------------------------------------------


def test_snippets_for_https_keep_the_console_private() -> None:
    rendered = snippets.render_all(PUBLIC, "127.0.0.1:8000")
    assert "server_name collections.example.org;" in rendered["nginx"]
    # Changed by finding F7 of the second L8 review: the plain HTTP
    # redirect names the declared origin, never the client's ``$host``.
    assert "return 301 https://collections.example.org$request_uri;" in rendered["nginx"]
    assert "proxy_set_header X-Forwarded-For $remote_addr;" in rendered["nginx"]
    assert "location ^~ /admin { return 404; }" in rendered["nginx"]
    assert rendered["caddy"].startswith("collections.example.org {")
    assert "respond @console 404" in rendered["caddy"]
    assert 'RequestHeader set X-Forwarded-Proto "https"' in rendered["apache"]
    assert '<LocationMatch "^/admin">' in rendered["apache"]
    assert "SSLEngine on" in rendered["apache"]


def test_snippets_for_plain_http() -> None:
    rendered = snippets.render_all("http://silene.intra", "[::1]:8000")
    assert "listen 80;" in rendered["nginx"] and "ssl" not in rendered["nginx"]
    assert rendered["caddy"].startswith("http://silene.intra {")
    assert "SSLEngine" not in rendered["apache"]
    assert snippets.check_upstream("") == snippets.DEFAULT_UPSTREAM
    for bad in ("x", "host:0", "host:70000", "a b:80"):
        with pytest.raises(ValueError):
            snippets.check_upstream(bad)


# ---------------------------------------------------------------------------
# The CLI does not let uvicorn trust X-Forwarded-* on its own
# ---------------------------------------------------------------------------


def test_cli_run_disables_uvicorn_proxy_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    from app import cli

    calls: list[Any] = []

    class Server:
        started = True
        should_exit = False

        def __init__(self, config: Any) -> None:
            calls.append(config)

        def run(self) -> None:
            return None

    monkeypatch.setattr(cli.uvicorn, "Server", Server)
    monkeypatch.setattr(cli, "prepare_storage", lambda: None)
    assert cli.cmd_run(argparse.Namespace(host="127.0.0.1", port=8000, reload=False)) == 0
    assert calls[0].proxy_headers is False
