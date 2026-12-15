"""Lot L2-S: fixes of the independent review (decision D-7).

Each test names the review finding it pins. The real Solr 9.11 and 10.1
cover the same ground in ``tests/real_backend`` (``test_real_backend.py``
and ``test_fuzz.py``).
"""

from __future__ import annotations

import base64
import json
from typing import Any

import httpx
import pytest

from app.adapters.solr.adapter import SolrAdapter
from app.adapters.solr.syntax import checked_field, instant, period_start
from app.admin_ui.capability_check import CapabilityIssue, check_capabilities
from app.connectors.contracts import MAX_CHECKPOINT_TEXT, SyncWindow
from app.connectors.errors import ConnectorError
from app.errors import AppError
from app.publication.scope import _ISSUER, Clause, PublicationScope
from app.schemas.query import NormalizedQuery
from tests._publication import authorized, open_scope, published
from tests._solr_wire import FORM, check_read_only, sent_params
from tests.security.test_v1_l2s_solr import _adapter, _cursor_solr, _select, _solr, _system

# ---------------------------------------------------------------------------
# Finding 1: searches are POST with a form body; probes stay GET
# ---------------------------------------------------------------------------


def test_a_search_is_a_post_to_select_with_every_parameter_in_the_body() -> None:
    seen: list[httpx.Request] = []

    def select(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_select([]))

    values = ["é" * 256 for _ in range(10)]
    _adapter(_solr(select)).search(authorized(NormalizedQuery(q="atlas", filters={"type": values})))
    (request,) = seen
    assert (request.method, request.url.path, request.url.query) == (
        "POST",
        "/solr/records/select",
        b"",
    )
    assert request.headers["content-type"] == FORM
    params = sent_params(request)
    assert ("q", "atlas") in params and ("expandMacros", "false") in params
    assert {v for n, v in params if n.startswith("silene_q")} == {"{!term f=type}" + "é" * 256}
    # Far over Jetty's 8 KiB request line, which a GET could not carry.
    assert len(request.content) > 8192


def test_probes_are_get_and_the_invariant_refuses_anything_that_writes() -> None:
    adapter = _adapter(lambda r: httpx.Response(200, json={"uniqueKey": "id"}))
    sent: list[httpx.Request] = []
    adapter.client = httpx.Client(
        transport=httpx.MockTransport(
            lambda r: sent.append(r) or httpx.Response(200, json={"uniqueKey": "id"})
        )
    )
    adapter.unique_key()
    assert [r.method for r in sent] == ["GET"]
    check_read_only(sent[0])
    for method, url in (
        ("POST", "http://solr:8983/solr/records/update"),
        ("POST", "http://solr:8983/solr/records/schema"),
        ("POST", "http://solr:8983/solr/records/select?q=x"),
        ("GET", "http://solr:8983/solr/records/select?q=x"),
        ("GET", "http://solr:8983/solr/admin/cores?action=UNLOAD&core=records"),
        ("GET", "http://solr:8983/solr/admin/collections?action=DELETE&name=records"),
        ("DELETE", "http://solr:8983/solr/records"),
    ):
        request = httpx.Request(method, url, headers={"content-type": FORM})
        with pytest.raises(AssertionError):
            check_read_only(request)


@pytest.mark.parametrize(
    ("answer", "limit"),
    [
        (
            httpx.Response(
                400,
                json={
                    "error": {
                        "msg": "application/x-www-form-urlencoded content length "
                        "(3145792 bytes) exceeds upload limit of 2048 KB",
                        "code": 400,
                    }
                },
            ),
            "request_size",
        ),
        (httpx.Response(413, text="<h1>413</h1>"), "request_size"),
        (
            httpx.Response(500, json={"error": {"msg": "maxClauseCount is set to 1024"}}),
            "boolean_clauses",
        ),
    ],
)
def test_solr_size_limits_are_a_neutral_typed_error(answer: httpx.Response, limit: str) -> None:
    adapter = _adapter(_solr(lambda r: answer))
    with pytest.raises(ConnectorError) as excinfo:
        adapter.search(authorized(NormalizedQuery(q="atlas")))
    error = excinfo.value
    assert (error.code, error.status_code, error.details["limit"]) == (
        "unsupported_operation",
        400,
        limit,
    )
    # The scope may be the cause: the caller is not told to send less.
    assert "fewer" not in error.message and "larger than this source accepts" in error.message


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(400, json={"error": {"msg": "undefined field nope"}}),
        httpx.Response(414, text="URI Too Long"),
        httpx.Response(400, text="not json"),
    ],
)
def test_other_refusals_stay_a_rejected_request(answer: httpx.Response) -> None:
    adapter = _adapter(_solr(lambda r: answer))
    with pytest.raises(ConnectorError) as excinfo:
        adapter.search(authorized(NormalizedQuery(q="atlas")))
    assert excinfo.value.code == "backend_rejected_request"


