"""A realistic heritage corpus on a real backend (phase 2, R2.20).

``tests/fixtures/corpus/heritage.json`` mixes library, museum and archive
records: diacritics and non-Latin scripts, multi-valued creators,
subjects and languages, partial and approximate dates (``vers 1880``,
``XIIIe siècle``, BCE), missing fields, and identifiers in many local
schemes. Every expectation is computed from the fixture, not hard-coded.
"""

from __future__ import annotations

import json
import uuid
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
import pytest
from fastapi.testclient import TestClient

from app.adapters.factory import build_adapter
from app.config.models import AppConfig, FieldMapping
from app.dependencies import container
from app.mappers.schema_mapper import SchemaMapper
from app.oai_provider import _LOCAL_ID_SAFE
from app.publication.models import FieldUsage
from app.query_policy.engine import QueryPolicyEngine
from tests._xsd import xsd_errors
from tests.real_backend.test_real_backend import BACKEND_URL, _config, pytestmark  # noqa: F401

_OAI = "{http://www.openarchives.org/OAI/2.0/}"
_DC = "{http://purl.org/dc/elements/1.1/}"
CORPUS: list[dict[str, Any]] = json.loads(
    (Path(__file__).resolve().parents[1] / "fixtures" / "corpus" / "heritage.json").read_text(
        encoding="utf-8"
    )
)["records"]

_MAPPING = {
    "mappings": {
        "properties": {
            "id": {"type": "keyword"},
            "type": {"type": "keyword"},
            "domain": {"type": "keyword"},
            "title": {"type": "text", "fields": {"keyword": {"type": "keyword"}}},
            "description": {"type": "text"},
            "creator_csv": {"type": "text"},
            "subject": {"type": "keyword"},
            "language": {"type": "keyword"},
            "date": {
                "properties": {
                    "display": {"type": "keyword"},
                    "start": {"type": "date"},
                    "end": {"type": "date"},
                }
            },
            "modified": {"type": "date"},
        }
    }
}


def _corpus_config(index: str) -> AppConfig:
    cfg = _config(index)
    cfg.mapping["languages"] = FieldMapping(source="language", mode="direct")
    cfg.publication.fields["languages"] = FieldUsage(display=True, filter=True, facet=True)
    cfg.publication.fields["date"] = FieldUsage(display=True, filter=True)
    cfg = AppConfig.model_validate(cfg.model_dump(mode="python"))
    profile = cfg.profiles[cfg.security_profile]
    profile.page_size_max = 50
    profile.max_buckets_per_facet = 200
    profile.max_facets = 3
    return cfg


@pytest.fixture(scope="module")
def corpus_index() -> Iterator[str]:
    index = f"silene-it-corpus-{uuid.uuid4().hex[:10]}"
    with httpx.Client(base_url=BACKEND_URL, timeout=60) as es:
        es.put(f"/{index}", json=_MAPPING).raise_for_status()
        cfg = _corpus_config(index)
        cfg.imports.enabled = True
        assert build_adapter(cfg).bulk_index(CORPUS) == (len(CORPUS), 0)
        es.post(f"/{index}/_refresh").raise_for_status()
        try:
            yield index
        finally:
            es.delete(f"/{index}")


@pytest.fixture
def live(corpus_index: str) -> Iterator[TestClient]:
    from app.main import app

    cfg = _corpus_config(corpus_index)
    container.config_manager._config = cfg
    container.adapter = build_adapter(cfg)
    container.mapper = SchemaMapper(cfg)
    container.policy = QueryPolicyEngine(cfg)
    with TestClient(app) as client:
        yield client


def _record_path(record_id: str) -> str:
    return "/v1/records/" + quote(record_id, safe="").replace(".", "%2E")


def test_every_record_round_trips_with_its_multivalued_fields(live: TestClient) -> None:
    for doc in CORPUS:
        resp = live.get(_record_path(doc["id"]))
        assert resp.status_code == 200, (doc["id"], resp.text)
        body = resp.json()
        assert body["id"] == doc["id"]
        assert body["title"] == doc["title"]
        creators = [c for c in doc.get("creator_csv", "").split(";") if c]
        assert body["creators"] == creators
        assert body["subjects"] == doc.get("subject", [])
        assert body["languages"] == doc.get("language", [])
        assert body["date"]["display"] == doc.get("date", {}).get("display")


