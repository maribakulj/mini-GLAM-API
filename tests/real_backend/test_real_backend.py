"""End-to-end tests against a real search backend (audit 2026-12 P4.1, phase 2 R2.17).

Everything else in the suite runs against ``FakeAdapter`` or
``httpx.MockTransport``, which is how the original audit found request
shapes that a real cluster rejects. These tests only run when
``SILENE_IT_BACKEND_URL`` points at a disposable cluster (security disabled).
CI runs them once per supported backend version (the ``integration``
matrix); ``SILENE_IT_EXPECT_VERSION`` makes the run fail if the cluster is
not the version the matrix announces:

    SILENE_IT_BACKEND_URL=http://localhost:9200 SILENE_IT_BACKEND_TYPE=opensearch \
    SILENE_IT_EXPECT_VERSION=2.19 pytest -m integration --no-cov tests/real_backend

    SILENE_IT_BACKEND_URL=http://localhost:8983 SILENE_IT_BACKEND_TYPE=solr \
    SILENE_IT_EXPECT_VERSION=9.11 pytest -m integration --no-cov tests/real_backend

``SILENE_IT_ES_URL`` is accepted as an alias of ``SILENE_IT_BACKEND_URL``. Each
run creates its own indices (Solr: cores, from the configset in
``tests/real_backend/solr``) through the per-engine harness of
``_engines.py`` and deletes them afterwards. A test that exercises a
behaviour one engine family lacks is marked so, with the reason.
"""

from __future__ import annotations

import contextlib
import os
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.adapters.factory import build_adapter
from app.config.models import AppConfig, FieldMapping
from app.dependencies import container
from app.mappers.schema_mapper import SchemaMapper
from app.publication.models import FieldUsage
from app.query_policy.engine import QueryPolicyEngine
from tests._xsd import xsd_errors
from tests.real_backend._engines import (
    BACKEND_TYPE,
    BACKEND_URL,
    SEARCH_ENGINES,
    disposable,
    harness,
    only_on,
)

EXPECTED_VERSION = os.getenv("SILENE_IT_EXPECT_VERSION", "")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not BACKEND_URL, reason="SILENE_IT_BACKEND_URL not set (needs a real backend)"
    ),
]

_OAI = "{http://www.openarchives.org/OAI/2.0/}"

_MAPPING = {
    "mappings": {
        "properties": {
            "id": {"type": "keyword"},
            "type": {"type": "keyword"},
            "title": {"type": "text", "fields": {"keyword": {"type": "keyword"}}},
            "description": {"type": "text"},
            "creator_csv": {"type": "text"},
            "subject": {"type": "keyword"},
            "date": {
                "properties": {
                    "start": {"type": "date"},
                    "end": {"type": "date"},
                    "display": {"type": "keyword"},
                }
            },
            "modified": {"type": "date"},
        }
    }
}

# Ids that used to break URL building or path handling (audit C2).
_TRICKY_IDS = ["a/b?c=d#e", "..", "x%2F..%2F_search", "café ñ"]


def _docs() -> list[dict[str, Any]]:
    docs: list[dict[str, Any]] = []
    for i in range(30):
        year = 1800 + i * 5
        docs.append(
            {
                "id": f"rec-{i:03d}",
                "type": "map" if i % 3 == 0 else "book",
                "title": f"Title {chr(65 + (29 - i) % 26)}{i:03d}",
                "description": "atlas of the coast" if i % 3 == 0 else "a printed book",
                "creator_csv": "Doe, J.;Roe, R.",
                "subject": ["geography"] if i % 3 == 0 else ["literature"],
                "date": {
                    "start": f"{year}-01-01",
                    "end": f"{year + 2}-12-31",
                    "display": str(year),
                },
                "modified": f"2024-0{1 + i % 9}-1{i % 9}T10:00:00+02:00",
            }
        )
    for j, rid in enumerate(_TRICKY_IDS):
        docs.append({"id": rid, "type": "book", "title": f"Tricky {j}", "subject": ["edge"]})
    return docs


@pytest.fixture(scope="module")
def es_index() -> Iterator[str]:
    """The suite's index (Solr: core), seeded through the engine harness."""
    with disposable("silene-it", _MAPPING, _docs()) as index:
        yield index


# The disposable index holds public test records only: it is declared a
# verified public surface. The canary suite (test_publication_canary.py)
# exercises the field predicate on records that must stay hidden.
VISIBLE = {
    "strategy": "verified_public_surface",
    "evidence": "disposable integration index holding public test records only",
}


def _config(index: str, **publication: Any) -> AppConfig:
    defaults = AppConfig().model_dump(mode="python")
    mapping = {
        **defaults["mapping"],
        "subjects": {"source": "subject", "mode": "direct"},
        "timestamps.updated_at": {"source": "modified"},
        **{
            f"date.{p}": {"source": f"date.{p}", "mode": "direct"}
            for p in ("display", "start", "end")
        },
    }
    fields = {
        **defaults["publication"]["fields"],
        "subjects": {"display": True, "filter": True, "facet": True},
        "date": {"display": True, "filter": True, "sort": True},
        "timestamps": {"display": True},
    }
    block = {
        "status": "public",
        "scope": {"visibility": VISIBLE},
        "fields": fields,
        "anonymous_capabilities": ["search", "oai"],
        **publication,
    }
    cfg = AppConfig.model_validate(
        {
            "backend": {"type": BACKEND_TYPE, "url": BACKEND_URL, "index": index, "max_retries": 0},
            "mapping": mapping,
            "publication": block,
            "query_fields": {"fields": {"title": "title.keyword"}},
            "oai": {
                "enabled": True,
                "datestamp_field": "modified",
                "repository_identifier": "it.example.org",
                "admin_email": "it@example.org",
                "direct_completeness_acknowledged": True,
            },
        }
    )
    cfg.profiles[cfg.security_profile].page_size_max = 10
    cfg.profiles[cfg.security_profile].page_size_default = 10
    cfg.profiles[cfg.security_profile].allow_empty_query = True
    return cfg


