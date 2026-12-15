"""Lot L2-S-c: fuzzing what the public can make Silene send to Solr (TST-11, SEC-12, D-7).

A seeded generator mixes Lucene and Solr syntax (local params ``{!``,
macros ``${``, ``$param`` references, qualifiers, wildcards, operators in
every case, URL metacharacters, control characters, bidirectional marks,
Unicode spaces, astral characters, long strings) into query texts, filter
values, sort and facet names, record ids, OAI-PMH arguments and request
ids. Every input goes through the public API to a Solr behind
``httpx.MockTransport``; every request Silene sends is captured and
re-parsed independently of :mod:`app.adapters.solr.syntax`:

- read-only: ``POST`` only to ``/select`` (parameters in a form body,
  none in the URL), ``GET`` for the read-only schema APIs, never
  ``/update`` nor an admin action that writes;
- only Silene's parameter names, each fixed parameter once and unchanged
  (``defType``, ``q.op``, ``mm``, ``uf=-*``, ``qf``, ``echoParams``,
  ``expandMacros=false``);
- the user text only in ``q``, every Lucene special character escaped,
  operator words made literal, no ``${``, and the text unchanged once
  unescaped;
- filter values only after a ``{!term f=...}`` block, verbatim; ``$``
  references only to Silene's own ``silene_q*`` parameters; the
  publication scope on every search;
- no public answer is a 5xx, and every error carries a code.

The real engines get the same corpus in ``tests/real_backend/test_fuzz.py``.
"""

from __future__ import annotations

import json
import random
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl, quote, unquote

import httpx
import pytest
from fastapi.testclient import TestClient

from app.adapters.factory import build_adapter
from app.adapters.solr.adapter import SolrAdapter
from app.connectors.errors import ConnectorError
from app.dependencies import container
from app.mappers.schema_mapper import SchemaMapper
from app.query_policy.engine import QueryPolicyEngine
from app.rate_limit.limiter import InMemoryRateLimiter
from app.schemas.query import NormalizedQuery
from tests._fuzz import ATOMS, SEED, corpus, hostile
from tests._publication import authorized, published
from tests._solr_wire import check_read_only, sent_params

# ---------------------------------------------------------------------------
# Independent re-parse of what reaches Solr
# ---------------------------------------------------------------------------

# Lucene's QueryParser.escape list, written out again here on purpose.
SPECIALS = frozenset('\\+-!():^[]"{}~*?|&/')
OPERATORS = {"AND", "OR", "NOT", "TO"}
SILENE_REF = re.compile(r"^silene_q\d+$")
FIELD = r"[A-Za-z0-9_@][A-Za-z0-9_.@-]*"
TERM = re.compile(r"\{!term f=(" + FIELD + r")\}(.*)", re.S)
BOOL = re.compile(r"\{!bool(?: (?:should|filter)=\$(silene_q\d+))+\}")
INSTANT = r'"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,3})?Z"'
LUCENE = re.compile(
    r"\{!lucene\}(?:\(\*:\* -\*:\*\)"
    r"|\(\*:\* -(?:" + FIELD + r"):\[\* TO \*\]\)"
    r"|(?:" + FIELD + r"):\[(?:\*|" + INSTANT + r") TO (?:\*|" + INSTANT + r")[\]}])"
)
SINGLE = {
    "q",
    "defType",
    "q.op",
    "mm",
    "uf",
    "qf",
    "echoParams",
    "expandMacros",
    "wt",
    "sort",
    "start",
    "rows",
    "fl",
    "json",
    "cursorMark",
}
ALLOWED_HEADERS = {
    "host",
    "accept",
    "accept-encoding",
    "connection",
    "user-agent",
    "x-opaque-id",
    "authorization",
    # A search's form body (``POST /select`` only, see check_read_only).
    "content-type",
    "content-length",
}
SCOPE_FQ = "{!term f=visibility}public"
QF = "title description creator_csv"
FIELDS = {"id", "type", "subject", "visibility", "modified", "date.start", "date.end", "title"}
SORTS = {
    "score desc,id asc",
    "title.keyword asc,id asc",
    "title.keyword desc,id asc",
    "date.start asc,id asc",
    "date.start desc,id asc",
    "modified asc,id asc",
    "modified asc",
}


