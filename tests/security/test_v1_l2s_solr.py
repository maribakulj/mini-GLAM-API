"""Lot L2-S-a: the Solr adapter behind ``httpx.MockTransport`` (decision D-7).

What reaches Solr is built by Silene: user text is escaped for
``edismax`` (local params, Lucene syntax, operators, unbalanced quotes),
restrictions are ``term`` filter queries with one value each, no public
key becomes a Solr parameter, the harvest pages by ``cursorMark`` and
never by a deep ``start``, every failure is a typed connector error, and
detection refuses what is not a Solr of a supported line. The real
engines are exercised by ``tests/real_backend`` (Solr 9.11 and 10.1).
"""

from __future__ import annotations

import base64
import json
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.adapters.base import BackendAdapter
from app.adapters.factory import build_adapter
from app.adapters.solr.adapter import SolrAdapter
from app.adapters.solr.syntax import (
    MATCH_NOTHING,
    SolrParams,
    escape_text,
    period_end,
    period_start,
    prefix_text,
    scope_filters,
)
from app.config.models import AppConfig, BackendConfig, QueryFieldsConfig
from app.connectors.contracts import SyncWindow
from app.connectors.errors import ConnectorError
from app.dependencies import container
from app.mappers.schema_mapper import SchemaMapper
from app.publication.scope import _ISSUER, Clause, PublicationScope
from app.query_policy.engine import QueryPolicyEngine
from app.schemas.query import NormalizedQuery
from tests._publication import authorized, open_scope, published, suggestion
from tests._solr_wire import check_read_only, sent_params

Handler = Any


def _adapter(handler: Handler, **kwargs: Any) -> SolrAdapter:
    return SolrAdapter(
        "http://solr:8983",
        "records",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        max_retries=0,
        retry_backoff_seconds=0,
        **kwargs,
    )


def _params(request: httpx.Request) -> list[tuple[str, str]]:
    check_read_only(request)
    return sent_params(request)


def _scope(*required: Clause, any_of: tuple[tuple[Clause, ...], ...] = ()) -> PublicationScope:
    return PublicationScope(
        revision=1, required=required, any_of=any_of, collections=(), _token=_ISSUER
    )


def _select(docs: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    return {
        "responseHeader": {"status": 0},
        "response": {"numFound": len(docs), "start": 0, "numFoundExact": True, "docs": docs},
        **extra,
    }


def _solr(handler_select: Handler) -> Handler:
    """A Solr answering the schema API and delegating ``/select``."""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        check_read_only(request)
        if path.endswith("/schema/uniquekey"):
            return httpx.Response(200, json={"uniqueKey": "id"})
        if path.endswith("/select"):
            return handler_select(request)
        return httpx.Response(404, text="<html>not found</html>")

    return handler


# ---------------------------------------------------------------------------
# Escaping
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "escaped"),
    [
        ("{!lucene}*:*", r"\{\!lucene\}\*\:\*"),
        ("{!join from=a to=b}x", r"\{\!join from=a to=b\}x"),
        ("title:secret", r"title\:secret"),
        ('"unbalanced', r"\"unbalanced"),
        ('a "b c" d', r"a \"b c\" d"),
        ("a AND b OR NOT c", r"a \AND b \OR \NOT c"),
        ("and or not to", r"\and \or \not \to"),
        ("[a TO z]", r"\[a \TO z\]"),
        ("x~2 y^10 z* w?", r"x\~2 y\^10 z\* w\?"),
        ("a && b || !c", r"a \&\& b \|\| \!c"),
        ("+must -not (grp)", r"\+must \-not \(grp\)"),
        ("/regex/ back\\slash", r"\/regex\/ back\\slash"),
        ("café\u3000Œuvres  東海道", "café Œuvres 東海道"),
        ("   ", ""),
    ],
)
def test_user_text_is_escaped_for_edismax(raw: str, escaped: str) -> None:
    assert escape_text(raw) == escaped


def test_escaped_text_never_opens_local_params_nor_an_unescaped_special() -> None:
    specials = set('\\+-!():^[]"{}~*?|&;/')
    for raw in ["{!", "{!lucene}", " {!x}", "\\{!x}", "\\", "a\\", '"', "((", "*", "?"]:
        out = escape_text(raw)
        assert not out.startswith("{!")
        index = 0
        while index < len(out):
            if out[index] == "\\":
                index += 2
                continue
            assert out[index] not in specials, (raw, out)
            index += 1


def test_prefix_text_keeps_one_trailing_wildcard_only() -> None:
    assert prefix_text("atl") == "atl*"
    assert prefix_text("of the OR") == r"of the \OR*"
    assert prefix_text("{!lucene}*") == r"\{\!lucene\}\**"
    assert prefix_text("  ") == ""


