"""Canary records on a real backend (lot L1: TST-07, TST-08, TST-21, INS-05).

The index holds public records and private ones. The private records,
and an internal field present on every record, carry canary strings.
Not one canary may come out of any public surface or format: search,
facets, suggestions, records, JSON-LD, CSV, OAI-PMH. Counts, facet
buckets and "not found" answers must not reveal that private records
exist either.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.adapters.factory import build_adapter
from app.config.models import AppConfig, FieldMapping
from app.dependencies import container
from app.mappers.schema_mapper import SchemaMapper
from app.query_policy.engine import QueryPolicyEngine
from tests.real_backend._engines import BACKEND_TYPE, disposable, harness
from tests.real_backend.test_real_backend import BACKEND_URL, _config, pytestmark  # noqa: F401

_OAI = "{http://www.openarchives.org/OAI/2.0/}"
CANARY_TITLE = "Zanzibar"
CANARY_NOTE = "CANARY-NOTE-7f3a"
CANARY_TYPE = "canarytype"
CANARY_SUBJECT = "canarysubject"
PUBLIC_IDS = [f"pub-{i}" for i in range(6)]
PRIVATE_IDS = [f"priv-{i}" for i in range(3)]
VISIBILITY = {"strategy": "field_predicate", "field": "visibility", "values": ["public"]}

_MAPPING = {
    "mappings": {
        "properties": {
            "id": {"type": "keyword"},
            "type": {"type": "keyword"},
            "visibility": {"type": "keyword"},
            "title": {"type": "text", "fields": {"keyword": {"type": "keyword"}}},
            "description": {"type": "text"},
            "creator_csv": {"type": "text"},
            "subject": {"type": "keyword"},
            "internal_note": {"type": "text", "fields": {"keyword": {"type": "keyword"}}},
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


def _docs() -> list[dict[str, Any]]:
    docs: list[dict[str, Any]] = []
    for i, rid in enumerate(PUBLIC_IDS):
        docs.append(
            {
                "id": rid,
                "type": "book",
                "visibility": "public",
                "title": f"Atlas {i}",
                "description": "a public record",
                "subject": ["geography"],
                "internal_note": f"{CANARY_NOTE} shelf {i}",
                "modified": f"2024-03-0{i + 1}T00:00:00Z",
            }
        )
    for i, rid in enumerate(PRIVATE_IDS):
        docs.append(
            {
                "id": rid,
                "type": CANARY_TYPE,
                "visibility": "internal",
                "title": f"{CANARY_TITLE} atlas {i}",
                "description": f"{CANARY_TITLE} restricted",
                "subject": [CANARY_SUBJECT],
                "internal_note": f"{CANARY_NOTE} vault {i}",
                # Earlier than every public record: Identify must not see it.
                "modified": f"2020-01-0{i + 1}T00:00:00Z",
            }
        )
    return docs


def _canary_config(index: str, **publication: Any) -> AppConfig:
    block: dict[str, Any] = {
        "scope": {"visibility": VISIBILITY},
        "anonymous_capabilities": ["search", "oai", "csv"],
        **publication,
    }
    cfg = _config(index, **block)
    # Mapped but approved for nothing (TST-21).
    cfg.mapping["keywords"] = FieldMapping(source="internal_note", mode="direct")
    return AppConfig.model_validate(cfg.model_dump(mode="python"))


@pytest.fixture(scope="module")
def canary_index() -> Iterator[str]:
    with disposable("silene-it-canary", _MAPPING, _docs()) as index:
        yield index


def _serve(cfg: AppConfig) -> None:
    container.config = cfg
    container.adapter = build_adapter(cfg)
    container.mapper = SchemaMapper(cfg)
    container.policy = QueryPolicyEngine(cfg)


@pytest.fixture
def live(canary_index: str) -> Iterator[TestClient]:
    from app.main import app

    _serve(_canary_config(canary_index))
    with TestClient(app) as client:
        yield client


def _no_canary(text: str) -> None:
    for canary in (CANARY_TITLE, CANARY_NOTE, CANARY_TYPE, CANARY_SUBJECT, "priv-", "vault"):
        assert canary not in text, canary


def _oai_ids(client: TestClient, verb: str) -> list[str]:
    params = {"verb": verb, "metadataPrefix": "oai_dc"}
    seen: list[str] = []
    while True:
        response = client.get("/v1/oai", params=params)
        assert response.status_code == 200, response.text
        _no_canary(response.text)
        root = ET.fromstring(response.text)
        seen += [(e.text or "").rsplit(":", 1)[-1] for e in root.iter(f"{_OAI}identifier")]
        token = root.findtext(f".//{_OAI}resumptionToken")
        if not token:
            return seen
        params = {"verb": verb, "resumptionToken": token}


# ---------------------------------------------------------------------------
# TST-07 — zero leak, on every surface and format
# ---------------------------------------------------------------------------


def test_tst07_search_counts_only_public_records(live: TestClient) -> None:
    every = live.get("/v1/search", params={"page_size": 10}).json()
    assert every["total"] == len(PUBLIC_IDS)
    assert sorted(r["id"] for r in every["results"]) == PUBLIC_IDS
    hit = live.get("/v1/search", params={"q": CANARY_TITLE})
    assert hit.status_code == 200
    assert hit.json()["total"] == 0
    _no_canary(hit.text)
    atlas = live.get("/v1/search", params={"q": "atlas", "page_size": 10}).json()
    assert atlas["total"] == len(PUBLIC_IDS)


def test_tst07_facets_hold_no_private_bucket(live: TestClient) -> None:
    response = live.get(
        "/v1/search", params=[("facet", "type"), ("facet", "subject"), ("page_size", "1")]
    )
    assert response.status_code == 200, response.text
    facets = response.json()["facets"]
    assert facets["type"] == {"book": len(PUBLIC_IDS)}
    assert facets["subject"] == {"geography": len(PUBLIC_IDS)}
    standalone = live.get("/v1/facets", params=[("facet", "type"), ("facet", "subject")])
    assert standalone.status_code == 200, standalone.text
    _no_canary(standalone.text)


def test_tst07_suggest_offers_no_private_value(live: TestClient) -> None:
    response = live.get("/v1/suggest", params={"q": CANARY_TITLE[:4]})
    assert response.status_code == 200, response.text
    assert response.json()["suggestions"] == []
    atlas = live.get("/v1/suggest", params={"q": "atl"})
    _no_canary(atlas.text)
    assert atlas.json()["suggestions"]


def test_tst07_private_record_is_a_plain_404(live: TestClient) -> None:
    def body(path: str) -> tuple[int, dict[str, Any]]:
        response = live.get(path)
        payload = response.json()
        payload["error"].pop("request_id", None)
        return response.status_code, payload

    assert body(f"/v1/records/{PRIVATE_IDS[0]}") == body("/v1/records/never-existed")
    assert body(f"/v1/records/{PRIVATE_IDS[0]}")[0] == 404
    assert live.get(f"/v1/manifest/{PRIVATE_IDS[0]}").status_code == 404
    assert live.get(f"/v1/records/{PUBLIC_IDS[0]}").status_code == 200


@pytest.mark.parametrize(
    ("params", "headers"),
    [
        ({"page_size": "10"}, {"accept": "application/ld+json"}),
        ({"page_size": "10", "format": "csv"}, {}),
    ],
)
def test_tst07_other_formats_hold_no_canary(
    live: TestClient, params: dict[str, str], headers: dict[str, str]
) -> None:
    response = live.get("/v1/search", params=params, headers=headers)
    assert response.status_code == 200, response.text
    _no_canary(response.text)
    for rid in PUBLIC_IDS:
        assert rid in response.text


def test_tst07_oai_harvests_public_records_only(live: TestClient) -> None:
    assert sorted(_oai_ids(live, "ListIdentifiers")) == PUBLIC_IDS
    assert sorted(_oai_ids(live, "ListRecords")) == PUBLIC_IDS
    hidden = live.get(
        "/v1/oai",
        params={
            "verb": "GetRecord",
            "metadataPrefix": "oai_dc",
            "identifier": f"oai:it.example.org:{PRIVATE_IDS[0]}",
        },
    )
    assert "idDoesNotExist" in hidden.text
    identify = ET.fromstring(live.get("/v1/oai", params={"verb": "Identify"}).text)
    # The private records are older: the earliest datestamp is a public one.
    assert identify.findtext(f".//{_OAI}earliestDatestamp") == "2024-03-01T00:00:00Z"


# ---------------------------------------------------------------------------
# TST-21 — a mapped field approved for nothing never leaves, never matches
# ---------------------------------------------------------------------------


def test_tst21_unapproved_field_never_leaves_nor_matches(live: TestClient) -> None:
    for path in (
        f"/v1/records/{PUBLIC_IDS[0]}",
        "/v1/search?page_size=10",
        "/v1/search?page_size=10&format=csv",
        "/v1/schema",
    ):
        response = live.get(path)
        assert response.status_code == 200, (path, response.text)
        assert CANARY_NOTE not in response.text and "shelf" not in response.text, path
    # Not searched either: its words find nothing.
    assert live.get("/v1/search", params={"q": "shelf"}).json()["total"] == 0
    # Not usable as a filter, facet or sort.
    assert live.get("/v1/search", params={"facet": "keywords"}).status_code == 400
    assert live.get("/v1/search", params={"sort": "keywords_asc"}).status_code == 400


# ---------------------------------------------------------------------------
# TST-08 — a visibility change applies at the next request
# ---------------------------------------------------------------------------


def test_tst08_record_made_internal_is_gone_at_the_next_request(
    live: TestClient, canary_index: str
) -> None:
    target = PUBLIC_IDS[-1]
    first = live.get(f"/v1/records/{target}")
    assert first.status_code == 200
    etag = first.headers["ETag"]
    engine = harness()
    try:
        engine.update(canary_index, target, {"visibility": "internal"})
        assert live.get(f"/v1/records/{target}", headers={"If-None-Match": etag}).status_code == 404
        ids = [r["id"] for r in live.get("/v1/search", params={"page_size": 10}).json()["results"]]
        assert target not in ids
        assert target not in _oai_ids(live, "ListIdentifiers")
    finally:
        engine.update(canary_index, target, {"visibility": "public"})


def test_tst08_policy_change_invalidates_etags(live: TestClient, canary_index: str) -> None:
    path = f"/v1/records/{PUBLIC_IDS[0]}"
    etag = live.get(path).headers["ETag"]
    assert live.get(path, headers={"If-None-Match": etag}).status_code == 304
    changed = container.config_manager.config.model_copy(deep=True)
    changed.publication.scope.collections[0].label = "Atlases"
    container.reload(changed)
    assert container.config_manager.config.publication.revision == changed.publication.revision + 1
    again = live.get(path, headers={"If-None-Match": etag})
    assert again.status_code == 200
    assert again.headers["ETag"] != etag


def test_tst08_widening_the_predicate_publishes_at_the_next_request(
    live: TestClient, canary_index: str
) -> None:
    assert live.get(f"/v1/records/{PRIVATE_IDS[0]}").status_code == 404
    wider = _canary_config(
        canary_index,
        scope={"visibility": {**VISIBILITY, "values": ["public", "internal"]}},
    )
    container.reload(wider)
    assert live.get(f"/v1/records/{PRIVATE_IDS[0]}").status_code == 200
    assert live.get("/v1/search", params={"page_size": 10}).json()["total"] == len(
        PUBLIC_IDS
    ) + len(PRIVATE_IDS)


# ---------------------------------------------------------------------------
# INS-05 — an unpublished install never queries the index
# ---------------------------------------------------------------------------


def _query_total(index: str) -> int:
    return harness().query_count(index)


def test_ins05_unpublished_install_never_queries_the_index(canary_index: str) -> None:
    from app.main import app

    cfg = _canary_config(canary_index, status="unpublished")
    _serve(cfg)
    before = _query_total(canary_index)
    with TestClient(app) as client:
        for path in (
            "/v1/search?q=atlas",
            f"/v1/records/{PUBLIC_IDS[0]}",
            "/v1/facets?facet=type",
            "/v1/suggest?q=atl",
            "/v1/oai?verb=ListIdentifiers&metadataPrefix=oai_dc",
        ):
            response = client.get(path)
            assert response.status_code == 503, (path, response.text)
            assert response.json()["error"]["code"] == "unpublished"
    assert _query_total(canary_index) == before


# ---------------------------------------------------------------------------
# SEC-12 / D-7 — query syntax never widens the scope
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "params",
    [
        {"q": "*:*"},
        {"q": "{!lucene}*:*"},
        {"q": "visibility:internal"},
        {"q": f"{CANARY_TITLE} OR atlas"},
        {"q": "{!lucene}visibility:internal"},
        {"q": "atlas", "type": "{!lucene}*:*"},
        {"q": "atlas", "type": CANARY_TYPE},
        {"q": "atlas", "subject": f"{CANARY_SUBJECT}) OR (*:*"},
    ],
)
def test_sec12_query_syntax_never_reaches_a_private_record(
    live: TestClient, params: dict[str, str]
) -> None:
    response = live.get("/v1/search", params={**params, "page_size": "10"})
    assert response.status_code in {200, 400, 403}, response.text
    _no_canary(response.text)
    if response.status_code == 200:
        assert response.json()["total"] <= len(PUBLIC_IDS)


@pytest.mark.skipif(BACKEND_TYPE != "solr", reason="solr only: the local params of D-7")
def test_sec12_suggest_prefix_is_plain_text_on_solr(live: TestClient) -> None:
    for prefix in ("{!lucene}*", "*:*", "visibility:int", f"{CANARY_TITLE[:4]} OR atl"):
        response = live.get("/v1/suggest", params={"q": prefix})
        assert response.status_code == 200, response.text
        _no_canary(response.text)
        assert response.json()["suggestions"] == []