def _scope(cfg: AppConfig) -> Any:
    from app.publication.policy import PublicationPolicy

    return PublicationPolicy(cfg).scope()


@pytest.fixture
def live(es_index: str) -> Iterator[TestClient]:
    """Point the (per-test reset) container at the real cluster."""
    from app.main import app

    cfg = _config(es_index)
    container.config = cfg
    container.adapter = build_adapter(cfg)
    container.mapper = SchemaMapper(cfg)
    container.policy = QueryPolicyEngine(cfg)
    with TestClient(app) as client:
        yield client


def test_backend_is_the_announced_distribution_and_version(es_index: str) -> None:
    """The matrix tests what the README announces, not whatever was pulled."""
    detected = build_adapter(_config(es_index)).detect()
    version = detected["version"]
    distribution = version.get("distribution") or "elasticsearch"
    assert distribution == BACKEND_TYPE
    if EXPECTED_VERSION:
        assert str(version["number"]).startswith(EXPECTED_VERSION + "."), version


def test_readiness_is_about_the_configured_index(es_index: str) -> None:
    cfg = _config(es_index)
    assert build_adapter(cfg).ready() is True
    cfg.backend.index = f"{es_index}-absent"
    assert build_adapter(cfg).ready() is False


def test_the_other_backend_type_is_refused(es_index: str) -> None:
    """L0-bis: an OpenSearch is not accepted as an Elasticsearch, nor the reverse."""
    from app.errors import AppError

    cfg = _config(es_index)
    cfg.backend.type = "opensearch" if BACKEND_TYPE == "elasticsearch" else "elasticsearch"
    with pytest.raises(AppError) as excinfo:
        build_adapter(cfg).detect()
    if BACKEND_TYPE == "solr":
        # An Elasticsearch adapter never accepts a Solr; naming the product
        # it found is the registry detection's job (lot L2-S-b).
        assert excinfo.value.code != "ok"
    else:
        assert excinfo.value.code == "unsupported_backend"


def test_search_full_text_and_facets(live: TestClient) -> None:
    resp = live.get("/v1/search", params=[("q", "atlas"), ("facet", "type"), ("facet", "subject")])
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 10
    assert body["facets"]["type"] == {"map": 10}
    assert body["facets"]["subject"] == {"geography": 10}


def test_filters_and_keyword_sort(live: TestClient) -> None:
    resp = live.get("/v1/search", params={"type": "map", "sort": "title_asc", "page_size": 10})
    assert resp.status_code == 200, resp.text
    titles = [r["title"] for r in resp.json()["results"]]
    assert len(titles) == 10
    assert titles == sorted(titles)


def test_date_sort_and_interval_filter(live: TestClient) -> None:
    resp = live.get(
        "/v1/search",
        params={"sort": "date_desc", "date_from": "1900", "date_to": "1920", "page_size": 10},
    )
    assert resp.status_code == 200, resp.text
    ids = [r["id"] for r in resp.json()["results"]]
    # [start, start+2y] overlaps [1900, 1920]: years 1900..1920 → i = 20..24.
    assert ids == [f"rec-{i:03d}" for i in (24, 23, 22, 21, 20)]


# Starlette's TestClient unquotes the already-decoded path a second time
# (uvicorn decodes raw_path once), so ids holding a literal ``%`` cannot be
# exercised through it; the adapter-level lookup below covers them.
@pytest.mark.parametrize("record_id", [i for i in _TRICKY_IDS if "%" not in i])
def test_record_lookup_with_tricky_ids(live: TestClient, record_id: str) -> None:
    from urllib.parse import quote

    # Dots are percent-encoded too, or clients collapse ``..`` segments.
    resp = live.get(f"/v1/records/{quote(record_id, safe='').replace('.', '%2E')}")
    assert resp.status_code == 200, resp.text
    assert resp.json()["id"] == record_id


@pytest.mark.parametrize("record_id", _TRICKY_IDS)
def test_adapter_get_record_with_tricky_ids(es_index: str, record_id: str) -> None:
    cfg = _config(es_index)
    doc = build_adapter(cfg).get_record(record_id, _scope(cfg))
    assert doc is not None and doc["id"] == record_id


def test_missing_record_is_404(live: TestClient) -> None:
    assert live.get("/v1/records/does-not-exist").status_code == 404


def test_oai_list_identifiers_follows_resumption_tokens(live: TestClient) -> None:
    seen: list[str] = []
    params: dict[str, str] = {"verb": "ListIdentifiers", "metadataPrefix": "oai_dc"}
    for _ in range(10):
        resp = live.get("/v1/oai", params=params)
        assert resp.status_code == 200, resp.text
        assert xsd_errors(resp.text) == []
        root = ET.fromstring(resp.text)
        assert root.find(f"{_OAI}error") is None, resp.text
        seen += [e.text or "" for e in root.iter(f"{_OAI}identifier")]
        token = root.find(f"{_OAI}ListIdentifiers/{_OAI}resumptionToken")
        if token is None or not (token.text or ""):
            break
        params = {"verb": "ListIdentifiers", "resumptionToken": token.text or ""}
    # The tricky-id documents carry no datestamp: not harvested (DP-2).
    assert len(seen) == len([d for d in _docs() if "modified" in d])
    assert len(set(seen)) == len(seen)