def unescape(q: str) -> str:
    """``q`` read as the Lucene parsers read it; fails on an unescaped special."""
    out: list[str] = []
    index = 0
    while index < len(q):
        char = q[index]
        if char == "\\":
            assert index + 1 < len(q), f"dangling escape in {q!r}"
            out.append(q[index + 1])
            index += 2
            continue
        last = index == len(q) - 1
        # A suggestion ends with the one wildcard Silene adds.
        assert char not in SPECIALS or (char == "*" and last), f"unescaped {char!r} in {q!r}"
        assert not char.isspace() or char == " ", f"raw whitespace {char!r} in {q!r}"
        out.append(char)
        index += 1
    return "".join(out)


@dataclass
class Expect:
    """What the public sent, so the captured requests can be judged."""

    text: str | None = None
    prefix: bool = False
    values: dict[str, set[str]] = field(default_factory=dict)

    def allows(self, name: str, literal: str) -> bool:
        if name == "visibility" and literal == "public":
            return True
        if name == "type" and literal in {"map", "book"}:  # the collections
            return True
        return literal in self.values.get(name, set())


def check_q(q: str, expect: Expect) -> None:
    assert "${" not in q and "{!" not in q, q
    words = q.split(" ")
    for word in words:
        bare = word[:-1] if expect.prefix and word is words[-1] and word.endswith("*") else word
        if bare.lstrip("\\").upper() in OPERATORS:
            assert bare.startswith("\\"), f"operator left live in {q!r}"
    plain = unescape(q)
    wanted = " ".join((expect.text or "").split())
    assert plain == (wanted + "*" if expect.prefix else wanted), (plain, wanted)


def check_filter(value: str, named: dict[str, str], expect: Expect) -> None:
    term = TERM.fullmatch(value)
    if term:
        name, literal = term.groups()
        assert name in FIELDS, value
        assert expect.allows(name, literal), (name, literal)
        return
    combined = BOOL.fullmatch(value)
    if combined:
        for ref in re.findall(r"\$(silene_q\d+)", value):
            assert ref in named, f"dangling reference {ref}"
        return
    assert LUCENE.fullmatch(value), f"filter Silene did not write: {value!r}"


def check_request(request: httpx.Request, expect: Expect) -> None:
    check_read_only(request)
    path = request.url.path
    assert path.startswith("/solr/records/"), path
    assert "/update" not in path and "/admin/cores" not in path, path
    for header in request.headers:
        assert header.lower() in ALLOWED_HEADERS, header
    opaque = request.headers.get("x-opaque-id")
    assert opaque is None or re.fullmatch(r"[A-Za-z0-9._-]{1,64}", opaque), opaque
    params = sent_params(request)
    names = [name for name, _ in params]
    if not path.endswith("/select"):
        assert path.endswith(("/schema/uniquekey", "/schema/fields", "/schema/fieldtypes"))
        assert set(names) <= {"wt", "fl", "showDefaults", "includeDynamic"}, names
        return
    for name in names:
        assert name in SINGLE or name == "fq" or SILENE_REF.match(name), name
    for name in SINGLE:
        assert names.count(name) <= 1, f"{name} sent twice"
    named = dict(params)
    assert (named["echoParams"], named["expandMacros"], named["wt"]) == ("none", "false", "json")
    if named["defType"] == "edismax":
        assert (named["q.op"], named["mm"], named["uf"]) == ("AND", "100%", "-*")
        assert named["qf"] in {QF, "title"}, named["qf"]
        check_q(named["q"], expect)
    else:
        assert (named["defType"], named["q"]) == ("lucene", "*:*")
        assert not {"q.op", "mm", "uf", "qf"} & set(names)
    fqs = [value for name, value in params if name == "fq"]
    assert SCOPE_FQ in fqs, "the publication scope is on every search"
    for value in fqs + [value for name, value in params if SILENE_REF.match(name)]:
        check_filter(value, named, expect)
    if "sort" in named:
        assert named["sort"] in SORTS, named["sort"]
    if "cursorMark" in named:
        assert re.fullmatch(r"\*|[A-Za-z0-9+/=_-]+", named["cursorMark"])
    assert named.get("fl", "*") in {"*", "title", "id", "modified", "*,modified"}
    assert 0 <= int(named.get("rows", "0")) <= 50
    assert 0 <= int(named.get("start", "0")) <= SolrAdapter.MAX_RESULT_WINDOW
    if "json" in named:
        request_body = json.loads(named["json"])
        assert set(request_body) == {"facet"}, request_body
        for facet in request_body["facet"].values():
            assert facet["field"] in FIELDS and facet["type"] == "terms"