def test_partial_date_bounds_cover_the_whole_period() -> None:
    assert period_start("1900") == "1900-01-01T00:00:00Z"
    assert period_start("1900-03") == "1900-03-01T00:00:00Z"
    assert period_end("1920") == "1920-12-31T23:59:59.999Z"
    assert period_end("2024-02") == "2024-02-29T23:59:59.999Z"
    assert period_end("1919-07-14") == "1919-07-14T23:59:59.999Z"
    with pytest.raises(ConnectorError) as excinfo:
        period_end('1920"] OR *:*')
    assert excinfo.value.code == "unsupported_operation"


# ---------------------------------------------------------------------------
# Filter queries from typed clauses: one value per term query
# ---------------------------------------------------------------------------


def test_single_value_clause_is_one_term_filter() -> None:
    params = SolrParams()
    fqs = scope_filters(params, _scope(Clause("visibility", ("public",))))
    assert fqs == ["{!term f=visibility}public"]
    assert params.items == []


def test_multi_value_clause_ors_dereferenced_term_queries() -> None:
    params = SolrParams()
    fqs = scope_filters(params, _scope(Clause("visibility", ("public", "open data"))))
    assert fqs == ["{!bool should=$silene_q0 should=$silene_q1}"]
    assert params.items == [
        ("silene_q0", "{!term f=visibility}public"),
        ("silene_q1", "{!term f=visibility}open data"),
    ]


def test_collection_groups_are_ored_and_their_clauses_anded() -> None:
    params = SolrParams()
    scope = _scope(
        Clause("visibility", ("public",)),
        any_of=(
            (Clause("fonds", ("A",)),),
            (Clause("fonds", ("B",)), Clause("type", (True,))),
        ),
    )
    fqs = scope_filters(params, scope)
    assert fqs[0] == "{!term f=visibility}public"
    assert fqs[1] == "{!bool should=$silene_q2 should=$silene_q3}"
    named = dict(params.items)
    assert named["silene_q0"] == "{!term f=fonds}B"
    assert named["silene_q1"] == "{!term f=type}true"
    assert named["silene_q2"] == "{!term f=fonds}A"
    assert named["silene_q3"] == "{!bool filter=$silene_q0 filter=$silene_q1}"


def test_an_unrestricted_scope_adds_no_collection_filter() -> None:
    assert scope_filters(SolrParams(), _scope(any_of=((), (Clause("f", ("x",)),)))) == []


def test_an_empty_value_list_matches_nothing() -> None:
    assert scope_filters(SolrParams(), _scope(Clause("visibility", ()))) == [MATCH_NOTHING]


def test_term_values_are_literal_even_when_they_look_like_syntax() -> None:
    params = SolrParams()
    fqs = scope_filters(params, _scope(Clause("visibility", ("{!lucene}*:*",))))
    # Everything after the local params block is the term itself.
    assert fqs == ["{!term f=visibility}{!lucene}*:*"]


@pytest.mark.parametrize("value", [None, ["a"], {"a": 1}, object()])
def test_a_value_without_a_term_form_is_refused(value: Any) -> None:
    with pytest.raises(ConnectorError) as excinfo:
        scope_filters(SolrParams(), _scope(Clause("visibility", (value,))))
    assert excinfo.value.kind == "invalid_configuration"


@pytest.mark.parametrize("name", ["a b", "a}x", "f=x", "$x", "a,b", "", "x:y", "{!x}"])
def test_a_field_name_that_could_change_the_syntax_is_refused(name: str) -> None:
    with pytest.raises(ConnectorError) as excinfo:
        scope_filters(SolrParams(), _scope(Clause(name, ("public",))))
    assert excinfo.value.kind == "invalid_configuration"


# ---------------------------------------------------------------------------
# What a search sends
# ---------------------------------------------------------------------------

# Every parameter name Silene may send to /select.
_ALLOWED_PARAMS = {
    "q",
    "defType",
    "q.op",
    "mm",
    "uf",
    "qf",
    "echoParams",
    "fq",
    "sort",
    "start",
    "rows",
    "fl",
    "json",
    "wt",
    "cursorMark",
    "expandMacros",
}


def _sent_names(sent: list[list[tuple[str, str]]]) -> set[str]:
    return {name for params in sent for name, _ in params if not name.startswith("silene_q")}


