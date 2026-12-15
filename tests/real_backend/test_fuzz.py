"""Fuzzing the public API against a real engine (lot L2-S-c: TST-11, SEC-12, D-7).

The seeded corpus of ``tests/_fuzz.py`` goes through every public surface
that reaches the engine (search, facets, suggestions, records, OAI-PMH)
against an index holding public records and private canary records (the
fixtures of ``test_publication_canary.py``). On every engine:

- no private record, canary value or unapproved field comes out;
- a record answers only under its own id;
- no answer is a 5xx, and every error carries a code the caller can act
  on (never ``backend_rejected_request``: the engine refusing a query
  Silene built from public input would be a syntax leak).

On Solr, the requests Silene builds for the same corpus are also sent
with ``debug=query`` by the test (never by Silene) so Solr itself says how
it parsed them: user text is plain terms on the approved fields, every
filter value a single literal term.
"""

from __future__ import annotations

import random
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from urllib.parse import quote, unquote, urlencode

import httpx
import pytest
from fastapi.testclient import TestClient

from app.adapters.factory import build_adapter
from app.adapters.solr.adapter import SolrAdapter
from app.config.models import AppConfig, FieldMapping
from app.dependencies import container
from app.mappers.schema_mapper import SchemaMapper
from app.query_policy.engine import QueryPolicyEngine
from app.rate_limit.limiter import InMemoryRateLimiter
from app.schemas.query import NormalizedQuery
from tests._fuzz import SEED, corpus, hostile
from tests._publication import authorized, suggestion
from tests.real_backend._engines import BACKEND_URL, disposable, only_on
from tests.real_backend.test_publication_canary import (
    _MAPPING,
    CANARY_NOTE,
    CANARY_SUBJECT,
    CANARY_TITLE,
    CANARY_TYPE,
    PUBLIC_IDS,
    _canary_config,
    _docs,
)
from tests.real_backend.test_real_backend import pytestmark  # noqa: F401

_OAI = "{http://www.openarchives.org/OAI/2.0/}"
_OAI_ERRORS = {
    "badArgument",
    "badResumptionToken",
    "badVerb",
    "cannotDisseminateFormat",
    "idDoesNotExist",
    "noRecordsMatch",
    "noSetHierarchy",
}


@pytest.fixture(scope="module")
def fuzz_index() -> Iterator[str]:
    with disposable("silene-it-fuzz", _MAPPING, _docs()) as index:
        yield index


@pytest.fixture
def live(fuzz_index: str) -> Iterator[TestClient]:
    from app.main import app

    cfg = _canary_config(fuzz_index)
    container.config = cfg
    container.adapter = build_adapter(cfg)
    container.mapper = SchemaMapper(cfg)
    container.policy = QueryPolicyEngine(cfg)
    # Hundreds of requests from one client: lift the public quota.
    container.rate_limiter = InMemoryRateLimiter(max_requests=100_000, window_seconds=60)
    with TestClient(app) as client:
        yield client


def _no_leak(text: str, inputs: list[str]) -> None:
    """No canary in ``text``, except one the caller typed (an error echoes it)."""
    typed = "\n".join(inputs)
    for canary in (CANARY_TITLE, CANARY_NOTE, CANARY_TYPE, CANARY_SUBJECT, "priv-", "vault"):
        if canary not in typed:
            assert canary not in text, (canary, inputs)


def _judge(response: httpx.Response, inputs: list[str]) -> None:
    """No 5xx, a typed error, and nothing private in what came back."""
    status = response.status_code
    assert status < 500, (status, inputs, response.text[:300])
    if status >= 400:
        code = response.json()["error"]["code"]
        assert re.fullmatch(r"[a-z_]+", code), code
        assert code != "backend_rejected_request", (inputs, response.text[:300])
    _no_leak(response.text, inputs)


def test_fuzz_search_and_facets_stay_in_scope(live: TestClient) -> None:
    rng = random.Random(SEED)
    for text in corpus(rng, 300, max_len=520):
        value = hostile(rng, 260)
        params: list[tuple[str, str]] = [("q", text), ("type", value), ("page_size", "10")]
        if rng.random() < 0.5:
            params.append(("subject", text[:256]))
        if rng.random() < 0.3:
            params.append(("facet", rng.choice(["type", "subjects"])))
        sort = rng.choice(["title_asc", "date_desc", hostile(rng, 30)])
        if rng.random() < 0.3:
            params.append(("sort", sort))
        inputs = [text, value, sort]
        response = live.get("/v1/search", params=params)
        _judge(response, inputs)
        if response.status_code == 200:
            body = response.json()
            assert body["total"] <= len(PUBLIC_IDS), text
            assert {r["id"] for r in body["results"]} <= set(PUBLIC_IDS), text
        # Without text: only the filter can narrow, never widen.
        bare = live.get("/v1/search", params=[("type", value), ("page_size", "10")])
        _judge(bare, [value])
        if bare.status_code == 200:
            assert {r["id"] for r in bare.json()["results"]} <= set(PUBLIC_IDS)
        facets = live.get("/v1/facets", params=[("facet", "type"), ("type", value)])
        _judge(facets, [value])