# ---------------------------------------------------------------------------
# A Solr behind MockTransport, served through the public API
# ---------------------------------------------------------------------------

# Solr's default ``formdataUploadLimitInKB`` (2 MiB).
_FORM_LIMIT = 2048 * 1024


@dataclass
class FakeSolr:
    sent: list[httpx.Request] = field(default_factory=list)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.sent.append(request)
        if len(request.content) > _FORM_LIMIT:
            msg = f"content length ({len(request.content)} bytes) exceeds upload limit of 2048 KB"
            return httpx.Response(400, json={"error": {"msg": msg, "code": 400}})
        path = request.url.path
        if path.endswith("/schema/uniquekey"):
            return httpx.Response(200, json={"uniqueKey": "id"})
        if path.endswith("/schema/fieldtypes"):
            types = [
                {"name": "string", "class": "solr.StrField"},
                {"name": "pdate", "class": "solr.DatePointField"},
            ]
            return httpx.Response(200, json={"fieldTypes": types})
        if path.endswith("/schema/fields"):
            fields = [
                {"name": "id", "type": "string", "indexed": True, "docValues": True},
                {"name": "modified", "type": "pdate", "indexed": True, "docValues": True},
            ]
            return httpx.Response(200, json={"fields": fields})
        named = dict(sent_params(request))
        body: dict[str, Any] = {
            "responseHeader": {"status": 0},
            "response": {"numFound": 0, "start": 0, "numFoundExact": True, "docs": []},
        }
        if "cursorMark" in named:
            body["nextCursorMark"] = named["cursorMark"]
        return httpx.Response(200, json=body)


def _config() -> Any:
    cfg = published(
        {
            "backend": {"type": "solr", "url": "http://solr:8983", "index": "records"},
            "mapping": {
                "id": {"source": "id"},
                "type": {"source": "type"},
                "title": {"source": "title"},
                "description": {"source": "description"},
                "creators": {"source": "creator_csv", "mode": "split_list", "separator": ";"},
                "subjects": {"source": "subject", "mode": "direct"},
                "timestamps.updated_at": {"source": "modified"},
                "date.start": {"source": "date.start", "mode": "direct"},
                "date.end": {"source": "date.end", "mode": "direct"},
            },
            "query_fields": {"fields": {"title": "title.keyword"}, "tiebreaker": "id"},
            "oai": {
                "enabled": True,
                "datestamp_field": "modified",
                "repository_identifier": "silene.test",
                "admin_email": "oai@example.org",
                "direct_completeness_acknowledged": True,
            },
        },
        scope={
            "visibility": {
                "strategy": "field_predicate",
                "field": "visibility",
                "values": ["public"],
            },
            "collections": [
                {"id": "maps", "label": "Maps", "predicate": {"field": "type", "values": ["map"]}},
                {
                    "id": "books",
                    "label": "Books",
                    "predicate": {"field": "type", "values": ["book"]},
                },
            ],
        },
        fields={
            "id": {"display": True},
            "type": {"display": True, "filter": True, "facet": True},
            "title": {"display": True, "search": True, "sort": True, "suggest": True},
            "description": {"display": True, "search": True},
            "creators": {"display": True, "search": True},
            "subjects": {"display": True, "filter": True, "facet": True},
            "date": {"display": True, "filter": True, "sort": True},
            "timestamps": {"display": True},
        },
        anonymous_capabilities=["search", "oai"],
    )
    profile = cfg.profiles[cfg.security_profile]
    profile.allow_empty_query = True
    return cfg