def test_search_fixes_the_parser_and_escapes_the_text() -> None:
    sent: list[list[tuple[str, str]]] = []

    def select(request: httpx.Request) -> httpx.Response:
        sent.append(_params(request))
        return httpx.Response(200, json=_select([{"id": "a", "title": "T", "_version_": 1}]))

    adapter = _adapter(_solr(select), search_fields=["title", "description^2"])
    page = adapter.search(authorized(NormalizedQuery(q="{!lucene}*:* AND x", page_size=5)))
    params = dict(sent[0])
    assert params["q"] == r"\{\!lucene\}\*\:\* \AND x"
    assert (params["defType"], params["q.op"], params["mm"], params["uf"]) == (
        "edismax",
        "AND",
        "100%",
        "-*",
    )
    assert params["qf"] == "title description^2"
    assert params["sort"] == "score desc,id asc"
    assert (params["start"], params["rows"], params["fl"], params["wt"]) == ("0", "5", "*", "json")
    assert _sent_names(sent) <= _ALLOWED_PARAMS
    assert page.documents == ({"id": "a", "title": "T", "_id": "a"},)
    assert page.total == 1 and page.total_exact


def test_match_all_is_the_standard_parser_written_by_silene() -> None:
    sent: list[list[tuple[str, str]]] = []

    def select(request: httpx.Request) -> httpx.Response:
        sent.append(_params(request))
        return httpx.Response(200, json=_select([]))

    _adapter(_solr(select)).search(authorized(NormalizedQuery()))
    params = dict(sent[0])
    assert (params["q"], params["defType"]) == ("*:*", "lucene")


def test_whitespace_only_text_matches_nothing() -> None:
    sent: list[list[tuple[str, str]]] = []

    def select(request: httpx.Request) -> httpx.Response:
        sent.append(_params(request))
        return httpx.Response(200, json=_select([]))

    _adapter(_solr(select)).search(authorized(NormalizedQuery(q="   ")))
    assert ("fq", MATCH_NOTHING) in sent[0]


def test_filters_flags_dates_sort_and_facets_are_built_from_config_names() -> None:
    sent: list[list[tuple[str, str]]] = []

    def select(request: httpx.Request) -> httpx.Response:
        sent.append(_params(request))
        body = _select(
            [],
            facets={
                "count": 0,
                "type": {"buckets": [{"val": "map", "count": 3}, {"val": "book", "count": 1}]},
                "has_iiif": {"buckets": [{"val": True, "count": 2}]},
            },
        )
        return httpx.Response(200, json=body)

    qf = QueryFieldsConfig(
        fields={"type": "type_s", "has_iiif": "iiif_b", "title": "title_sort"},
        date_start="date_start",
        date_end="date_end",
        tiebreaker="id",
    )
    adapter = _adapter(_solr(select), query_fields=qf, max_buckets_per_facet=7)
    query = NormalizedQuery(
        filters={"type": ["map", "{!lucene}*:*"]},
        has_iiif=True,
        date_from="1900",
        date_to="1920-05",
        sort="title_desc",
        facets=["type", "has_iiif"],
    )
    page = adapter.search(authorized(query))
    params = sent[0]
    fqs = [v for k, v in params if k == "fq"]
    named = dict(params)
    assert "{!bool should=$silene_q0 should=$silene_q1}" in fqs
    assert named["silene_q0"] == "{!term f=type_s}map"
    assert named["silene_q1"] == "{!term f=type_s}{!lucene}*:*"
    assert "{!term f=iiif_b}true" in fqs
    assert '{!lucene}date_start:[* TO "1920-05-31T23:59:59.999Z"]' in fqs
    assert '{!lucene}date_end:["1900-01-01T00:00:00Z" TO *]' in fqs
    assert named["sort"] == "title_sort desc,id asc"
    facet = json.loads(named["json"])["facet"]
    assert facet["type"] == {
        "type": "terms",
        "field": "type_s",
        "limit": 7,
        "mincount": 1,
        "sort": {"count": "desc"},
        # SolrCloud refines the shards' top terms: exact counts.
        "refine": True,
    }
    assert page.facets == {"type": {"map": 3, "book": 1}, "has_iiif": {"true": 2}}


def test_a_search_field_pattern_is_refused_explicitly() -> None:
    adapter = _adapter(_solr(lambda r: httpx.Response(200, json=_select([]))), search_fields=["*"])
    with pytest.raises(ConnectorError) as excinfo:
        adapter.search(authorized(NormalizedQuery(q="x")))
    assert excinfo.value.kind == "invalid_configuration"


def test_silene_own_result_window_is_enforced() -> None:
    calls: list[str] = []

    def select(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, json=_select([]))

    adapter = _adapter(_solr(select))
    with pytest.raises(ConnectorError) as excinfo:
        adapter.search(authorized(NormalizedQuery(page=1001, page_size=10)))
    assert (excinfo.value.code, excinfo.value.status_code) == ("unsupported_operation", 400)
    assert calls == []
    assert adapter.capabilities().max_depth == SolrAdapter.MAX_RESULT_WINDOW