def test_oai_get_record_datestamp_is_utc(live: TestClient) -> None:
    resp = live.get(
        "/v1/oai",
        params={
            "verb": "GetRecord",
            "metadataPrefix": "oai_dc",
            "identifier": "oai:it.example.org:rec-001",
        },
    )
    root = ET.fromstring(resp.text)
    stamp = root.find(f"{_OAI}GetRecord/{_OAI}record/{_OAI}header/{_OAI}datestamp")
    assert stamp is not None
    assert stamp.text == "2024-02-11T08:00:00Z"


def _harvest_ids(live: TestClient, **params: str) -> list[str]:
    query = {"verb": "ListIdentifiers", "metadataPrefix": "oai_dc", **params}
    seen: list[str] = []
    while True:
        resp = live.get("/v1/oai", params=query)
        assert resp.status_code == 200, resp.text
        assert xsd_errors(resp.text) == []
        root = ET.fromstring(resp.text)
        error = root.find(f"{_OAI}error")
        if error is not None:
            assert error.get("code") == "noRecordsMatch", resp.text
            return seen
        seen += [(e.text or "").rsplit(":", 1)[-1] for e in root.iter(f"{_OAI}identifier")]
        token = root.find(f"{_OAI}ListIdentifiers/{_OAI}resumptionToken")
        if token is None or not token.text:
            return seen
        query = {"verb": "ListIdentifiers", "resumptionToken": token.text}


def test_oai_incremental_harvest_returns_exactly_the_modified_record(
    live: TestClient, es_index: str
) -> None:
    """Phase 2, R2.10: full harvest, one modification, ``from=`` harvest."""
    import time
    from datetime import datetime, timezone

    full = _harvest_ids(live)
    assert len(full) == 30
    start = datetime.now(timezone.utc).replace(microsecond=0)
    original = next(d for d in _docs() if d["id"] == "rec-029")["modified"]
    engine = harness()
    try:
        engine.update(es_index, "rec-029", {"modified": start.isoformat()})
        time.sleep(1.1)  # the frozen upper bound is the start of the current second
        since = start.strftime("%Y-%m-%dT%H:%M:%SZ")
        assert _harvest_ids(live, **{"from": since}) == ["rec-029"]
        day = start.strftime("%Y-%m-%d")
        assert _harvest_ids(live, **{"from": day}) == ["rec-029"]
        assert sorted(_harvest_ids(live, until="2024-12-31")) == sorted(
            i for i in full if i != "rec-029"
        )
    finally:
        engine.update(es_index, "rec-029", {"modified": original})


def test_oai_identify_reports_the_real_earliest_datestamp(live: TestClient) -> None:
    resp = live.get("/v1/oai", params={"verb": "Identify"})
    assert xsd_errors(resp.text) == []
    earliest = ET.fromstring(resp.text).find(f".//{_OAI}earliestDatestamp")
    assert earliest is not None and earliest.text == "2024-01-10T08:00:00Z"


def test_external_write_is_visible_to_a_revalidating_client(
    live: TestClient, es_index: str
) -> None:
    """Phase 2, R2.11: an ES write made outside Silene defeats the old 304."""
    path = "/v1/records/rec-007"
    first = live.get(path)
    etag = first.headers["ETag"]
    assert live.get(path, headers={"If-None-Match": etag}).status_code == 304
    original = first.json()["title"]
    engine = harness()
    try:
        engine.update(es_index, "rec-007", {"title": "Changed outside Silene"})
        after = live.get(path, headers={"If-None-Match": etag})
        assert after.status_code == 200
        assert after.json()["title"] == "Changed outside Silene"
        search = live.get("/v1/search", params={"q": "Changed"})
        assert [r["id"] for r in search.json()["results"]] == ["rec-007"]
    finally:
        engine.update(es_index, "rec-007", {"title": original})


# Solr's uniqueKey is a schema field every document stores: an identifier
# that exists only in the engine's own ``_id`` has no Solr equivalent.
_ID_ONLY_IN_ENGINE = "identifier only in the engine's _id (Solr stores its uniqueKey)"


@pytest.fixture
def id_only(es_index: str) -> Iterator[TestClient]:
    """Phase 2, R2.15: an index whose identifier exists only in ``_id``."""
    from app.main import app

    index = f"{es_index}-idonly"
    mapping = {
        "mappings": {
            "properties": {
                "type": {"type": "keyword"},
                "title": {"type": "text"},
                "date": {"properties": {"start": {"type": "date"}}},
                "modified": {"type": "date"},
            }
        }
    }
    engine = harness()
    engine.create(index, mapping)
    try:
        for i in range(3):
            engine.put(
                index,
                f"ark:%2F12148%2Fbtv{i}",
                {
                    "type": "map",
                    "title": f"Carte {i}",
                    "date": {"start": f"190{i}-01-01"},
                    "modified": "2024-03-01T00:00:00Z",
                },
            )
        engine.refresh(index)
        cfg = _config(index)
        cfg.query_fields.fields = {}
        container.config = cfg
        container.adapter = build_adapter(cfg)
        container.mapper = SchemaMapper(cfg)
        container.policy = QueryPolicyEngine(cfg)
        with TestClient(app) as client:
            yield client
    finally:
        engine.delete(index)