@pytest.fixture
def solr() -> Iterator[tuple[TestClient, FakeSolr]]:
    from app.main import app

    cfg = _config()
    fake = FakeSolr()
    adapter = build_adapter(cfg)
    assert isinstance(adapter, SolrAdapter)
    adapter.client = httpx.Client(transport=httpx.MockTransport(fake))
    adapter.max_retries = 0
    container.config = cfg
    container.adapter = adapter
    container.mapper = SchemaMapper(cfg)
    container.policy = QueryPolicyEngine(cfg)
    # Thousands of requests from one client: lift the public quota.
    container.rate_limiter = InMemoryRateLimiter(max_requests=100_000, window_seconds=60)
    with TestClient(app) as client:
        yield client, fake


def _judge(response: httpx.Response, fake: FakeSolr, expect: Expect) -> None:
    assert response.status_code < 500, (response.status_code, response.text[:300])
    if response.status_code >= 400:
        code = response.json()["error"]["code"]
        assert re.fullmatch(r"[a-z_]+", code) and code != "backend_rejected_request", code
    for request in fake.sent:
        check_request(request, expect)
    fake.sent.clear()


def _oai_judge(response: httpx.Response, fake: FakeSolr, expect: Expect) -> None:
    assert response.status_code == 200, response.text[:300]
    root = ET.fromstring(response.text)
    for error in root.iter("{http://www.openarchives.org/OAI/2.0/}error"):
        assert error.get("code") in {
            "badArgument",
            "badResumptionToken",
            "badVerb",
            "cannotDisseminateFormat",
            "idDoesNotExist",
            "noRecordsMatch",
            "noSetHierarchy",
        }, error.get("code")
    _judge(response, fake, expect)


# ---------------------------------------------------------------------------
# The fuzz, surface by surface
# ---------------------------------------------------------------------------


def test_fuzz_search_text_filters_sorts_and_facets(solr: tuple[TestClient, FakeSolr]) -> None:
    client, fake = solr
    rng = random.Random(SEED)
    sent_any = 0
    for text in corpus(rng, 300, max_len=520):
        values = [hostile(rng, 260) for _ in range(rng.randint(1, 3))]
        params: list[tuple[str, str]] = [("q", text), ("page_size", "5")]
        params += [("type", v) for v in values]
        params.append(("subject", text[:256]))
        draw = rng.random()
        if draw < 0.2:
            params.append(("sort", rng.choice(["title_asc", "date_desc", hostile(rng, 40)])))
        elif draw < 0.4:
            params.append(("facet", rng.choice(["type", "subjects", hostile(rng, 40)])))
        expect = Expect(
            text=text,
            values={"type": set(values), "subject": {text[:256]}},
        )
        response = client.get("/v1/search", params=params)
        sent_any += bool(fake.sent)
        _judge(response, fake, expect)
        facets = client.get("/v1/facets", params=[("facet", "type"), *params[2:]])
        _judge(facets, fake, Expect(values=expect.values))
    # Most inputs are valid queries that did reach Solr.
    assert sent_any > 200