def _suggest_solr(select: Handler, field_type: str) -> Handler:
    """A Solr whose suggestion field ``title`` is of ``field_type``."""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/schema/fieldtypes"):
            types = [
                {"name": "string", "class": "solr.StrField"},
                {"name": "text", "class": "solr.TextField"},
            ]
            return httpx.Response(200, json={"fieldTypes": types})
        if path.endswith("/schema/fields"):
            field = {"name": "title", "type": field_type, "indexed": True, "stored": True}
            return httpx.Response(200, json={"fields": [field]})
        return _solr(select)(request)

    return handler


def test_suggest_reads_one_field_with_a_literal_prefix() -> None:
    sent: list[list[tuple[str, str]]] = []

    def select(request: httpx.Request) -> httpx.Response:
        sent.append(_params(request))
        return httpx.Response(200, json=_select([{"title": "Atlas"}]))

    docs = _adapter(_suggest_solr(select, "text")).suggest(suggestion("{!x} atl", limit=3))
    params = dict(sent[0])
    assert params["q"] == r"\{\!x\} atl*"
    assert (params["qf"], params["fl"], params["rows"], params["defType"]) == (
        "title",
        "title",
        "6",
        "edismax",
    )
    assert docs == [{"title": "Atlas"}]
    assert _adapter(_solr(select)).suggest(suggestion("   ")) == []


@pytest.mark.parametrize("prefix", ["Atlas of the co", "{!lucene}*:*", "a}{!x}", "${x:y} *"])
def test_suggest_on_a_string_field_is_a_literal_prefix_of_the_whole_value(prefix: str) -> None:
    """Lot L2-S review, finding 7: a multi-word prefix on a ``StrField``
    never matched word by word; it is a prefix of the whole value, as
    ``match_phrase_prefix`` on an Elasticsearch ``keyword``."""
    sent: list[list[tuple[str, str]]] = []

    def select(request: httpx.Request) -> httpx.Response:
        sent.append(_params(request))
        return httpx.Response(200, json=_select([{"title": "Atlas of the coast"}]))

    adapter = _adapter(_suggest_solr(select, "string"))
    assert adapter.suggest(suggestion(prefix, limit=3)) == [{"title": "Atlas of the coast"}]
    adapter.suggest(suggestion(prefix, limit=3))
    named = dict(sent[0])
    assert (named["q"], named["defType"], named["fl"]) == ("*:*", "lucene", "title")
    assert not {"qf", "q.op", "mm", "uf"} & set(named)
    assert ("fq", "{!prefix f=title}" + prefix) in sent[0]
    assert named["expandMacros"] == "false"
    # The field's type is read from the schema once per field.
    assert len(sent) == 2


def test_translate_query_shows_the_request_without_sending_it() -> None:
    adapter = _adapter(lambda r: pytest.fail("translate_query sent a request"))
    translated = adapter.translate_query(authorized(NormalizedQuery(q="atlas")))
    assert translated["handler"] == "/records/select"
    assert translated["params"]["q"] == "atlas"
    assert translated["params"]["defType"] == "edismax"


# ---------------------------------------------------------------------------
# No public key ever becomes a Solr parameter (through the public API)
# ---------------------------------------------------------------------------


def _live_solr(handler: Handler) -> TestClient:
    from app.main import app

    cfg = published({"backend": {"type": "solr", "url": "http://solr:8983", "index": "records"}})
    cfg.profiles[cfg.security_profile].allow_empty_query = True
    adapter = build_adapter(cfg)
    assert isinstance(adapter, SolrAdapter)
    adapter.client = httpx.Client(transport=httpx.MockTransport(handler))
    adapter.max_retries = 0
    container.config = cfg
    container.adapter = adapter
    container.mapper = SchemaMapper(cfg)
    container.policy = QueryPolicyEngine(cfg)
    return TestClient(app)


@pytest.mark.parametrize(
    "query",
    [
        "q=atlas&defType=lucene",
        "q=atlas&fq=*:*",
        "q=atlas&qt=/update",
        "q=atlas&stream.body=x",
        "q=atlas&json.facet={}",
        "q=atlas&shards=http://evil",
        "q=atlas&wt=xslt",
        "q=atlas&rows=100000",
    ],
)
def test_a_solr_parameter_from_the_public_is_refused_never_forwarded(query: str) -> None:
    sent: list[list[tuple[str, str]]] = []

    def select(request: httpx.Request) -> httpx.Response:
        sent.append(_params(request))
        return httpx.Response(200, json=_select([]))

    with _live_solr(_solr(select)) as client:
        response = client.get(f"/v1/search?{query}")
    assert response.status_code == 400, response.text
    assert sent == []