@only_on(*SEARCH_ENGINES, reason=_ID_ONLY_IN_ENGINE)
def test_id_only_index_search_sort_and_lookup(id_only: TestClient) -> None:
    for sort in ("relevance", "date_desc"):
        resp = id_only.get("/v1/search", params={"q": "carte", "sort": sort})
        assert resp.status_code == 200, resp.text
        ids = sorted(r["id"] for r in resp.json()["results"])
        assert ids == [f"ark:/12148/btv{i}" for i in range(3)]
    resp = id_only.get("/v1/records/ark:%2F12148%2Fbtv1")
    assert resp.status_code == 200, resp.text
    assert resp.json()["id"] == "ark:/12148/btv1"


@only_on(*SEARCH_ENGINES, reason=_ID_ONLY_IN_ENGINE)
def test_id_only_index_refuses_oai_explicitly(id_only: TestClient) -> None:
    resp = id_only.get("/v1/oai", params={"verb": "ListRecords", "metadataPrefix": "oai_dc"})
    assert resp.status_code == 500
    assert resp.json()["error"]["code"] == "invalid_configuration"


def test_capability_check_against_real_mappings(es_index: str) -> None:
    """Phase 2, R2.16: ``_field_caps`` verdicts on a real index."""
    from app.admin_ui.capability_check import check_capabilities

    cfg = _config(es_index)
    cfg.oai.enabled = False
    adapter = build_adapter(cfg)
    assert [i for i in check_capabilities(cfg, adapter) if i.blocking] == []

    # ``title_asc`` now sorts on the text field; the ``subject`` facet reads
    # a text field; the ``language`` filter and a searched field are absent.
    cfg.query_fields.fields = {"subject": "creator_csv", "language": "nowhere"}
    cfg.mapping["languages"] = FieldMapping(source="nowhere", mode="direct")
    cfg.mapping["description"] = FieldMapping(source="missing_text", mode="direct")
    cfg.publication.fields["languages"] = FieldUsage(display=True, filter=True, facet=True)
    found = {(i.field, i.problem) for i in check_capabilities(cfg, adapter) if i.blocking}
    # Solr explains it in its own words (docValues, lot L2-S-b).
    unsortable = "solr_not_sortable" if BACKEND_TYPE == "solr" else "not_sortable"
    assert found == {
        ("title", unsortable),
        ("creator_csv", unsortable),
        ("nowhere", "absent"),
        ("missing_text", "absent"),
    }


@only_on("solr", reason="multi-valued fields are reported by Solr's schema only")
def test_a_sort_on_a_multi_valued_solr_field_is_refused(es_index: str) -> None:
    """Lot L2-S-b: refused, where the real Solr would order on min/max silently."""
    from app.admin_ui.capability_check import check_capabilities

    cfg = _config(es_index)
    cfg.oai.enabled = False
    cfg.publication.fields["subjects"] = FieldUsage(display=True, facet=True, sort=True)
    adapter = build_adapter(cfg)
    issues = [i for i in check_capabilities(cfg, adapter) if i.field == "subject"]
    assert issues and {(i.problem, i.blocking) for i in issues} == {("multi_valued", True)}
    # The facet on the same multi-valued field is fine.
    assert not any(i.usage.startswith("Facet") for i in issues)
    # Why: Solr itself accepts the sort, on each record's smallest value.
    with httpx.Client(base_url=BACKEND_URL, timeout=30) as solr:
        silent = solr.get(f"/solr/{es_index}/select", params={"q": "*:*", "sort": "subject asc"})
    assert silent.status_code == 200


@only_on(*SEARCH_ENGINES, reason=_ID_ONLY_IN_ENGINE)
def test_capability_check_on_id_only_index(id_only: TestClient) -> None:
    from app.admin_ui.capability_check import check_capabilities

    cfg = container.config_manager.config
    # This index holds a type, a title, a date and a datestamp only.
    for name in ("subjects", "description", "creators"):
        cfg.publication.fields[name] = FieldUsage(display=True)
    cfg.publication.fields["title"] = FieldUsage(display=True, search=True)
    issues = check_capabilities(cfg, container.adapter)
    assert ("id", "absent", True) in {(i.field, i.problem, i.blocking) for i in issues}  # OAI on
    cfg.oai.enabled = False
    issues = check_capabilities(cfg, container.adapter)
    assert [(i.field, i.problem) for i in issues if i.blocking] == []
    assert ("id", "tiebreaker_absent") in {(i.field, i.problem) for i in issues}


def test_tricky_ids_through_a_real_uvicorn_process(es_index: str, tmp_path: Any) -> None:
    """Phase 2, R2.18: raw HTTP → uvicorn → real backend, no TestClient."""
    from urllib.parse import quote

    from tests._uvicorn import raw_get, running_app

    cfg = _config(es_index)
    with running_app(cfg, tmp_path / "home") as port:
        for record_id in _TRICKY_IDS:
            raw = "/v1/records/" + quote(record_id, safe="").replace(".", "%2E")
            status, body = raw_get(port, raw)
            assert status == 200, (record_id, body)
            assert body["id"] == record_id
        status, body = raw_get(port, "/v1/search?q=" + quote("café"))
        assert status == 200, body