def test_fuzz_raw_query_strings_never_add_a_solr_parameter(
    solr: tuple[TestClient, FakeSolr],
) -> None:
    client, fake = solr
    rng = random.Random(SEED + 1)
    raws = [
        "q=atlas&defType=lucene",
        "q=atlas%26defType%3Dlucene",
        "q=atlas&fq=*:*&fq={!lucene}*:*",
        "q=a&q=b",
        "q=atlas&type=a%00b",
        "q=atlas&type=%7B!lucene%7D*:*",
        "q=atlas&expandMacros=true",
        "q=atlas&json={}",
        "q=atlas&qt=/update&stream.body=%3Cdelete/%3E",
        "q=%24%7Bnope:priv-0%7D",
        "q=atlas;fq=*:*",
        "q=atlas&sort=visibility%20asc",
        "q=atlas&facet=visibility",
        "q=atlas&page=1001&page_size=10",
        "q=atlas&page=-1",
        "q=%ED%A0%80",  # a lone surrogate, UTF-8 encoded
        "q=%C0%AF",
        "q=%FF%FE",
    ]
    raws += [quote(hostile(rng, 200), safe="&=%") for _ in range(100)]
    for raw in raws:
        response = client.get("/v1/search?" + raw)
        query = dict(parse_qsl(raw, keep_blank_values=True))
        expect = Expect(text=query.get("q"), values={"type": {query.get("type", "")}})
        assert response.status_code < 500, (raw, response.text[:300])
        if response.status_code >= 400:
            assert response.json()["error"]["code"] != "backend_rejected_request"
        for request in fake.sent:
            if not request.url.path.endswith("/select"):
                continue
            params = sent_params(request)
            names = {name for name, _ in params}
            assert names <= SINGLE | {"fq"} | {n for n in names if SILENE_REF.match(n)}
            assert dict(params)["expandMacros"] == "false"
            assert dict(params).get("defType") in {"edismax", "lucene"}
        fake.sent.clear()
        del expect


def test_fuzz_record_ids(solr: tuple[TestClient, FakeSolr]) -> None:
    client, fake = solr
    rng = random.Random(SEED + 2)
    for record_id in corpus(rng, 200, max_len=520):
        path = "/v1/records/" + quote(record_id, safe="")
        response = client.get(path, headers={"accept": "application/ld+json"})
        # Starlette's TestClient decodes the path twice (``unquote`` of an
        # already decoded path); Uvicorn decodes it once.
        _judge(response, fake, Expect(values={"id": {record_id, unquote(record_id)}}))
        assert response.status_code in {400, 404}, (record_id, response.status_code)


def test_fuzz_suggest_prefixes(solr: tuple[TestClient, FakeSolr]) -> None:
    client, fake = solr
    rng = random.Random(SEED + 3)
    for prefix in corpus(rng, 200, max_len=110):
        response = client.get("/v1/suggest", params={"q": prefix, "limit": "5"})
        _judge(response, fake, Expect(text=prefix.strip(), prefix=True))


def test_fuzz_oai_arguments(solr: tuple[TestClient, FakeSolr]) -> None:
    client, fake = solr
    rng = random.Random(SEED + 4)
    for value in corpus(rng, 120, max_len=300):
        identifier = "oai:silene.test:" + value
        cases: list[tuple[dict[str, str], Expect]] = [
            (
                {"verb": "GetRecord", "metadataPrefix": "oai_dc", "identifier": identifier},
                # The local part of an OAI identifier is percent-decoded.
                Expect(values={"id": {value, unquote(value)}}),
            ),
            ({"verb": "ListIdentifiers", "metadataPrefix": "oai_dc", "set": value}, Expect()),
            ({"verb": "ListRecords", "metadataPrefix": "oai_dc", "from": value}, Expect()),
            ({"verb": "ListIdentifiers", "metadataPrefix": "oai_dc", "until": value}, Expect()),
            ({"verb": "ListRecords", "resumptionToken": value}, Expect()),
            ({"verb": value, "identifier": identifier}, Expect()),
        ]
        for params, expect in cases:
            _oai_judge(client.get("/v1/oai", params=params), fake, expect)
    # The harvest and its window reach Solr as Silene writes them (sets
    # are a mirror feature: a direct source answers noSetHierarchy).
    for params in (
        {"verb": "ListRecords", "metadataPrefix": "oai_dc"},
        {"verb": "ListIdentifiers", "metadataPrefix": "oai_dc", "from": "2024-01-01"},
        {"verb": "Identify"},
    ):
        response = client.get("/v1/oai", params=params)
        assert fake.sent, params
        _oai_judge(response, fake, Expect())