def _scope(groups: int, values: int) -> PublicationScope:
    any_of = tuple(
        (Clause("type", tuple(f"g{g}v{v}" for v in range(values))),) for g in range(groups)
    )
    return PublicationScope(
        revision=1,
        required=(Clause("visibility", ("public",)),),
        any_of=any_of,
        collections=tuple(f"c{g}" for g in range(groups)),
        _token=_ISSUER,
    )


def test_probe_scope_runs_one_scoped_count() -> None:
    seen: list[list[tuple[str, str]]] = []

    def select(request: httpx.Request) -> httpx.Response:
        seen.append(sent_params(request))
        return httpx.Response(200, json=_select([]))

    _adapter(_solr(select)).probe_scope(_scope(100, 1))
    (params,) = seen
    named = dict(params)
    assert (named["rows"], named["q"], named["expandMacros"]) == ("0", "*:*", "false")
    fqs = [v for n, v in params if n == "fq"]
    assert "{!term f=visibility}public" in fqs
    assert sum(v.startswith("{!term f=type}") for n, v in params if n.startswith("silene_q")) == 100


def _probe_config() -> Any:
    return published(
        {"backend": {"type": "solr", "url": "http://solr:8983", "index": "records"}},
        scope={
            "visibility": {
                "strategy": "field_predicate",
                "field": "visibility",
                "values": ["public"],
            },
            "collections": [
                {
                    "id": f"c{g}",
                    "label": f"C{g}",
                    "predicate": {"field": "type", "values": [f"g{g}v{v}" for v in range(50)]},
                }
                for g in range(30)
            ],
        },
    )


class _ProbedSolr:
    """The capability check's view of a Solr: every field fits; ``probe_scope`` as told."""

    def __init__(self, error: ConnectorError | None) -> None:
        self.error = error
        self.probed: list[PublicationScope] = []

    def field_caps(self, fields: list[str]) -> dict[str, dict[str, Any]]:
        cap = {
            "types": ["keyword"],
            "searchable": True,
            "aggregatable": True,
            "exact": True,
            "multi_valued": False,
        }
        return {f: dict(cap, types=["date"] if f == "modified" else ["keyword"]) for f in fields}

    def alias_layout(self, identifier_field: str | None) -> Any:
        from app.adapters.base import AliasLayout

        return AliasLayout(indices=("records",))

    def probe_scope(self, scope: PublicationScope) -> None:
        self.probed.append(scope)
        if self.error is not None:
            raise self.error


def test_a_scope_solr_cannot_serve_blocks_publication() -> None:
    """30 collections of 50 values: 1501 terms, over Solr's 1024 clauses."""
    too_large = ConnectorError(
        "unsupported",
        "This request is larger than this source accepts",
        {"limit": "boolean_clauses"},
        code="unsupported_operation",
        status_code=400,
    )
    adapter = _ProbedSolr(too_large)
    issues = check_capabilities(_probe_config(), adapter)  # type: ignore[arg-type]
    (scope,) = adapter.probed
    assert len(scope.any_of) == 30
    blocking = [i for i in issues if i.blocking]
    assert [(i.field, i.problem) for i in blocking] == [("publication.scope", "scope_too_large")]
    assert "maxBooleanClauses" in blocking[0].message


def test_a_scope_solr_serves_passes_and_other_failures_are_not_hidden() -> None:
    assert not [i for i in check_capabilities(_probe_config(), _ProbedSolr(None)) if i.blocking]  # type: ignore[arg-type]
    down = ConnectorError("unavailable", "Backend is unavailable")
    with pytest.raises(ConnectorError):
        check_capabilities(_probe_config(), _ProbedSolr(down))  # type: ignore[arg-type]