@contextlib.contextmanager
def _live_index(
    es_index: str, suffix: str, mapping: dict[str, Any], docs: dict[str, dict[str, Any]]
) -> Iterator[TestClient]:
    """A throwaway index holding ``docs``, served with ``page_size_max`` 1."""
    from app.main import app
    from app.rate_limit.limiter import InMemoryRateLimiter

    index = f"{es_index}-{suffix}"
    engine = harness()
    engine.create(index, mapping)
    try:
        for doc_id, doc in docs.items():
            engine.put(index, doc_id, doc)
        engine.refresh(index)
        cfg = _config(index)
        cfg.profiles[cfg.security_profile].page_size_max = 1
        container.config = cfg
        container.adapter = build_adapter(cfg)
        container.mapper = SchemaMapper(cfg)
        container.policy = QueryPolicyEngine(cfg)
        container.rate_limiter = InMemoryRateLimiter(max_requests=1000, window_seconds=60)
        with TestClient(app) as client:
            yield client
    finally:
        engine.delete(index)


@only_on(
    *SEARCH_ENGINES,
    reason="documents without the tie-breaker field; Solr requires its uniqueKey (id), "
    "the tie-breaker here, on every document",
)
def test_records_without_a_tiebreaker_value_never_break_the_harvest(es_index: str) -> None:
    """Review finding 2: 4 of 6 records lack the tie-breaker value."""
    docs: dict[str, dict[str, Any]] = {}
    for i in range(6):
        docs[f"d{i}"] = {"type": "book", "modified": "2024-01-01T00:00:00Z"}
        if i < 2:
            docs[f"d{i}"]["id"] = f"k{i}"
    with _live_index(es_index, "mixed", _MAPPING, docs) as client:
        assert _harvest_ids(client) == ["k0", "k1"]


@only_on(*SEARCH_ENGINES, reason="the date_nanos field type")
def test_date_nanos_datestamp_is_refused_instead_of_listing_nothing(es_index: str) -> None:
    """Review finding 3: a date_nanos datestamp used to give noRecordsMatch."""
    mapping = {
        "mappings": {
            "properties": {
                "id": {"type": "keyword"},
                "type": {"type": "keyword"},
                "modified": {"type": "date_nanos"},
            }
        }
    }
    docs = {
        f"r{i}": {
            "id": f"r{i}",
            "type": "book",
            "modified": f"2024-01-0{i + 1}T00:00:00.123456789Z",
        }
        for i in range(3)
    }
    with _live_index(es_index, "nanos", mapping, docs) as client:
        response = client.get(
            "/v1/oai", params={"verb": "ListIdentifiers", "metadataPrefix": "oai_dc"}
        )
        assert response.status_code == 500
        assert response.json()["error"]["code"] == "invalid_configuration"


@only_on(*SEARCH_ENGINES, reason="an _id generated by the engine, apart from the id field")
def test_record_with_a_generated_underscore_id_is_found_by_its_published_id(
    es_index: str,
) -> None:
    """Review finding 4: an external indexer let the backend pick ``_id``."""
    record = {"id": "rec-1", "type": "book", "title": "Atlas", "modified": "2024-01-01T00:00:00Z"}
    with _live_index(es_index, "auto", _MAPPING, {"Xy12generated": record}) as client:
        search = client.get("/v1/search", params={"q": "Atlas", "page_size": 1}).json()
        assert [r["id"] for r in search["results"]] == ["rec-1"]
        assert client.get("/v1/records/rec-1").json()["id"] == "rec-1"
        assert client.get("/v1/records/Xy12generated").status_code == 404
        listed = client.get(
            "/v1/oai", params={"verb": "ListIdentifiers", "metadataPrefix": "oai_dc"}
        ).text
        identifier = ET.fromstring(listed).find(".//{*}header/{*}identifier")
        assert identifier is not None and identifier.text
        got = client.get(
            "/v1/oai",
            params={"verb": "GetRecord", "metadataPrefix": "oai_dc", "identifier": identifier.text},
        )
        assert got.status_code == 200 and "idDoesNotExist" not in got.text


@only_on(*SEARCH_ENGINES, reason="epoch_second date formats (Solr dates are ISO instants)")
def test_get_record_announces_the_datestamp_the_lists_do(es_index: str) -> None:
    """Review finding 8: an ``epoch_second`` datestamp, as number and string."""
    mapping = {
        "mappings": {
            "properties": {
                "id": {"type": "keyword"},
                "type": {"type": "keyword"},
                "modified": {"type": "date", "format": "epoch_second||strict_date_optional_time"},
            }
        }
    }
    docs = {
        "a": {"id": "a", "type": "book", "modified": 1700000000},
        "b": {"id": "b", "type": "book", "modified": "1700000000"},
    }
    with _live_index(es_index, "epoch", mapping, docs) as client:
        listed: dict[str, str] = {}
        params: dict[str, str] = {"verb": "ListIdentifiers", "metadataPrefix": "oai_dc"}
        while True:
            root = ET.fromstring(client.get("/v1/oai", params=params).text)
            for header in root.iter(f"{_OAI}header"):
                listed[header.findtext(f"{_OAI}identifier") or ""] = (
                    header.findtext(f"{_OAI}datestamp") or ""
                )
            token = root.findtext(f".//{_OAI}resumptionToken")
            if not token:
                break
            params = {"verb": "ListIdentifiers", "resumptionToken": token}
        assert set(listed.values()) == {"2023-11-14T22:13:20Z"}
        for identifier, datestamp in listed.items():
            got = client.get(
                "/v1/oai",
                params={"verb": "GetRecord", "metadataPrefix": "oai_dc", "identifier": identifier},
            )
            assert ET.fromstring(got.text).findtext(f".//{_OAI}datestamp") == datestamp


