"""Volume scenario on a real backend (phase 2, R2.20).

20 000 records, datestamps grouped seven by seven so the tie-breaker
matters. Checks: exact totals past Elasticsearch's default 10 000 hit
count, the public depth limit, and a complete OAI-PMH harvest — every
record exactly once, ``completeListSize``/``cursor`` exact on every page,
XSD-valid first, middle and last pages, and an exact ``from`` window.
"""

from __future__ import annotations

import json
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from app.adapters.factory import build_adapter
from app.dependencies import container
from app.mappers.schema_mapper import SchemaMapper
from app.query_policy.engine import QueryPolicyEngine
from app.rate_limit.limiter import InMemoryRateLimiter
from tests._xsd import xsd_errors
from tests.real_backend.test_real_backend import (  # noqa: F401
    _MAPPING,
    BACKEND_URL,
    _config,
    pytestmark,
)

N = 20_000
TIE_GROUP = 7
BASE = datetime(2020, 1, 1, tzinfo=timezone.utc)
_OAI = "{http://www.openarchives.org/OAI/2.0/}"


def _stamp(i: int) -> str:
    return (BASE + timedelta(seconds=i // TIE_GROUP)).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture(scope="module")
def volume_index() -> Iterator[str]:
    index = f"silene-it-volume-{uuid.uuid4().hex[:10]}"
    with httpx.Client(base_url=BACKEND_URL, timeout=120) as es:
        es.put(f"/{index}", json=_MAPPING).raise_for_status()
        for start in range(0, N, 5_000):
            lines = []
            for i in range(start, min(N, start + 5_000)):
                doc = {
                    "id": f"vol-{i:05d}",
                    "type": ("book", "map", "photograph", "object")[i % 4],
                    "title": f"Notice {i}",
                    "subject": [f"S{i % 13}"],
                    "modified": _stamp(i),
                }
                lines += [json.dumps({"index": {"_id": doc["id"]}}), json.dumps(doc)]
            resp = es.post(
                f"/{index}/_bulk",
                content="\n".join(lines) + "\n",
                headers={"content-type": "application/x-ndjson"},
            )
            resp.raise_for_status()
            assert not resp.json()["errors"]
        es.post(f"/{index}/_refresh").raise_for_status()
        try:
            yield index
        finally:
            es.delete(f"/{index}")


@pytest.fixture
def live(volume_index: str) -> Iterator[TestClient]:
    from app.main import app

    cfg = _config(volume_index)
    profile = cfg.profiles[cfg.security_profile]
    profile.page_size_max = 100
    profile.max_depth = 2_000
    container.config_manager._config = cfg
    container.adapter = build_adapter(cfg)
    container.mapper = SchemaMapper(cfg)
    container.policy = QueryPolicyEngine(cfg)
    # One client harvesting 200 pages: lift the public quota for the test.
    container.rate_limiter = InMemoryRateLimiter(max_requests=100_000, window_seconds=60)
    with TestClient(app) as client:
        yield client


def test_total_is_exact_past_ten_thousand_hits(live: TestClient) -> None:
    body = live.get("/v1/search", params={"page_size": 1}).json()
    assert body["total"] == N
    facets = live.get("/v1/facets", params={"facet": "type"}).json()["facets"]
    assert facets["type"] == dict.fromkeys(("book", "map", "photograph", "object"), N // 4)


def test_depth_limit_is_enforced_at_the_exact_boundary(live: TestClient) -> None:
    last = live.get("/v1/search", params={"page": 20, "page_size": 100, "sort": "title_asc"})
    assert last.status_code == 200, last.text
    assert len(last.json()["results"]) == 100
    beyond = live.get("/v1/search", params={"page": 21, "page_size": 100})
    assert beyond.status_code == 400
    assert beyond.json()["error"]["code"] == "unsupported_operation"


def _harvest(live: TestClient, **params: str) -> tuple[list[str], list[str]]:
    query: dict[str, str] = {"verb": "ListIdentifiers", "metadataPrefix": "oai_dc", **params}
    ids: list[str] = []
    pages: list[str] = []
    while True:
        resp = live.get("/v1/oai", params=query)
        assert resp.status_code == 200, resp.text[:500]
        pages.append(resp.text)
        root = ET.fromstring(resp.text)
        assert root.find(f"{_OAI}error") is None, resp.text[:500]
        token = root.find(f"{_OAI}ListIdentifiers/{_OAI}resumptionToken")
        page_ids = [e.text or "" for e in root.iter(f"{_OAI}identifier")]
        if token is not None:
            assert token.get("cursor") == str(len(ids)), token.attrib
        ids += page_ids
        if token is None or not token.text:
            return ids, pages
        query = {"verb": "ListIdentifiers", "resumptionToken": token.text}


def test_full_oai_harvest_is_exact(live: TestClient) -> None:
    ids, pages = _harvest(live)
    assert len(ids) == N
    assert len(set(ids)) == N
    assert ids[0].endswith(":vol-00000") and ids[-1].endswith(f":vol-{N - 1:05d}")
    for text in (pages[0], pages[len(pages) // 2], pages[-1]):
        assert xsd_errors(text) == []
        token = ET.fromstring(text).find(f"{_OAI}ListIdentifiers/{_OAI}resumptionToken")
        assert token is not None and token.get("completeListSize") == str(N)


def test_from_window_harvest_is_exact(live: TestClient) -> None:
    first = N // 2 - 3  # starts inside a tie group
    since = _stamp(first)
    expected = sum(1 for i in range(N) if _stamp(i) >= since)
    ids, _ = _harvest(live, **{"from": since})
    assert len(ids) == len(set(ids)) == expected