@pytest.mark.parametrize(
    "q",
    ["{!lucene}*:*", "*:*", "id:x", "a OR b", '"x', "x\\", "{!join from=a to=b}*:*", "a}{!x}"],
)
def test_public_text_only_ever_reaches_q_escaped(q: str) -> None:
    sent: list[list[tuple[str, str]]] = []

    def select(request: httpx.Request) -> httpx.Response:
        sent.append(_params(request))
        return httpx.Response(200, json=_select([]))

    with _live_solr(_solr(select)) as client:
        response = client.get("/v1/search", params={"q": q, "type": q})
    assert response.status_code == 200, response.text
    params = sent[0]
    assert _sent_names(sent) <= _ALLOWED_PARAMS
    assert dict(params)["q"] == escape_text(q)
    for name, value in params:
        # A local params block only ever opens a value Silene wrote.
        if value.startswith("{!"):
            assert name in {"fq"} or name.startswith("silene_q"), (name, value)
            assert value.split("}", 1)[0] in {"{!term f=type", "{!bool should=$silene_q0"}


# ---------------------------------------------------------------------------
# Record lookup
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("record_id", ["a/b?c=d#e", "x%2F..%2F_search", "café ñ", "ark:/1/2", ".."])
def test_tricky_ids_are_term_values_in_the_query_string(record_id: str) -> None:
    seen: list[httpx.Request] = []

    def select(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_select([{"id": record_id}]))

    document = _adapter(_solr(select)).get_record(record_id, open_scope())
    assert document == {"id": record_id, "_id": record_id}
    assert seen[0].url.path == "/solr/records/select"
    assert ("fq", "{!term f=id}" + record_id) in _params(seen[0])


def test_two_documents_under_one_id_are_invalid_data() -> None:
    adapter = _adapter(_solr(lambda r: httpx.Response(200, json=_select([{"id": "a"}] * 2))))
    with pytest.raises(ConnectorError) as excinfo:
        adapter.get_record("a", open_scope())
    assert excinfo.value.kind == "invalid_data"


def test_lookup_falls_back_to_the_unique_key_for_records_without_the_id_field() -> None:
    fields: list[str] = []

    def select(request: httpx.Request) -> httpx.Response:
        fq = next(v for k, v in _params(request) if k == "fq")
        fields.append(fq)
        if fq.startswith("{!term f=key}"):
            return httpx.Response(200, json=_select([{"key": "k1", "title": "T"}]))
        return httpx.Response(200, json=_select([]))

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/schema/uniquekey"):
            return httpx.Response(200, json={"uniqueKey": "key"})
        return select(request)

    adapter = _adapter(handler, id_field="id")
    assert adapter.get_record("k1", open_scope()) == {"key": "k1", "title": "T", "_id": "k1"}
    assert fields == ["{!term f=id}k1", "{!term f=key}k1"]


# ---------------------------------------------------------------------------
# Harvest: cursorMark, never a deep start
# ---------------------------------------------------------------------------


def _cursor_solr(
    total: int, requests: list[list[tuple[str, str]]], unique_key: str = "id"
) -> Handler:
    """A Solr holding ``total`` records, paging with a toy cursorMark."""
    records = [
        {"id": f"r{i:03d}", "modified": f"2024-01-01T00:00:{i // 3:02d}Z"} for i in range(total)
    ]

    def encode(position: int) -> str:
        return base64.b64encode(f"pos:{position}".encode()).decode()

    def select(request: httpx.Request) -> httpx.Response:
        params = _params(request)
        requests.append(params)
        named = dict(params)
        assert "start" not in named, "a harvest never pages with start"
        mark = named["cursorMark"]
        position = 0 if mark == "*" else int(base64.b64decode(mark).decode().split(":")[1])
        rows = int(named["rows"])
        page = records[position : position + rows]
        following = encode(position + len(page)) if page else mark
        body = {
            "responseHeader": {"status": 0},
            "response": {"numFound": total, "numFoundExact": True, "docs": page},
            "nextCursorMark": following,
        }
        return httpx.Response(200, json=body)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/schema/uniquekey"):
            return httpx.Response(200, json={"uniqueKey": unique_key})
        return select(request)

    return handler


def _session(adapter: SolrAdapter, page_size: int, window: SyncWindow | None = None) -> Any:
    return adapter.begin(
        open_scope(),
        window or SyncWindow(until_exclusive="2030-01-01T00:00:00Z"),
        datestamp_field="modified",
        page_size=page_size,
    )