def test_fuzz_request_ids_never_reach_solr_unchecked(solr: tuple[TestClient, FakeSolr]) -> None:
    client, fake = solr
    rng = random.Random(SEED + 5)
    printable = [a for a in ATOMS if a.isascii() and a.isprintable()]
    for _ in range(150):
        rid = "".join(rng.choice(printable) for _ in range(rng.randint(1, 12)))
        response = client.get("/v1/search", params={"q": "atlas"}, headers={"x-request-id": rid})
        _judge(response, fake, Expect(text="atlas"))
        assert response.headers["x-request-id"] != rid or re.fullmatch(r"[A-Za-z0-9._-]+", rid)


# ---------------------------------------------------------------------------
# Regressions found by the fuzz (lot L2-S-c)
# ---------------------------------------------------------------------------


def test_macro_expansion_is_off_on_every_select(solr: tuple[TestClient, FakeSolr]) -> None:
    """Solr expands ``${x:default}`` in any parameter unless told not to.

    Without ``expandMacros=false``, ``/v1/records/${x:pub-0}`` answered
    with record ``pub-0`` under an id that is not its own, and a filter
    value ``${silene_q0}`` made Solr recurse until it refused the query
    (a 502 caused by public input).
    """
    client, fake = solr
    for path in (
        "/v1/records/" + quote("${x:pub-0}", safe=""),
        "/v1/search?q=atlas&type=" + quote("${silene_q0}") + "&type=book",
        "/v1/suggest?q=" + quote("${q}"),
        "/v1/oai?verb=GetRecord&metadataPrefix=oai_dc&identifier="
        + quote("oai:silene.test:${x:pub-0}"),
    ):
        client.get(path)
        selects = [r for r in fake.sent if r.url.path.endswith("/select")]
        assert selects, path
        for request in selects:
            params = sent_params(request)
            assert [v for n, v in params if n == "expandMacros"] == ["false"], path
        fake.sent.clear()


def test_the_largest_public_query_fits_solr_s_form_limit(
    solr: tuple[TestClient, FakeSolr],
) -> None:
    """Silene's limits allowed a query string Jetty refuses (414 above 8 KiB).

    It was refused (first ``502``, then ``400``) although within the
    public limits; searches are now ``POST`` with a form body, which
    Solr caps at 2 MiB: the widest query the policy allows stays far
    below (lot L2-S review, finding 1).
    """
    client, fake = solr
    # As wide as a test client's URL allows (64 KiB): 25 values of 256
    # ideographs, nine bytes each once percent-encoded.
    filters = [("type", f"{i:02d}" + "東" * 254) for i in range(25)]
    response = client.get("/v1/search", params=[("q", "東" * 512), *filters])
    assert response.status_code == 200, response.text
    (select,) = [r for r in fake.sent if r.url.path.endswith("/select")]
    assert 8192 < len(select.content) < _FORM_LIMIT // 2


def test_a_query_over_solr_s_form_limit_is_a_neutral_400() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/schema/uniquekey"):
            return httpx.Response(200, json={"uniqueKey": "id"})
        return FakeSolr()(request)

    adapter = SolrAdapter(
        "http://solr:8983",
        "records",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        max_retries=0,
    )
    query = NormalizedQuery(q="atlas", filters={"type": ["x" * (3 * 1024 * 1024)]})
    with pytest.raises(ConnectorError) as excinfo:
        adapter.search(authorized(query))
    assert (excinfo.value.code, excinfo.value.status_code) == ("unsupported_operation", 400)
    assert "fewer" not in excinfo.value.message


def test_facets_travel_in_the_json_parameter_which_solr_reads_without_macros(
    solr: tuple[TestClient, FakeSolr],
) -> None:
    """With ``expandMacros=false``, Solr 9.11 and 10.1 silently ignore the
    ``json.facet`` shorthand (every facet came back empty on the real
    suites); the ``json`` parameter is read either way."""
    client, fake = solr
    client.get("/v1/facets", params={"facet": "type"})
    (select,) = [r for r in fake.sent if r.url.path.endswith("/select")]
    params = dict(sent_params(select))
    assert "json.facet" not in params
    assert json.loads(params["json"])["facet"]["type"]["field"] == "type"
    assert params["expandMacros"] == "false"