def test_the_scope_probe_waits_for_the_field_checks() -> None:
    adapter = _ProbedSolr(None)
    adapter.field_caps = lambda fields: {}  # type: ignore[method-assign]
    issues = check_capabilities(_probe_config(), adapter)  # type: ignore[arg-type]
    assert any(i.blocking for i in issues) and adapter.probed == []
    assert CapabilityIssue("publication.scope", "Publication scope", "scope_too_large").message


# ---------------------------------------------------------------------------
# Finding 3: a cursorMark is bounded by what a resumption token carries
# ---------------------------------------------------------------------------


def _long_cursor_solr(length: int) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/schema/uniquekey"):
            return httpx.Response(200, json={"uniqueKey": "id"})
        body = _select([{"id": "r1", "modified": "2024-01-01T00:00:00Z"}])
        body["nextCursorMark"] = "A" * length
        return httpx.Response(200, json=body)

    return handler


def _session(adapter: SolrAdapter) -> Any:
    return adapter.begin(
        open_scope(),
        SyncWindow(until_exclusive="2030-01-01T00:00:00Z"),
        datestamp_field="modified",
        page_size=1,
    )


def test_a_cursor_up_to_the_token_capacity_is_kept() -> None:
    adapter = _adapter(_long_cursor_solr(MAX_CHECKPOINT_TEXT))
    page = adapter.next(_session(adapter), None)
    assert page.items[0].checkpoint == ("A" * MAX_CHECKPOINT_TEXT, 0)
    assert MAX_CHECKPOINT_TEXT > 1024  # the old cap broke ~800-character ids


def test_a_cursor_too_long_for_a_token_is_a_specific_typed_error() -> None:
    adapter = _adapter(_long_cursor_solr(MAX_CHECKPOINT_TEXT + 1))
    with pytest.raises(ConnectorError) as excinfo:
        adapter.next(_session(adapter), None)
    error = excinfo.value
    assert (error.kind, error.code, error.status_code) == (
        "invalid_configuration",
        "invalid_configuration",
        500,
    )
    assert "resumption token" in error.message and "tie-breaker" in error.message
    assert error.details["cursor_length"] == MAX_CHECKPOINT_TEXT + 1


def test_a_checkpoint_longer_than_a_token_carries_is_refused() -> None:
    adapter = _adapter(_cursor_solr(3, []))
    with pytest.raises(ConnectorError) as excinfo:
        adapter.next(_session(adapter), ("A" * (MAX_CHECKPOINT_TEXT + 1), 0))
    assert excinfo.value.code == "backend_rejected_request"


def test_a_resumption_token_carries_the_longest_checkpoint_at_its_widest() -> None:
    from datetime import datetime, timezone

    from app.oai_provider import _MAX_TOKEN_LENGTH, _Token

    token = _Token(
        verb="ListIdentifiers",
        metadata_prefix="oai_dc",
        search_after=["A" * MAX_CHECKPOINT_TEXT, 500],
        bound="2026-12-15T00:00:00Z",
        from_="2024-01-01T00:00:00Z",
        until="2026-12-14T23:59:59Z",
        offset=10**12,
        expires=10**10,
        context="c" * 24,
        total=10**12,
    )
    raw = token.encode()
    assert len(raw) <= _MAX_TOKEN_LENGTH
    decoded = _Token.decode(
        raw, verb="ListIdentifiers", context="c" * 24, now=datetime(2026, 1, 1, tzinfo=timezone.utc)
    )
    assert decoded is not None and decoded.search_after[0] == "A" * MAX_CHECKPOINT_TEXT


def test_a_token_silene_would_refuse_is_never_issued() -> None:
    from app.oai_provider import _Token

    token = _Token(
        verb="ListRecords",
        metadata_prefix="oai_dc",
        search_after=["A" * 1200, "B" * 1200],
        bound="2026-12-15T00:00:00Z",
    )
    with pytest.raises(AppError) as excinfo:
        token.encode()
    assert (excinfo.value.code, excinfo.value.status_code) == ("invalid_configuration", 500)
    assert "resumption token" in excinfo.value.message