def test_fuzz_record_ids_answer_only_their_own_record(live: TestClient) -> None:
    rng = random.Random(SEED + 2)
    targeted = [
        "${x:pub-0}",
        "${nope:pub-0}",
        "pub-0 OR priv-0",
        "pub-*",
        "pub-?",
        "pub-0~",
        "*",
        "{!lucene}*:*",
        "{!term f=id}pub-0",
        "pub-0​",
        "pub-0‮",
        "PUB-0",
    ]
    for record_id in [*targeted, *corpus(rng, 300, max_len=520)]:
        response = live.get("/v1/records/" + quote(record_id, safe=""))
        _judge(response, [record_id, unquote(record_id)])
        assert response.status_code in {200, 400, 404}, (record_id, response.status_code)
        if response.status_code == 200:
            # Starlette's TestClient decodes the path twice; Uvicorn once.
            assert response.json()["id"] == unquote(record_id), record_id


def test_fuzz_suggest_prefixes(live: TestClient) -> None:
    rng = random.Random(SEED + 3)
    for prefix in corpus(rng, 300, max_len=110):
        response = live.get("/v1/suggest", params={"q": prefix})
        _judge(response, [prefix])
        if response.status_code == 200:
            assert all("Zanzibar" not in str(s) for s in response.json()["suggestions"]), prefix


def test_fuzz_oai_arguments(live: TestClient) -> None:
    rng = random.Random(SEED + 4)
    targeted = ["${x:pub-0}", "pub-*", "{!lucene}*:*", "*"]
    for value in [*targeted, *corpus(rng, 120, max_len=300)]:
        identifier = "oai:it.example.org:" + value
        for params in (
            {"verb": "GetRecord", "metadataPrefix": "oai_dc", "identifier": identifier},
            {"verb": "ListIdentifiers", "metadataPrefix": "oai_dc", "set": value},
            {"verb": "ListIdentifiers", "metadataPrefix": "oai_dc", "from": value},
            {"verb": "ListRecords", "metadataPrefix": "oai_dc", "until": value},
            {"verb": "ListRecords", "resumptionToken": value},
        ):
            response = live.get("/v1/oai", params=params)
            assert response.status_code == 200, (params, response.text[:300])
            _no_leak(response.text, [value, unquote(value)])
            root = ET.fromstring(response.text)
            for error in root.iter(f"{_OAI}error"):
                assert error.get("code") in _OAI_ERRORS, (params, error.get("code"))
            for found in root.iter(f"{_OAI}identifier"):
                local = (found.text or "").removeprefix("oai:it.example.org:")
                assert local in PUBLIC_IDS, (params, found.text)
            if params["verb"] == "GetRecord" and root.find(f".//{_OAI}GetRecord") is not None:
                assert unquote(value) in PUBLIC_IDS, value


# ---------------------------------------------------------------------------
# Solr: what Solr itself parsed (D-7)
# ---------------------------------------------------------------------------

# A field reference in a Lucene query's string form (not inside a term).
_FIELD_REF = re.compile(r"(?<![\w.:\\])([A-Za-z_][\w.]*):")


