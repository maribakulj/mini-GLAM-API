"""Lot L2-c: source detection (spec V1 §6.2, CON-03 to CON-05, decision I-3).

The acceptance criterion is *zero false positives* on a corpus of
responses: recorded roots of real Elasticsearch 7.17 / 8.15 and
OpenSearch 1.3 / 2.19 and Solr 9.11 / 10.1 system information, Silene's own
OAI-PMH Identify, documented Solr 8 and SRU answers, and negatives (HTML
pages naming the products, Solr answers that are not its system
information, foreign JSON with Lucene keys, fake markers, arbitrary JSON and
XML, binary data, 401/403).
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.connectors.detection import (
    DETECTORS,
    ProbeBudget,
    Response,
    classify,
    detect,
    normalize_target,
    require_safe_credential_transport,
)
from app.connectors.errors import ConnectorError
from app.dependencies import container

CORPUS = Path(__file__).resolve().parents[1] / "fixtures" / "detection"

POSITIVES = {
    "es-7.17-root.json": ("es_root_version", "elasticsearch", "confirmed", "7.17.29"),
    "es-8.15-root.json": ("es_root_version", "elasticsearch", "confirmed", "8.15.3"),
    "os-1.3-root.json": ("os_root_distribution", "opensearch", "confirmed", "1.3.20"),
    "os-2.19-root.json": ("os_root_distribution", "opensearch", "confirmed", "2.19.8"),
    "solr-9.11-system-info.json": ("solr_system_info", "solr", "confirmed", "9.11.0"),
    "solr-10.1-system-info.json": ("solr_system_info", "solr", "confirmed", "10.1.0"),
    # Recognised, then classified unsupported by its range (lot L2-S-b).
    "solr-8.11-system-info.json": ("solr_system_info", "solr", "confirmed", "8.11.4"),
    "sru-1.2-explain.xml": ("sru_explain", "sru", "protocol_recognized", "1.2"),
    # Recorded from a real SRU server (lot L5-a); the software is never named.
    "sru-zebra-2.2.7-explain.xml": ("sru_explain", "sru", "protocol_recognized", "1.2"),
}


def _resp(path: Path, status: int = 200) -> Response:
    return Response(status, {}, path.read_bytes())


def _silene_identify(client: TestClient) -> bytes:
    cfg = container.config_manager.config
    cfg.oai.enabled = True
    cfg.oai.datestamp_field = "modified"
    cfg.oai.repository_identifier = "repo.example.org"
    cfg.oai.admin_email = "oai@example.org"
    cfg.oai.direct_completeness_acknowledged = True
    cfg.publication.anonymous_capabilities = ["search", "oai"]
    resp = client.get("/v1/oai", params={"verb": "Identify"})
    assert resp.status_code == 200, resp.text
    return resp.content


@pytest.mark.parametrize("name", sorted(POSITIVES))
def test_each_positive_is_recognised_by_its_own_signature_only(name: str) -> None:
    signature, product, cls, version = POSITIVES[name]
    resp = _resp(CORPUS / name)
    finding = classify(signature, resp)
    assert finding is not None
    assert (finding.product, finding.detection_class, finding.version) == (product, cls, version)
    for other in DETECTORS:
        if other != signature:
            assert classify(other, resp) is None, (name, other)


def test_silene_oai_identify_is_a_recognised_protocol(client: TestClient) -> None:
    resp = Response(200, {}, _silene_identify(client))
    finding = classify("oai_identify", resp)
    assert finding is not None and finding.product == "oai-pmh"
    assert finding.detection_class == "protocol_recognized"
    # ``koha_oai_identify`` reads any valid Identify: its proof is the path
    # it is probed on, Koha's own ``/cgi-bin/koha/oai.pl`` (CON-04, lot
    # L5-d), never Silene's ``/oai``. Its own corpus is in test_v1_l5d_koha.
    # ``atom_oai_identify`` likewise (lot L5-g): AtoM's ``/;oai``, and it is
    # never enough alone (the EAD export proves AtoM, test_v1_l5g_atom).
    path_scoped = {"oai_identify", "koha_oai_identify", "atom_oai_identify"}
    assert all(classify(s, resp) is None for s in DETECTORS if s not in path_scoped)


def test_zero_false_positives_on_the_negative_corpus() -> None:
    negatives = sorted((CORPUS / "negative").iterdir())
    assert len(negatives) >= 16
    # Solr lookalikes (lot L2-S-b) are part of the corpus.
    assert sum(p.name.startswith(("solr-", "lucene-")) for p in negatives) >= 7
    hits = [
        (path.name, signature)
        for path in negatives
        for signature in DETECTORS
        if classify(signature, _resp(path)) is not None
    ]
    assert hits == []


@pytest.mark.parametrize("status", [401, 403, 404, 500, 302])
def test_a_refusal_or_error_is_never_evidence_of_a_product(status: int) -> None:
    resp = _resp(CORPUS / "es-8.15-root.json", status)
    assert all(classify(s, resp) is None for s in DETECTORS)


# ---------------------------------------------------------------------------
# Address normalisation (§6.2 step 1) and credentials (CON-05)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "url", "loopback"),
    [
        ("catalogue.example.org/koha/", "https://catalogue.example.org/koha", False),
        ("search.example.org:9200", "https://search.example.org:9200", False),
        ("localhost:9200", "http://localhost:9200", True),
        ("127.0.0.1:9200/es", "http://127.0.0.1:9200/es", True),
        ("http://es.internal:9200", "http://es.internal:9200", False),
        ("  https://Example.org/oai  ", "https://example.org/oai", False),
        ("http://[::1]:9200", "http://[::1]:9200", True),
    ],
)
def test_addresses_are_normalised(raw: str, url: str, loopback: bool) -> None:
    target = normalize_target(raw)
    assert (target.url, target.loopback) == (url, loopback)


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "ftp://example.org",
        "https://user:secret@example.org",
        "https://example.org/oai?token=secret",
        "https://example.org/#frag",
        "https://exa mple.org:99999",
    ],
)
def test_unsafe_or_invalid_addresses_are_refused(raw: str) -> None:
    with pytest.raises(ConnectorError) as excinfo:
        normalize_target(raw)
    assert excinfo.value.kind == "invalid_configuration"
    assert "secret" not in excinfo.value.message


def test_credentials_only_over_https_or_loopback() -> None:
    require_safe_credential_transport("https://es.example.org", has_credentials=True)
    require_safe_credential_transport("http://127.0.0.1:9200", has_credentials=True)
    require_safe_credential_transport("http://localhost:9200", has_credentials=True)
    require_safe_credential_transport("http://es.internal:9200", has_credentials=False)
    for url in ("http://es.internal:9200", "http://172.18.0.2:9200", "http://elasticsearch:9200"):
        with pytest.raises(ConnectorError):
            require_safe_credential_transport(url, has_credentials=True)


# ---------------------------------------------------------------------------
# Probing: budget, no credentials, same origin, evidence without bodies
# ---------------------------------------------------------------------------


def _serving(routes: dict[str, tuple[int, bytes]], seen: list[httpx.Request]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        key = request.url.path + (f"?{request.url.query.decode()}" if request.url.query else "")
        status, body = routes.get(key, (404, b"not found"))
        return httpx.Response(status, content=body)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_detect_confirms_elasticsearch_with_evidence_and_no_credentials() -> None:
    seen: list[httpx.Request] = []
    body = (CORPUS / "es-8.15-root.json").read_bytes()
    with _serving({"/": (200, body)}, seen) as client:
        result = detect("http://127.0.0.1:9200", client=client)
    assert result.detection_class == "confirmed"
    assert result.best is not None and result.best.product == "elasticsearch"
    assert result.best.version == "8.15.3"
    assert all("authorization" not in r.headers for r in seen)
    assert {r.url.host for r in seen} == {"127.0.0.1"}
    stored = [ev.as_dict() for ev in result.evidence]
    assert any(ev["signature"] == "es_root_version" and ev["status"] == 200 for ev in stored)
    assert "x7jsw6xbS5a5gclg7QDTRw" not in repr(stored)  # no response body kept


def test_detect_keeps_the_installation_sub_path_and_never_invents_urls() -> None:
    seen: list[httpx.Request] = []
    with _serving({}, seen) as client:
        detect("https://catalogue.example.org/koha", client=client)
    paths = {r.url.path for r in seen}
    assert all(p.startswith("/koha") for p in paths), paths
    # OAI and SRU are asked on the given address itself, not on a guessed path.
    assert any(r.url.params.get("verb") == "Identify" and r.url.path == "/koha" for r in seen)


def test_an_unsupported_version_is_classified_as_such() -> None:
    body = (CORPUS / "es-8.15-root.json").read_text().replace("8.15.3", "9.1.0")
    with _serving({"/": (200, body.encode())}, []) as client:
        result = detect("http://127.0.0.1:9200", client=client)
    assert result.detection_class == "unsupported"


def test_auth_required_is_reported_without_naming_a_product() -> None:
    with _serving({"/": (401, b"")}, []) as client:
        result = detect("https://es.example.org", client=client)
    assert result.detection_class == "auth_required"
    assert result.candidates == ()


def test_an_html_page_naming_every_product_is_unknown() -> None:
    page = (CORPUS / "negative" / "html-mentions-products.html").read_bytes()
    routes = {"/": (200, page), "?verb=Identify": (200, page)}
    with _serving(routes, []) as client:
        result = detect("https://library.example.org", client=client)
    assert result.detection_class == "unknown" and result.candidates == ()


def test_request_budget_is_enforced() -> None:
    seen: list[httpx.Request] = []
    with _serving({}, seen) as client:
        result = detect("https://x.example.org", client=client, budget=ProbeBudget(max_requests=2))
    assert len(seen) == result.requests_made == 2
    assert result.budget_exhausted


def test_concurrency_and_deadline_are_enforced_against_a_slow_server() -> None:
    active = 0
    peak = 0
    lock = threading.Lock()

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        try:
            time.sleep(0.3)
        finally:
            with lock:
                active -= 1
        return httpx.Response(404)

    budget = ProbeBudget(max_requests=16, concurrency=2, per_request_seconds=2.0, total_seconds=0.5)
    started = time.monotonic()
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = detect("https://slow.example.org", client=client, budget=budget)
    elapsed = time.monotonic() - started
    assert peak <= 2
    assert elapsed < 2.0
    assert result.detection_class == "unknown"
    assert any(ev.note == "deadline" for ev in result.evidence) or any(
        "deadline" in n for n in result.notes
    )


def test_budget_defaults_and_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    assert ProbeBudget() == ProbeBudget(16, 4, 2.0, 10.0)
    monkeypatch.setenv("SILENE_DISCOVERY_MAX_REQUESTS", "8")
    monkeypatch.setenv("SILENE_DISCOVERY_DEADLINE", "20")
    budget = ProbeBudget.from_env()
    assert (budget.max_requests, budget.total_seconds) == (8, 20.0)
    monkeypatch.setenv("SILENE_DISCOVERY_CONCURRENCY", "-1")
    with pytest.raises(ConnectorError):
        ProbeBudget.from_env()


def test_redirects_are_not_followed() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(302, headers={"location": "https://elsewhere.example.org/"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = detect("https://x.example.org", client=client)
    assert {r.url.host for r in seen} == {"x.example.org"}
    assert result.detection_class == "unknown"


def test_identify_endpoint_is_admin_only_and_returns_evidence(
    client: TestClient, admin_headers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.connectors.detection as detection_mod

    body = (CORPUS / "os-2.19-root.json").read_bytes()
    real_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda r: (
                httpx.Response(200, content=body) if r.url.path == "/" else httpx.Response(404)
            )
        )
    )
    real_detect = detection_mod.detect
    monkeypatch.setattr(
        detection_mod, "detect", lambda url, **kw: real_detect(url, client=real_client, **kw)
    )
    assert client.post("/admin/v1/setup/identify", json={"url": "x"}).status_code == 401
    resp = client.post(
        "/admin/v1/setup/identify", json={"url": "localhost:9202"}, headers=admin_headers
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["url"] == "http://localhost:9202"
    assert data["class"] == "confirmed"
    assert data["candidates"][0] == {
        "product": "opensearch",
        "class": "confirmed",
        "version": "2.19.8",
    }
    bad = client.post(
        "/admin/v1/setup/identify",
        json={"url": "https://u:p@example.org"},
        headers=admin_headers,
    )
    assert bad.status_code == 502 and bad.json()["error"]["code"] == "invalid_configuration"
    real_client.close()


# ---------------------------------------------------------------------------
# Solr (lot L2-S-b): /solr/admin/info/system, its version, no lookalike
# ---------------------------------------------------------------------------

SOLR_INFO = "/solr/admin/info/system"


@pytest.mark.parametrize(
    ("fixture", "version"),
    [("solr-9.11-system-info.json", "9.11.0"), ("solr-10.1-system-info.json", "10.1.0")],
)
def test_detect_confirms_solr_with_the_version_of_its_system_information(
    fixture: str, version: str
) -> None:
    seen: list[httpx.Request] = []
    body = (CORPUS / fixture).read_bytes()
    with _serving({SOLR_INFO: (200, body)}, seen) as client:
        result = detect("http://127.0.0.1:8983", client=client)
    assert result.detection_class == "confirmed"
    assert result.best is not None
    assert (result.best.product, result.best.version) == ("solr", version)
    (proof,) = [ev for ev in result.evidence if ev.signature == "solr_system_info"]
    assert (proof.path, proof.status, proof.version) == (SOLR_INFO, 200, version)
    # One probe of the Solr path, within the budget, without credentials.
    assert [r.url.path for r in seen].count(SOLR_INFO) == 1
    assert len(seen) == result.requests_made <= ProbeBudget().max_requests
    assert all("authorization" not in r.headers for r in seen)
    assert "solr_home" not in repr([ev.as_dict() for ev in result.evidence])


def test_solr_8_is_recognised_but_unsupported() -> None:
    body = (CORPUS / "solr-8.11-system-info.json").read_bytes()
    with _serving({SOLR_INFO: (200, body)}, []) as client:
        result = detect("http://127.0.0.1:8983", client=client)
    assert result.detection_class == "unsupported"
    assert result.best is not None and result.best.version == "8.11.4"


def test_solr_cloud_and_snapshot_builds_are_solr() -> None:
    doc = json.loads((CORPUS / "solr-9.11-system-info.json").read_text())
    doc["mode"] = "solrcloud"
    doc["lucene"]["solr-spec-version"] = "9.12.0-SNAPSHOT"
    finding = classify("solr_system_info", Response(200, {}, json.dumps(doc).encode()))
    assert finding is not None and finding.detection_class == "confirmed"
    assert finding.version == "9.12.0-SNAPSHOT"
    doc["lucene"]["solr-spec-version"] = "nightly"
    finding = classify("solr_system_info", Response(200, {}, json.dumps(doc).encode()))
    assert finding is not None and (finding.detection_class, finding.version) == (
        "probable",
        None,
    )


def test_the_solr_system_information_elsewhere_than_its_path_proves_nothing() -> None:
    """A lookalike: the Solr body served at the root, nothing at the Solr path."""
    body = (CORPUS / "solr-9.11-system-info.json").read_bytes()
    with _serving({"/": (200, body), "?verb=Identify": (200, body)}, []) as client:
        result = detect("http://127.0.0.1:8983", client=client)
    assert result.detection_class == "unknown" and result.candidates == ()


@pytest.mark.parametrize(
    "name",
    [
        "solr-select-response.json",
        "solr-cores-status.json",
        "solr-admin-ui.html",
        "lucene-keys-elsewhere.json",
        "solr-error-envelope.json",
    ],
)
def test_solr_answers_that_are_not_its_system_information_are_unknown(name: str) -> None:
    body = (CORPUS / "negative" / name).read_bytes()
    with _serving({SOLR_INFO: (200, body)}, []) as client:
        result = detect("http://127.0.0.1:8983", client=client)
    assert result.detection_class == "unknown", name


def test_a_protected_solr_is_auth_required_without_a_product() -> None:
    with _serving({SOLR_INFO: (401, b"")}, []) as client:
        result = detect("https://solr.example.org", client=client)
    assert result.detection_class == "auth_required" and result.candidates == ()


def test_the_solr_probe_stays_under_the_installation_path() -> None:
    seen: list[httpx.Request] = []
    with _serving({}, seen) as client:
        detect("https://search.example.org/proxy", client=client)
    assert "/proxy/solr/admin/info/system" in {r.url.path for r in seen}