# ---------------------------------------------------------------------------
# Finding 4: the level check identifies Solr as detection does
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        {"lucene": {"solr-spec-version": "9.11.0"}},
        {"mode": "std", "lucene": {"solr-spec-version": "9.11.0", "lucene-spec-version": "x"}},
        {
            "responseHeader": {"status": 1},
            "mode": "std",
            "lucene": {"solr-spec-version": "9.11.0", "lucene-spec-version": "x"},
        },
        {
            "responseHeader": {"status": 0},
            "mode": "other",
            "lucene": {"solr-spec-version": "9.11.0", "lucene-spec-version": "x"},
        },
        {"responseHeader": {"status": 0}, "mode": "std", "lucene": {"solr-spec-version": "9.11"}},
    ],
)
def test_system_info_needs_the_whole_shape_detection_needs(body: dict[str, Any]) -> None:
    adapter = _adapter(lambda r: httpx.Response(200, json=body))
    for call in (adapter.detect, adapter.system_info):
        with pytest.raises(ConnectorError) as excinfo:
            call()
        assert excinfo.value.code == "unsupported_backend"
    with pytest.raises(ConnectorError) as excinfo:
        SolrAdapter.describe(body)
    assert excinfo.value.code == "unsupported_backend"
    assert SolrAdapter.describe(_system("9.11.0"))["version"]["number"] == "9.11.0"


# ---------------------------------------------------------------------------
# Finding 5: a standalone core without config-read
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("status", [401, 403])
def test_without_config_read_the_alias_is_not_verified_and_health_says_why(status: int) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/solr/admin/info/system":
            return httpx.Response(status)
        if path.endswith("/select"):
            return httpx.Response(200, json=_select([]))
        return httpx.Response(404)

    adapter = _adapter(handler)
    assert adapter.alias_layout("id").indices is None
    health = adapter.health()
    assert health["mode"] is None and health["core"] == "records" and health["ready"] is True
    assert "config-read" in health["note"]


def test_other_system_info_failures_still_raise() -> None:
    adapter = _adapter(lambda r: httpx.Response(503))
    with pytest.raises(ConnectorError) as excinfo:
        adapter.alias_layout("id")
    assert excinfo.value.kind == "unavailable"


# ---------------------------------------------------------------------------
# Finding 9: anchors never accept a trailing newline
# ---------------------------------------------------------------------------


def test_a_trailing_newline_is_refused_everywhere() -> None:
    with pytest.raises(ConnectorError):
        checked_field("title\n")
    with pytest.raises(ConnectorError):
        instant("2024-01-01T00:00:00Z\n")
    with pytest.raises(ConnectorError):
        period_start("1900\n")
    adapter = _adapter(_cursor_solr(3, []))
    with pytest.raises(ConnectorError) as excinfo:
        adapter.next(_session(adapter), (base64.b64encode(b"pos:1").decode() + "\n", 0))
    assert excinfo.value.code == "backend_rejected_request"


# ---------------------------------------------------------------------------
# Finding 10: collection names read from LISTALIASES are checked
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("target", ["c1,../admin", "c1,c2/../x", "c1,-c2", "c1,c 2", "c1,%2e%2e"])
def test_an_alias_target_that_is_not_a_solr_name_is_not_read(target: str) -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        path = request.url.path
        if path.endswith("/admin/info/system"):
            return httpx.Response(200, json=_system("9.11.0", mode="solrcloud"))
        if path.endswith("/admin/collections"):
            return httpx.Response(200, json={"aliases": {"records": target}})
        return httpx.Response(200, json={"fields": [{"name": "id"}]})

    assert _adapter(handler).alias_layout("id").indices is None
    assert not [p for p in seen if p.endswith("/schema/fields")]


def test_the_facet_request_is_valid_json_with_refine() -> None:
    seen: list[list[tuple[str, str]]] = []

    def select(request: httpx.Request) -> httpx.Response:
        seen.append(sent_params(request))
        return httpx.Response(200, json=_select([]))

    _adapter(_solr(select)).get_facets(authorized(NormalizedQuery(facets=["type"])))
    facet = json.loads(dict(seen[0])["json"])["facet"]["type"]
    assert facet["refine"] is True and facet["type"] == "terms"