# ---------------------------------------------------------------------------
# Lot L2-a: typed contracts against the real engine
# ---------------------------------------------------------------------------


@only_on(*SEARCH_ENGINES, reason="index.max_result_window (Solr has none)")
def test_capabilities_are_measured_on_the_real_index(es_index: str) -> None:
    caps = build_adapter(_config(es_index)).capabilities()
    assert caps.max_depth == 10_000  # the engine default, read from the index settings
    assert caps.visibility == "predicate" and caps.exact_totals and not caps.deletions
    httpx.put(
        f"{BACKEND_URL}/{es_index}/_settings",
        json={"index": {"max_result_window": 777}},
        timeout=10,
    ).raise_for_status()
    try:
        assert build_adapter(_config(es_index)).capabilities().max_depth == 777
    finally:
        httpx.put(
            f"{BACKEND_URL}/{es_index}/_settings",
            json={"index": {"max_result_window": None}},
            timeout=10,
        ).raise_for_status()


def test_real_search_returns_a_typed_page(es_index: str) -> None:
    from app.publication.policy import PublicationPolicy
    from app.schemas.query import NormalizedQuery

    cfg = _config(es_index)
    page = build_adapter(cfg).search(
        PublicationPolicy(cfg).authorize(NormalizedQuery(facets=["type"]))
    )
    assert page.total == len(page.documents) or page.total > len(page.documents)
    assert page.total_exact
    assert all("_id" in doc for doc in page.documents)
    assert sum(page.facets["type"].values()) == page.total


def test_a_missing_index_is_a_typed_connector_error(es_index: str) -> None:
    from app.connectors.errors import ConnectorError
    from app.publication.policy import PublicationPolicy
    from app.schemas.query import NormalizedQuery

    cfg = _config(es_index)
    cfg.backend.index = f"{es_index}-absent"
    with pytest.raises(ConnectorError) as excinfo:
        build_adapter(cfg).search(PublicationPolicy(cfg).authorize(NormalizedQuery(q="x")))
    assert (excinfo.value.kind, excinfo.value.code) == (
        "invalid_configuration",
        "backend_rejected_request",
    )


def test_detection_confirms_the_real_engine() -> None:
    """Lot L2-c: the registry signatures recognise the real cluster root."""
    from app.connectors.detection import detect

    result = detect(BACKEND_URL)
    assert result.detection_class == "confirmed", result
    assert result.best is not None and result.best.product == BACKEND_TYPE
    if EXPECTED_VERSION:
        assert str(result.best.version).startswith(EXPECTED_VERSION + ".")


def test_support_level_of_the_real_engine(es_index: str) -> None:
    """Lots L2-d, L2-S-b: a certified engine in its tested line is level B, never A."""
    from app.adapters.factory import build_adapter
    from app.publication import level_check

    cfg = _config(es_index)
    adapter = build_adapter(cfg)
    try:
        assessment = level_check.assess(cfg, adapter)
    finally:
        adapter.client.close()  # type: ignore[attr-defined]
    assert assessment.level == "B", assessment
    assert assessment.product == BACKEND_TYPE
    if EXPECTED_VERSION:
        assert str(assessment.version).startswith(EXPECTED_VERSION + ".")


@only_on(*SEARCH_ENGINES, reason="index.version.created and the monitor privilege")
def test_indices_prove_the_real_engine_without_monitor(es_index: str) -> None:
    """Decision I-2: ``index.version.created`` proves the product and a floor.

    The root needs ``monitor``; this reads what a least-privilege account
    still can, and checks the decoding against the real engine.
    """
    from app.adapters.factory import build_adapter
    from app.connectors.engine_version import engine_evidence
    from app.connectors.registry import parse_version

    adapter = build_adapter(_config(es_index))
    try:
        created, header = adapter.index_creation()  # type: ignore[attr-defined]
        root = adapter.detect()
    finally:
        adapter.client.close()  # type: ignore[attr-defined]
    evidence = engine_evidence(list(created), header)
    assert evidence.product == BACKEND_TYPE
    assert evidence.floor is not None
    # A floor, never above the cluster that created the index.
    running = str(root["version"]["number"]).split("-", 1)[0]
    assert parse_version(evidence.floor) <= parse_version(running)
    assert evidence.floor.split(".")[0] == running.split(".")[0]


def test_instance_contract_on_the_real_engine(live: TestClient) -> None:
    """Lot L2-e (CON-06): a real engine lacks nothing the API offers."""
    assert container.source_capabilities() is not None
    assert live.get("/v1/schema").json()["unavailable"] == []
    paths = live.get("/v1/openapi.json").json()["paths"]
    assert {"/v1/facets", "/v1/suggest", "/v1/records/{record_id}", "/v1/oai"} <= set(paths)
    # Deeper than the index window is refused by the policy or the source.
    too_deep = live.get("/v1/search?q=*&page=300&page_size=10")
    assert too_deep.status_code == 400
    assert too_deep.json()["error"]["code"] == "unsupported_operation"


