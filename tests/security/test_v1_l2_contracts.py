"""Lot L2-a: connector contracts and the closed error taxonomy (spec V1 §3).

Every connector returns typed results (``SearchPage``, ``HarvestPage``,
``Capabilities``) and reports failures as a :class:`ConnectorError` of one
of seven kinds. Nothing outside ``app/adapters`` reads an engine's wire
format.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.adapters.elasticsearch.adapter import ElasticsearchAdapter
from app.adapters.opensearch.adapter import OpenSearchAdapter
from app.adapters.solr.adapter import SolrAdapter
from app.connectors.contracts import (
    Capabilities,
    HarvestAdapter,
    HarvestPage,
    ReadAdapter,
    SearchPage,
)
from app.connectors.errors import CONNECTOR_ERROR_KINDS, ConnectorError, allowed_codes
from app.schemas.query import NormalizedQuery
from tests._fakes import FakeAdapter, harvest_page
from tests._publication import authorized, open_scope

APP = Path(__file__).resolve().parents[2] / "app"


def _es(handler: Any, cls: type[ElasticsearchAdapter] = ElasticsearchAdapter) -> Any:
    return cls(
        "http://es:9200",
        "idx",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        max_retries=0,
        retry_backoff_seconds=0,
    )


# ---------------------------------------------------------------------------
# Taxonomy
# ---------------------------------------------------------------------------


def test_taxonomy_has_exactly_the_seven_kinds_of_the_spec() -> None:
    # The seven of spec V1 §3.3, plus ``saturated`` (decision I-53, lot
    # L8-l): Silene's own ceiling of calls to the source is reached.
    assert CONNECTOR_ERROR_KINDS == {
        "saturated",
        "access_denied",
        "unsupported",
        "unavailable",
        "invalid_configuration",
        "invalid_data",
        "quota",
        "security_undetermined",
    }


@pytest.mark.parametrize("kind", sorted(CONNECTOR_ERROR_KINDS))
def test_each_kind_defaults_to_its_first_code(kind: str) -> None:
    error = ConnectorError(kind, "x")  # type: ignore[arg-type]
    assert error.kind == kind
    assert error.code == allowed_codes(kind)[0]
    assert error.status_code in {502, 503}


def test_a_code_foreign_to_the_kind_is_refused() -> None:
    with pytest.raises(ValueError):
        ConnectorError("quota", "x", code="backend_unavailable")
    with pytest.raises(ValueError):
        ConnectorError("nonsense", "x")  # type: ignore[arg-type]


def test_security_undetermined_is_a_503_that_blocks() -> None:
    error = ConnectorError("security_undetermined", "visibility unknown")
    assert (error.code, error.status_code) == ("security_undetermined", 503)


# ---------------------------------------------------------------------------
# Elasticsearch / OpenSearch answers mapped onto the taxonomy
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "kind", "code", "http"),
    [
        (401, "access_denied", "backend_access_denied", 502),
        (403, "access_denied", "backend_access_denied", 502),
        (429, "quota", "backend_quota_exceeded", 503),
        (400, "invalid_configuration", "backend_rejected_request", 502),
        (404, "invalid_configuration", "backend_rejected_request", 502),
        (500, "unavailable", "backend_unavailable", 503),
        (503, "unavailable", "backend_unavailable", 503),
    ],
)
@pytest.mark.parametrize("cls", [ElasticsearchAdapter, OpenSearchAdapter])
def test_backend_statuses_map_onto_kinds(
    cls: type[ElasticsearchAdapter], status: int, kind: str, code: str, http: int
) -> None:
    adapter = _es(lambda _r: httpx.Response(status, json={"error": "x"}), cls)
    with pytest.raises(ConnectorError) as excinfo:
        adapter.search(authorized(NormalizedQuery(q="x")))
    assert (excinfo.value.kind, excinfo.value.code, excinfo.value.status_code) == (
        kind,
        code,
        http,
    )
    assert "es:9200" not in json.dumps(excinfo.value.details)


def test_unreachable_backend_is_unavailable() -> None:
    def handler(_r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(ConnectorError) as excinfo:
        _es(handler).search(authorized(NormalizedQuery(q="x")))
    assert excinfo.value.kind == "unavailable"


def test_non_json_answer_is_invalid_data() -> None:
    adapter = _es(lambda _r: httpx.Response(200, text="<html>proxy</html>"))
    with pytest.raises(ConnectorError) as excinfo:
        adapter.search(authorized(NormalizedQuery(q="x")))
    assert (excinfo.value.kind, excinfo.value.code) == ("invalid_data", "bad_gateway")


def test_wrong_product_is_unsupported() -> None:
    adapter = _es(
        lambda _r: httpx.Response(
            200, json={"version": {"number": "2.19.0", "distribution": "opensearch"}}
        )
    )
    with pytest.raises(ConnectorError) as excinfo:
        adapter.detect()
    assert (excinfo.value.kind, excinfo.value.code) == ("unsupported", "unsupported_backend")


# ---------------------------------------------------------------------------
# Typed results
# ---------------------------------------------------------------------------


def test_search_returns_a_page_with_ids_totals_and_facets() -> None:
    def handler(_r: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "hits": {
                    "total": {"value": 10000, "relation": "gte"},
                    "hits": [{"_id": "a", "_source": {"title": "T"}}, "junk"],
                },
                "aggregations": {"type": {"buckets": [{"key": "book", "doc_count": 3}]}},
            },
        )

    page = _es(handler).search(authorized(NormalizedQuery(q="x", facets=["type"])))
    assert isinstance(page, SearchPage)
    assert page.documents == ({"title": "T", "_id": "a"},)
    assert (page.total, page.total_exact) == (10000, False)
    assert page.facets == {"type": {"book": 3}}


def test_harvest_items_carry_document_datestamp_and_checkpoint() -> None:
    def handler(_r: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "hits": {
                    "total": {"value": 1},
                    "hits": [{"_id": "a", "_source": {"id": "a"}, "sort": [1700000000000, "a"]}],
                }
            },
        )

    page = harvest_page(
        _es(handler),
        datestamp_field="modified",
        from_inclusive=None,
        until_exclusive="2030-01-01T00:00:00Z",
        search_after=None,
        size=5,
        scope=open_scope(),
    )
    assert isinstance(page, HarvestPage) and page.total == 1
    (item,) = page.items
    assert (item.document["id"], item.datestamp, item.checkpoint) == (
        "a",
        1700000000000,
        (1700000000000, "a"),
    )


def test_a_harvest_hit_without_sort_values_is_invalid_data() -> None:
    def handler(_r: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"hits": {"hits": [{"_source": {"id": "a"}}]}})

    with pytest.raises(ConnectorError) as excinfo:
        harvest_page(
            _es(handler),
            datestamp_field="modified",
            from_inclusive=None,
            until_exclusive="2030-01-01T00:00:00Z",
            search_after=None,
            size=5,
            scope=open_scope(),
        )
    assert excinfo.value.kind == "invalid_data"


def test_capabilities_measure_the_smallest_result_window() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(
            200,
            json={
                "idx-1": {"settings": {"index": {"max_result_window": "500"}}},
                "idx-2": {"defaults": {"index": {"max_result_window": "10000"}}},
            },
        )

    caps = _es(handler).capabilities()
    assert isinstance(caps, Capabilities)
    assert caps.max_depth == 500
    assert caps.visibility == "predicate"
    assert caps.exact_totals and caps.enumeration and not caps.deletions
    assert "include_defaults=true" in seen[0]


def test_a_malformed_result_window_is_invalid_data() -> None:
    adapter = _es(
        lambda _r: httpx.Response(
            200, json={"idx": {"settings": {"index": {"max_result_window": "lots"}}}}
        )
    )
    with pytest.raises(ConnectorError) as excinfo:
        adapter.capabilities()
    assert excinfo.value.kind == "invalid_data"


@pytest.mark.parametrize(
    "adapter",
    [
        ElasticsearchAdapter("http://es:9200", "idx"),
        SolrAdapter("http://solr:8983", "idx"),
        FakeAdapter(),
    ],
    ids=["elasticsearch", "solr", "fake"],
)
def test_adapters_satisfy_the_read_and_harvest_protocols(adapter: Any) -> None:
    assert isinstance(adapter, ReadAdapter)
    assert isinstance(adapter, HarvestAdapter)


# ---------------------------------------------------------------------------
# No engine wire format outside the adapters
# ---------------------------------------------------------------------------

_WIRE_KEYS = {
    # Elasticsearch / OpenSearch
    "hits",
    "_source",
    "aggregations",
    "buckets",
    "doc_count",
    "search_after",
    # Solr result shapes (lot L2-S-a). The product signatures the
    # registry detection reads (``responseHeader``, ``solr-spec-version``)
    # are not result shapes.
    "numFound",
    "numFoundExact",
    "nextCursorMark",
    "cursorMark",
    "partialResults",
    "json.facet",
}


def _wire_reads(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and node.value in _WIRE_KEYS:
            found.append(f"{path.relative_to(APP.parent)}:{node.lineno} {node.value!r}")
    return found


def test_no_module_outside_the_adapters_reads_an_engine_wire_format() -> None:
    offenders = [
        hit
        for path in sorted(APP.rglob("*.py"))
        if "adapters" not in path.relative_to(APP).parts
        for hit in _wire_reads(path)
    ]
    assert offenders == []