@pytest.mark.parametrize(("total", "page"), [(0, 5), (1, 5), (10, 5), (11, 5), (12, 4), (7, 1)])
def test_harvest_like_the_oai_provider_reads_every_record_once(total: int, page: int) -> None:
    """Pages of ``page`` read with one record ahead, resumed after the last kept."""
    requests: list[list[tuple[str, str]]] = []
    adapter = _adapter(_cursor_solr(total, requests))
    session = _session(adapter, page + 1)
    seen: list[str] = []
    checkpoint = None
    for _ in range(total + 2):
        harvested = adapter.next(session, checkpoint)
        assert harvested.total == total
        kept = harvested.items[:page]
        seen += [item.document["id"] for item in kept]
        if len(harvested.items) <= page:
            break
        checkpoint = kept[-1].checkpoint
    assert seen == [f"r{i:03d}" for i in range(total)]
    named = [dict(p) for p in requests]
    assert all(p["sort"] == "modified asc,id asc" for p in named)
    assert all("start" not in p for p in named)


def test_harvest_resumes_after_any_record_of_a_page() -> None:
    requests: list[list[tuple[str, str]]] = []
    adapter = _adapter(_cursor_solr(20, requests))
    session = _session(adapter, 6)
    first = adapter.next(session, None)
    for index, item in enumerate(first.items):
        resumed = adapter.next(session, item.checkpoint)
        assert resumed.items[0].document["id"] == f"r{index + 1:03d}"


def test_harvest_filters_the_window_and_sorts_on_the_unique_key_too() -> None:
    requests: list[list[tuple[str, str]]] = []
    adapter = _adapter(_cursor_solr(3, requests, unique_key="key"))
    window = SyncWindow(
        from_inclusive="2024-01-01T00:00:00Z", until_exclusive="2024-02-01T00:00:00Z"
    )
    adapter.next(_session(adapter, 2, window), None)
    params = requests[0]
    fqs = [v for k, v in params if k == "fq"]
    assert "{!lucene}modified:[* TO *]" in fqs
    assert "{!lucene}id:[* TO *]" in fqs
    assert '{!lucene}modified:["2024-01-01T00:00:00Z" TO "2024-02-01T00:00:00Z"}' in fqs
    assert dict(params)["sort"] == "modified asc,id asc,key asc"


@pytest.mark.parametrize(
    "checkpoint",
    [
        (1700000000000, "rec-1"),
        ("*", 99),
        ("not a cursor!", 0),
        ("AoE=", -1),
        ("AoE=", True),
        ("AoE=",),
    ],
)
def test_a_foreign_or_malformed_checkpoint_is_a_rejected_request(checkpoint: Any) -> None:
    adapter = _adapter(_cursor_solr(5, []))
    with pytest.raises(ConnectorError) as excinfo:
        adapter.next(_session(adapter, 3), checkpoint)
    assert excinfo.value.code == "backend_rejected_request"


def test_a_harvest_bound_that_is_not_an_instant_is_refused() -> None:
    adapter = _adapter(_cursor_solr(5, []))
    window = SyncWindow(until_exclusive='2024"] OR *:* ["')
    with pytest.raises(ConnectorError):
        adapter.next(_session(adapter, 3, window), None)


def test_datestamp_stats_reads_the_earliest_and_counts_the_missing() -> None:
    def select(request: httpx.Request) -> httpx.Response:
        named = dict(_params(request))
        if named.get("rows") == "0":
            return httpx.Response(200, json=_select([]) | {"response": {"numFound": 4, "docs": []}})
        assert named["sort"] == "modified asc"
        return httpx.Response(200, json=_select([{"modified": "2020-01-01T00:00:00Z"}]))

    stats = _adapter(_solr(select)).datestamp_stats("modified", open_scope())
    assert stats == {"earliest": "2020-01-01T00:00:00Z", "missing": 4}


# ---------------------------------------------------------------------------
# Error classification
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "kind", "code"),
    [
        (400, "invalid_configuration", "backend_rejected_request"),
        (401, "access_denied", "backend_access_denied"),
        (403, "access_denied", "backend_access_denied"),
        (404, "invalid_configuration", "backend_rejected_request"),
        (429, "quota", "backend_quota_exceeded"),
        (500, "unavailable", "backend_unavailable"),
        (503, "unavailable", "backend_unavailable"),
    ],
)
def test_solr_statuses_map_onto_the_closed_kinds(status: int, kind: str, code: str) -> None:
    adapter = _adapter(_solr(lambda r: httpx.Response(status, json={"error": {"msg": "x"}})))
    with pytest.raises(ConnectorError) as excinfo:
        adapter.search(authorized(NormalizedQuery(q="x")))
    assert (excinfo.value.kind, excinfo.value.code) == (kind, code)
    assert "solr:8983" not in json.dumps(excinfo.value.details)