@only_on(*SEARCH_ENGINES, reason="index aliases (a standalone Solr core has none)")
def test_alias_over_two_indices_is_reported(es_index: str) -> None:
    """Lot L2-f (DP-10): an alias over several indices, one without the id field."""
    from app.adapters.factory import build_adapter
    from app.admin_ui.capability_check import alias_issues

    other = f"{es_index}-noid"
    alias = f"{es_index}-alias"
    with httpx.Client(base_url=BACKEND_URL, timeout=30) as es:
        es.put(f"/{other}", json={"mappings": {"properties": {"title": {"type": "text"}}}})
        es.post(
            "/_aliases",
            json={
                "actions": [
                    {"add": {"index": es_index, "alias": alias}},
                    {"add": {"index": other, "alias": alias}},
                ]
            },
        ).raise_for_status()
        try:
            single = build_adapter(_config(es_index))
            assert single.alias_layout("id").indices == (es_index,)
            cfg = _config(alias)
            adapter = build_adapter(cfg)
            layout = adapter.alias_layout("id")
            assert layout.indices == tuple(sorted((es_index, other)))
            assert layout.missing_identifier == (other,)
            problems = [i.problem for i in alias_issues(cfg, adapter)]
            assert problems == ["alias_spans", "alias_identifier_absent"]
        finally:
            es.delete(f"/{other}")


# ---------------------------------------------------------------------------
# Lot L2-S-a: what only Solr has
# ---------------------------------------------------------------------------


@only_on("solr", reason="Solr's own result window, uniqueKey, cores and schema")
def test_solr_capabilities_and_administration_on_the_real_core(es_index: str) -> None:
    from app.adapters.solr.adapter import SolrAdapter

    adapter = build_adapter(_config(es_index))
    caps = adapter.capabilities()
    # Solr has no max_result_window: Silene's own limit is announced.
    assert caps.max_depth == SolrAdapter.MAX_RESULT_WINDOW
    assert caps.enumeration and caps.exact_totals and not caps.deletions
    assert "unique_key=id" in caps.evidence
    # A standalone core is one index: no alias to report (DP-10).
    assert adapter.alias_layout("id").indices == (es_index,)
    assert es_index in adapter.list_sources()
    fields = adapter.scan_fields()[es_index]["mappings"]["properties"]
    assert fields["modified"] == {"type": "date"}
    assert fields["title"] == {"type": "text"}
    assert fields["title.keyword"] == {"type": "keyword"}
    assert "_version_" not in fields
    health = adapter.health()
    assert health["loaded"] and health["num_docs"] == len(_docs())