@only_on("solr", reason="local params, macros and edismax parsing of D-7")
def test_solr_parses_hostile_input_as_plain_terms(fuzz_index: str) -> None:
    cfg = _canary_config(fuzz_index)
    adapter = build_adapter(cfg)
    assert isinstance(adapter, SolrAdapter)
    approved = {name.partition("^")[0] for name in cfg.effective_search_fields()}
    rng = random.Random(SEED + 6)
    texts = [t for t in corpus(rng, 400, max_len=512) if t.strip() and len(t) <= 512]
    with httpx.Client(base_url=f"{BACKEND_URL}/solr", timeout=30) as solr:
        for text in texts:
            value = hostile(rng, 256)
            query = NormalizedQuery(q=text, filters={"type": [value]}, page_size=10)
            params = adapter._translate(authorized(query, cfg))
            # Sent as Silene sends it: a form body (lot L2-S review).
            response = solr.post(
                f"/{fuzz_index}/select",
                content=urlencode([*params.items, ("debug", "query"), ("wt", "json")]),
                headers={"content-type": "application/x-www-form-urlencoded"},
            )
            # Solr parsed it: no syntax error, no macro, no local param.
            assert response.status_code == 200, (text, value, response.text[:300])
            body = response.json()
            parsed = body["debug"]["parsedquery"]
            fields = set(_FIELD_REF.findall(parsed))
            assert fields <= approved, (text, parsed)
            assert "MatchAllDocsQuery" not in parsed and "*:*" not in parsed, (text, parsed)
            filters = body["debug"]["parsed_filter_queries"]
            assert f"type:{value}" in filters, (value, filters)
            assert body["response"]["numFound"] == 0, (text, value)


@pytest.mark.parametrize(
    "values",
    [
        [f"{i}" + "é" * 255 for i in range(10)],
        [f"{i:02d}" + "a" * 254 for i in range(50)],
        [f"{i:02d}" + "東" * 254 for i in range(20)],
    ],
    ids=["10x256-accented", "50x256-ascii", "20x256-ideographs"],
)
def test_long_filter_values_within_the_public_limits_are_served(
    live: TestClient, values: list[str]
) -> None:
    """Lot L2-S review, finding 1: Solr refused these with a 414 when
    Silene searched with ``GET`` (Jetty's 8 KiB request line); searches
    are ``POST`` with a form body now. Every engine serves them."""
    for path in ("/v1/search", "/v1/facets"):
        params = [("type", v) for v in values]
        params += [("facet", "type")] if path == "/v1/facets" else [("q", "atlas")]
        response = live.get(path, params=params)
        assert response.status_code == 200, response.text
        if path == "/v1/search":
            assert response.json()["total"] == 0


def _keyword_suggest(index: str) -> AppConfig:
    """The canary publication, suggesting on ``title.keyword`` (a string)."""
    cfg = _canary_config(index)
    cfg.mapping["title"] = FieldMapping(source="title.keyword")
    return AppConfig.model_validate(cfg.model_dump(mode="python"))


@only_on("solr", reason="the prefix parser on an untokenized Solr field")
def test_solr_suggest_on_a_string_field_is_a_literal_prefix(fuzz_index: str) -> None:
    """Lot L2-S review, finding 7: a multi-word prefix of a ``StrField``
    matched nothing word by word; it is a prefix of the whole value, as
    ``match_phrase_prefix`` on an Elasticsearch ``keyword``, and hostile
    prefixes are literal."""
    cfg = _keyword_suggest(fuzz_index)
    adapter = build_adapter(cfg)
    found = adapter.suggest(suggestion("Atlas", 10, cfg))
    assert sorted(d["title.keyword"] for d in found) == [f"Atlas {i}" for i in range(6)]
    assert [d["title.keyword"] for d in adapter.suggest(suggestion("Atlas 3", 10, cfg))] == [
        "Atlas 3"
    ]
    assert adapter.suggest(suggestion("atlas 3", 10, cfg)) == []  # exact case, as a keyword
    rng = random.Random(SEED + 7)
    for prefix in [
        "${x:Atlas}",
        "{!lucene}*:*",
        "Atlas*",
        "*",
        "Atl?s",
        "Zanz",
        *corpus(rng, 200, max_len=110),
    ]:
        if not prefix.strip():
            continue
        docs = adapter.suggest(suggestion(prefix, 10, cfg))
        for doc in docs:
            assert str(doc["title.keyword"]).startswith(prefix), (prefix, doc)
            assert CANARY_TITLE not in str(doc), prefix


def test_macro_syntax_is_a_plain_id(live: TestClient) -> None:
    """``${x:pub-0}`` is an id like any other (Solr: ``expandMacros=false``)."""
    assert live.get("/v1/records/" + quote("${x:pub-0}", safe="")).status_code == 404
    assert live.get("/v1/records/pub-0").status_code == 200
    hit = live.get("/v1/search", params={"type": "${x:book}", "page_size": "10"})
    assert hit.status_code == 200 and hit.json()["total"] == 0
    oai = live.get(
        "/v1/oai",
        params={
            "verb": "GetRecord",
            "metadataPrefix": "oai_dc",
            "identifier": "oai:it.example.org:${x:pub-0}",
        },
    )
    assert "idDoesNotExist" in oai.text