@pytest.mark.parametrize(
    "exc", [httpx.ConnectError("refused"), httpx.ReadTimeout("slow"), httpx.ConnectTimeout("x")]
)
def test_unreachable_or_slow_solr_is_unavailable(exc: Exception) -> None:
    def handler(_r: httpx.Request) -> httpx.Response:
        raise exc

    with pytest.raises(ConnectorError) as excinfo:
        _adapter(handler).search(authorized(NormalizedQuery(q="x")))
    assert excinfo.value.kind == "unavailable"


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(200, text="<html>proxy</html>"),
        httpx.Response(200, json=["not", "an", "object"]),
        httpx.Response(200, json={"responseHeader": {"status": 0}}),
    ],
)
def test_an_unusable_answer_is_invalid_data(answer: httpx.Response) -> None:
    adapter = _adapter(_solr(lambda r: answer))
    with pytest.raises(ConnectorError) as excinfo:
        adapter.search(authorized(NormalizedQuery(q="x")))
    assert (excinfo.value.kind, excinfo.value.code) == ("invalid_data", "bad_gateway")


def test_partial_results_are_an_outage_not_a_short_page() -> None:
    body = _select([{"id": "a"}]) | {"responseHeader": {"status": 0, "partialResults": True}}
    adapter = _adapter(_solr(lambda r: httpx.Response(200, json=body)))
    with pytest.raises(ConnectorError) as excinfo:
        adapter.search(authorized(NormalizedQuery(q="x")))
    assert excinfo.value.kind == "unavailable"


def test_ready_is_false_for_a_missing_core() -> None:
    assert _adapter(lambda r: httpx.Response(404, text="no core")).ready() is False


# ---------------------------------------------------------------------------
# Detection: the product and the supported lines
# ---------------------------------------------------------------------------


def _system(version: str, mode: str = "std") -> dict[str, Any]:
    return {
        "responseHeader": {"status": 0, "QTime": 1},
        "mode": mode,
        "lucene": {"solr-spec-version": version, "lucene-spec-version": "x"},
    }


@pytest.mark.parametrize("version", ["9.11.0", "10.1.0", "9.0.0"])
def test_detection_accepts_the_supported_lines(version: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/solr/admin/info/system"
        return httpx.Response(200, json=_system(version))

    detected = _adapter(handler).detect()
    assert detected["distribution"] == "solr"
    assert detected["version"]["number"] == version


@pytest.mark.parametrize("version", ["8.11.4", "11.0.0", "7.7.3", "x.y"])
def test_detection_refuses_a_version_outside_9_and_10(version: str) -> None:
    adapter = _adapter(lambda r: httpx.Response(200, json=_system(version)))
    with pytest.raises(ConnectorError) as excinfo:
        adapter.detect()
    assert (excinfo.value.kind, excinfo.value.code) == (
        "unsupported",
        "unsupported_backend_version",
    )


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(404, text="Not Found"),
        httpx.Response(302, headers={"location": "/solr/"}),
        httpx.Response(400, json={"error": "no such index [admin]"}),
        httpx.Response(200, json={"version": {"number": "8.15.3"}, "tagline": "You Know"}),
        httpx.Response(200, text="<html>Omeka</html>"),
    ],
)
def test_detection_refuses_what_is_not_solr(answer: httpx.Response) -> None:
    with pytest.raises(ConnectorError) as excinfo:
        _adapter(lambda r: answer).detect()
    assert (excinfo.value.kind, excinfo.value.code) == ("unsupported", "unsupported_backend")


def test_detection_keeps_access_denied_distinct() -> None:
    with pytest.raises(ConnectorError) as excinfo:
        _adapter(lambda r: httpx.Response(401)).detect()
    assert excinfo.value.kind == "access_denied"


# ---------------------------------------------------------------------------
# Schema capabilities, administration, configuration
# ---------------------------------------------------------------------------