@only_on("solr", reason="Silene's own result window on Solr")
def test_solr_deep_page_is_refused_before_reaching_the_core(es_index: str) -> None:
    from app.adapters.solr.adapter import SolrAdapter
    from app.connectors.errors import ConnectorError
    from app.schemas.query import NormalizedQuery

    cfg = _config(es_index)
    adapter = build_adapter(cfg)
    deep = NormalizedQuery(page=SolrAdapter.MAX_RESULT_WINDOW // 10 + 1, page_size=10)
    with pytest.raises(ConnectorError) as excinfo:
        adapter.search(_scope_query(cfg, deep))
    assert excinfo.value.code == "unsupported_operation"


def _scope_query(cfg: AppConfig, query: Any) -> Any:
    from app.publication.policy import PublicationPolicy

    return PublicationPolicy(cfg).authorize(query)


@only_on("solr", reason="D-7 escaping (simple_query_string has its own, intended syntax)")
@pytest.mark.parametrize(
    ("q", "expected"),
    [
        ("{!lucene}*:*", 0),
        ("*:*", 0),
        ("id:rec-001", 0),
        ("title:Tricky OR atlas", 0),
        ("atlas AND NOT coast", 0),
        ("atlas OR nothing", 0),
        ('"atlas', 10),
        ("atl* ~ ^2 [a TO z] (x", 0),
        ("{!term f=id}rec-001", 0),
        ("_query_:{!lucene}*:*", 0),
        ("Atlas coast", 10),
    ],
)
def test_query_syntax_reaches_solr_as_plain_words(live: TestClient, q: str, expected: int) -> None:
    """D-7 / SEC-12: no query syntax from the public is interpreted.

    Every character is literal and every word is required (``q.op=AND``):
    a would-be operator, field, wildcard or local param is a word the
    records do not hold.
    """
    response = live.get("/v1/search", params={"q": q, "page_size": 10})
    assert response.status_code == 200, response.text
    assert response.json()["total"] == expected, q


@only_on(*SEARCH_ENGINES, reason="simple_query_string flags (Solr reads every word as text, D-7)")
@pytest.mark.parametrize(
    ("q", "expected"),
    [
        # Prefix and fuzziness used to find the ten atlases (flags ALL).
        ("atl*", 0),
        ("atlsa~", 0),
        ("Atlas", 10),
        ('"atlas of the coast"', 10),
    ],
)
def test_wildcards_and_fuzziness_are_text_on_es_and_os(
    live: TestClient, q: str, expected: int
) -> None:
    """Decision I-61: ``*`` and ``~`` are text, as on Solr; phrases stay."""
    response = live.get("/v1/search", params={"q": q, "page_size": 10})
    assert response.status_code == 200, response.text
    assert response.json()["total"] == expected, q


# ---------------------------------------------------------------------------
# Lot L2-S review: wide scopes, long identifiers
# ---------------------------------------------------------------------------


def _wide_scope(groups: int, values: int, *, include_books: bool = True) -> dict[str, Any]:
    """``groups`` collections of ``values`` long values each; the last one holds the books."""
    collections = []
    for g in range(groups):
        wanted: list[str] = [f"{g:03d}-{v:02d}-" + "é" * 200 for v in range(values)]
        if include_books and g == groups - 1:
            wanted[-1] = "book"
        collections.append(
            {"id": f"c{g:03d}", "label": f"C{g}", "predicate": {"field": "type", "values": wanted}}
        )
    return {"visibility": VISIBLE, "collections": collections}


@contextlib.contextmanager
def _serving(cfg: AppConfig) -> Iterator[TestClient]:
    from app.main import app

    container.config = cfg
    container.adapter = build_adapter(cfg)
    container.mapper = SchemaMapper(cfg)
    container.policy = QueryPolicyEngine(cfg)
    with TestClient(app) as client:
        yield client


def test_a_publication_of_a_hundred_collections_is_served(es_index: str) -> None:
    """Finding 1: a scope of ~100 collection groups made every Solr request
    a 414 when searches were ``GET``. Checked before publishing, then
    served on every surface, on every engine."""
    from app.admin_ui.capability_check import check_capabilities

    books = [d["id"] for d in _docs() if d["type"] == "book"]
    cfg = _config(es_index, scope=_wide_scope(100, 1))
    check = cfg.model_copy(deep=True)
    check.oai.enabled = False
    assert [i for i in check_capabilities(check, build_adapter(check)) if i.blocking] == []
    with _serving(cfg) as client:
        search = client.get("/v1/search", params={"page_size": 10})
        assert search.status_code == 200, search.text
        assert search.json()["total"] == len(books)
        facets = client.get("/v1/facets", params={"facet": "type"})
        assert facets.status_code == 200, facets.text
        assert facets.json()["facets"]["type"] == {"book": len(books)}
        assert client.get("/v1/records/rec-001").status_code == 200  # a book
        assert client.get("/v1/records/rec-000").status_code == 404  # a map
        harvested = _harvest_ids(client)
        assert harvested and set(harvested) <= set(books)


@only_on("solr", reason="Solr's maxBooleanClauses (1024 terms per query by default)")
def test_a_scope_over_solr_s_clause_limit_is_refused_before_publishing(es_index: str) -> None:
    """30 collections of 50 values, 1 501 terms: valid for Silene, refused
    by Solr on every request. The capability check runs one scoped count
    and blocks; a request still made says so, typed, not as an outage."""
    from app.admin_ui.capability_check import check_capabilities

    cfg = _config(es_index, scope=_wide_scope(30, 50))
    check = cfg.model_copy(deep=True)
    check.oai.enabled = False
    blocking = [i for i in check_capabilities(check, build_adapter(check)) if i.blocking]
    assert [(i.field, i.problem) for i in blocking] == [("publication.scope", "scope_too_large")]
    with _serving(cfg) as client:
        response = client.get("/v1/search")
        assert response.status_code == 400, response.text
        assert response.json()["error"]["code"] == "unsupported_operation"


def _long_ids(count: int) -> dict[str, dict[str, Any]]:
    return {
        f"{i}-" + "x" * 798: {
            "type": "book",
            "domain": f"{i}-" + "d" * 798,
            "modified": f"2024-01-0{i + 1}T00:00:00Z",
        }
        for i in range(count)
    }


@only_on("solr", reason="cursorMark encodes the sort values (Elasticsearch caps _id at 512 bytes)")
def test_oai_over_solr_harvests_800_character_identifiers(es_index: str) -> None:
    """Finding 3: a cursorMark over 1 024 characters was ``502 invalid_data``.

    The cap is now what a resumption token carries; every record comes
    through tokens, one per page.
    """
    from app.adapters.solr.adapter import SolrAdapter
    from app.connectors.contracts import MAX_CHECKPOINT_TEXT, SyncWindow
    from app.publication.policy import PublicationPolicy

    docs = _long_ids(3)
    with _live_index(es_index, "longid", _MAPPING, docs) as client:
        assert _harvest_ids(client) == sorted(docs)
        adapter = container.adapter
        assert isinstance(adapter, SolrAdapter)
        session = adapter.begin(
            PublicationPolicy(container.config).scope(),
            SyncWindow(until_exclusive="2030-01-01T00:00:00Z"),
            datestamp_field="modified",
            page_size=2,
        )
        mark = adapter.next(session, None).items[0].checkpoint[0]
        assert 1024 < len(mark) <= MAX_CHECKPOINT_TEXT


@only_on("solr", reason="cursorMark encodes the tie-breaker and the uniqueKey")
def test_oai_over_solr_says_when_a_position_cannot_fit_a_token(es_index: str) -> None:
    """Two 800-character sort values (tie-breaker apart from the uniqueKey):
    the cursorMark cannot fit a resumption token; the harvest fails with
    a typed error that names the cause, never a token it would refuse."""
    with _live_index(es_index, "longtie", _MAPPING, _long_ids(3)) as client:
        cfg = container.config.model_copy(deep=True)
        cfg.query_fields.tiebreaker = "domain"
        container.config = cfg
        container.adapter = build_adapter(cfg)
        response = client.get(
            "/v1/oai", params={"verb": "ListIdentifiers", "metadataPrefix": "oai_dc"}
        )
        assert response.status_code == 500, response.text
        error = response.json()["error"]
        assert error["code"] == "invalid_configuration"
        assert "resumption token" in error["message"]