@pytest.mark.parametrize(
    ("q", "expected"),
    [
        ("misérables", "ark:/12148/bpt6k5455262s"),
        ("Œuvres", "ark:/12148/btv1b9006325x"),
        ("東海道五十三次", "MNAAG EO 3120"),
        ("Москва", "ru-moskva-1913"),
        ("Ἰλιάς", "grc-iliad-1504"),
        ("الشفاء", "ms/arabe/2211"),
        ("Bécon-les-Bruyères", "inv. 1987.4.12"),
    ],
)
def test_search_handles_diacritics_and_scripts(live: TestClient, q: str, expected: str) -> None:
    resp = live.get("/v1/search", params={"q": q})
    assert resp.status_code == 200, resp.text
    assert expected in [r["id"] for r in resp.json()["results"]]


def test_facets_count_every_value_of_multivalued_fields(live: TestClient) -> None:
    resp = live.get("/v1/facets", params={"facet": ["type", "subject", "language"]})
    assert resp.status_code == 200, resp.text
    facets = resp.json()["facets"]
    assert facets["type"] == dict(Counter(d["type"] for d in CORPUS))
    assert facets["subject"] == dict(Counter(s for d in CORPUS for s in d.get("subject", [])))
    assert facets["language"] == dict(
        Counter(lang for d in CORPUS for lang in d.get("language", []))
    )


def _overlaps(doc: dict[str, Any], low: str, high: str) -> bool:
    date = doc.get("date", {})
    start, end = date.get("start"), date.get("end")
    if not start or not end:
        return False

    def key(value: str) -> int:
        return int(value[:-6]) * 10000 + int(value[-5:-3]) * 100 + int(value[-2:])

    return key(start) <= key(high) and key(end) >= key(low)


@pytest.mark.parametrize(
    ("low", "high"),
    [("1700-01-01", "1800-12-31"), ("1860-01-01", "1870-12-31"), ("1200-01-01", "1250-12-31")],
)
def test_date_interval_overlap_on_partial_dates(live: TestClient, low: str, high: str) -> None:
    resp = live.get(
        "/v1/search",
        params={"date_from": low, "date_to": high, "page_size": 50, "sort": "title_asc"},
    )
    assert resp.status_code == 200, resp.text
    found = {r["id"] for r in resp.json()["results"]}
    assert found == {d["id"] for d in CORPUS if _overlaps(d, low, high)}
    assert found  # each window matches something in the corpus


def test_paging_covers_the_corpus_in_every_representation(live: TestClient) -> None:
    seen: list[str] = []
    for page in range(1, 10):
        resp = live.get("/v1/search", params={"page": page, "page_size": 10, "sort": "title_asc"})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["total"] == len(CORPUS)
        seen += [r["id"] for r in body["results"]]
        if len(seen) >= len(CORPUS):
            break
    assert sorted(seen) == sorted(d["id"] for d in CORPUS)
    for accept in ("application/ld+json", "text/csv"):
        resp = live.get("/v1/search", params={"page_size": 50}, headers={"accept": accept})
        assert resp.status_code == 200, (accept, resp.text[:300])


def test_oai_harvests_exactly_the_dated_records(live: TestClient) -> None:
    params: dict[str, str] = {"verb": "ListRecords", "metadataPrefix": "oai_dc"}
    creators: dict[str, list[str]] = {}
    while True:
        resp = live.get("/v1/oai", params=params)
        assert resp.status_code == 200, resp.text
        assert xsd_errors(resp.text) == []
        root = ET.fromstring(resp.text)
        for record in root.iter(f"{_OAI}record"):
            ident = record.findtext(f"{_OAI}header/{_OAI}identifier") or ""
            creators[ident] = [c.text or "" for c in record.iter(f"{_DC}creator")]
        token = root.find(f"{_OAI}ListRecords/{_OAI}resumptionToken")
        if token is None or not token.text:
            break
        params = {"verb": "ListRecords", "resumptionToken": token.text}
    dated = [d for d in CORPUS if "modified" in d]
    assert len(creators) == len(dated)
    prefix = "oai:it.example.org:"
    local = {quote(d["id"], safe=_LOCAL_ID_SAFE) for d in dated}
    assert {i.removeprefix(prefix) for i in creators} == local
    hugo = prefix + quote("ark:/12148/btv1b9006325x", safe=_LOCAL_ID_SAFE)
    assert creators[hugo] == ["Hugo, Victor", "Meurice, Paul"]