def _schema_solr(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path.endswith("/schema/fieldtypes"):
        return httpx.Response(
            200,
            json={
                "fieldTypes": [
                    {"name": "string", "class": "solr.StrField"},
                    {"name": "text", "class": "solr.TextField"},
                    {"name": "pdate", "class": "solr.DatePointField"},
                    {"name": "range", "class": "solr.DateRangeField"},
                ]
            },
        )
    if path.endswith("/schema/fields"):
        entries = [
            {"name": "id", "type": "string", "indexed": True, "docValues": True},
            {"name": "title", "type": "text", "indexed": True, "docValues": False},
            {"name": "modified", "type": "pdate", "indexed": True, "docValues": True},
            {"name": "span", "type": "range", "indexed": True, "docValues": False},
            {
                "name": "subject",
                "type": "string",
                "indexed": True,
                "docValues": False,
                "uninvertible": False,
                "multiValued": True,
            },
        ]
        wanted = dict(_params(request)).get("fl")
        if wanted:
            entries = [e for e in entries if e["name"] in wanted.split(",")]
        return httpx.Response(200, json={"fields": entries})
    if path.endswith("/admin/luke"):
        return httpx.Response(200, json={"fields": {"attr_x": {"type": "string"}}})
    if path.endswith("/schema/uniquekey"):
        return httpx.Response(200, json={"uniqueKey": "id"})
    if path.endswith("/admin/info/system"):
        return httpx.Response(200, json=_system("9.11.0"))
    if path.endswith("/admin/cores"):
        return httpx.Response(200, json={"status": {"records": {"index": {"numDocs": 3}}, "b": {}}})
    return httpx.Response(404)


def test_field_caps_are_read_from_the_schema() -> None:
    caps = _adapter(_schema_solr).field_caps(["id", "title", "modified", "span", "subject", "nope"])
    assert caps["id"] == {
        "types": ["keyword"],
        "searchable": True,
        "aggregatable": True,
        "exact": True,
        "multi_valued": False,
    }
    assert caps["title"]["types"] == ["text"] and not caps["title"]["aggregatable"]
    assert caps["modified"]["types"] == ["date"] and caps["modified"]["aggregatable"]
    assert caps["span"]["types"] == ["date_range"]
    # Neither doc values nor an uninvertible index: no sort, no facet.
    assert not caps["subject"]["aggregatable"] and caps["subject"]["multi_valued"]
    assert "nope" not in caps


def test_scan_fields_has_the_mapping_shape_the_wizard_reads() -> None:
    from app.admin_ui.setup_service import extract_index_choices

    indices, fields = extract_index_choices(_adapter(_schema_solr).scan_fields())
    assert indices == ["records"]
    assert fields["modified"] == "date" and fields["title"] == "text"
    assert fields["attr_x"] == "keyword"


def test_standalone_administration_probes() -> None:
    adapter = _adapter(_schema_solr)
    assert adapter.list_sources() == ["b", "records"]
    assert adapter.alias_layout("id").indices == ("records",)
    assert adapter.health() == {"mode": "std", "core": "records", "loaded": True, "num_docs": 3}
    assert adapter.capabilities().enumeration


def test_cloud_alias_layout_names_collections_without_the_identifier() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/admin/info/system"):
            return httpx.Response(200, json=_system("10.1.0", mode="solrcloud"))
        if path.endswith("/admin/collections"):
            return httpx.Response(200, json={"aliases": {"records": "c2,c1"}})
        if path == "/solr/c1/schema/fields":
            return httpx.Response(200, json={"fields": [{"name": "id"}]})
        if path == "/solr/c2/schema/fields":
            return httpx.Response(200, json={"fields": []})
        return httpx.Response(404)

    layout = _adapter(handler).alias_layout("id")
    assert layout.indices == ("c1", "c2")
    assert layout.missing_identifier == ("c2",)


def test_cloud_alias_metadata_refused_is_not_verified() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/admin/info/system"):
            return httpx.Response(200, json=_system("9.11.0", mode="solrcloud"))
        return httpx.Response(403)

    assert _adapter(handler).alias_layout("id").indices is None


def test_without_unique_key_there_is_no_enumeration() -> None:
    adapter = _adapter(lambda r: httpx.Response(200, json={"responseHeader": {"status": 0}}))
    assert adapter.capabilities().enumeration is False


def test_the_adapter_satisfies_the_backend_protocol() -> None:
    assert isinstance(SolrAdapter("http://solr:8983", "records"), BackendAdapter)


def test_the_factory_builds_a_solr_adapter() -> None:
    cfg = AppConfig.model_validate(
        {"backend": {"type": "solr", "url": "http://localhost:8983", "index": "Records_1"}}
    )
    assert isinstance(build_adapter(cfg), SolrAdapter)


@pytest.mark.parametrize("index", ["records", "Records_1", "my.core-2", "_x"])
def test_solr_core_names_are_accepted(index: str) -> None:
    assert BackendConfig(type="solr", index=index).index == index


@pytest.mark.parametrize("index", ["-x", "..", ".", "a/b", "a,b", "a b", "x*", "a%2F", ""])
def test_solr_core_names_that_could_leave_the_path_are_refused(index: str) -> None:
    with pytest.raises(ValueError):
        BackendConfig(type="solr", index=index)


def test_solr_has_no_api_key_scheme() -> None:
    with pytest.raises(ValueError, match="api_key"):
        BackendConfig(
            type="solr",
            url="http://localhost:8983",
            auth={"mode": "api_key", "token": "t"},
        )


def test_an_uppercase_name_is_still_refused_for_elasticsearch() -> None:
    with pytest.raises(ValueError, match="lowercase"):
        BackendConfig(type="elasticsearch", index="Records")


def test_the_solr_url_is_the_server_without_its_context_path() -> None:
    with pytest.raises(ValueError, match="without the /solr"):
        BackendConfig(type="solr", url="http://localhost:8983/solr/", index="records")
    assert BackendConfig(type="solr", url="https://example.org/search", index="r").index == "r"
