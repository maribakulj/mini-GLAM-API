"""Lot L2-e: CON-06, a missing capability is refused, never answered empty.

* the parameter or surface disappears from ``/v1/schema`` and from the
  instance's OpenAPI;
* calling it anyway answers ``400 unsupported_operation`` naming the
  capability, never a ``200`` with nothing in it;
* the source is asked only once the caller is authorized and the request
  valid, once per adapter, and never while nothing is published (INS-05);
* unknown capabilities (the source cannot be asked) remove nothing.
"""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.connectors.contracts import Capabilities
from app.connectors.errors import ConnectorError
from app.dependencies import container
from tests._fakes import FULL_CAPABILITIES, FakeAdapter


class _Limited(FakeAdapter):
    """A source lacking some capabilities; counts the capability probes."""

    def __init__(self, **missing: Any) -> None:
        super().__init__()
        self.caps = dataclasses.replace(FULL_CAPABILITIES, **missing)
        self.probes = 0

    def capabilities(self) -> Capabilities:
        self.probes += 1
        return self.caps


def _use(adapter: FakeAdapter) -> FakeAdapter:
    container.adapter = adapter
    return adapter


def _refused(response: Any, capability: str) -> None:
    assert response.status_code == 400, response.text
    error = response.json()["error"]
    assert error["code"] == "unsupported_operation"
    assert error["details"]["capability"] == capability


def _query_names(spec: dict[str, Any], path: str) -> set[str]:
    operation = spec["paths"][path]["get"]
    return {p["name"] for p in operation.get("parameters", []) if p["in"] == "query"}


def test_full_source_documents_the_instance_parameters(client: TestClient) -> None:
    _use(_Limited())
    spec = client.get("/v1/openapi.json").json()
    names = _query_names(spec, "/v1/search")
    assert {"q", "page", "page_size", "sort", "facet", "type", "collection", "format"} <= names
    sort = next(p for p in spec["paths"]["/v1/search"]["get"]["parameters"] if p["name"] == "sort")
    assert sort["schema"]["enum"] == container.config_manager.config.allowed_sorts
    assert "format" not in _query_names(spec, "/v1/facets")
    assert _query_names(spec, "/v1/suggest") == {"q", "limit"}
    schema = client.get("/v1/schema").json()
    assert schema["unavailable"] == []
    assert "type" in schema["allowed_facets"]


def test_missing_facets_leave_the_contract_and_are_refused(client: TestClient) -> None:
    _use(_Limited(facets=False))
    _refused(client.get("/v1/facets?q=x&facet=type"), "facets")
    _refused(client.get("/v1/search?q=x&facet=type"), "facets")
    assert client.get("/v1/search?q=x").status_code == 200
    schema = client.get("/v1/schema").json()
    assert schema["allowed_facets"] == []
    assert schema["unavailable"] == ["facets"]
    assert all("facet" not in f["uses"] for f in schema["fields"])
    spec = client.get("/v1/openapi.json").json()
    assert "/v1/facets" not in spec["paths"]
    assert "facet" not in _query_names(spec, "/v1/search")


def test_missing_suggest_lookup_and_enumeration_remove_their_paths(client: TestClient) -> None:
    _use(_Limited(suggest=False, lookup=False, enumeration=False))
    _refused(client.get("/v1/suggest?q=ab"), "suggest")
    _refused(client.get("/v1/records/r1"), "lookup")
    _refused(client.get("/v1/manifest/r1"), "lookup")
    paths = client.get("/v1/openapi.json").json()["paths"]
    for path in ("/v1/suggest", "/v1/records/{record_id}", "/v1/manifest/{record_id}", "/v1/oai"):
        assert path not in paths
    assert "/v1/search" in paths


def test_missing_enumeration_refuses_the_harvest(client: TestClient) -> None:
    cfg = container.config_manager.config
    cfg.oai.enabled = True
    cfg.oai.datestamp_field = "modified"
    cfg.publication.anonymous_capabilities = ["search", "oai"]
    _use(_Limited(enumeration=False))
    _refused(client.get("/v1/oai?verb=Identify"), "enumeration")


def test_missing_sorts_filters_dates_and_text(client: TestClient) -> None:
    cfg = container.config_manager.config
    cfg.profiles[cfg.security_profile].allow_empty_query = True
    _use(_Limited(sorts=False, filters=False, date_range=False, text_search=False))
    _refused(client.get("/v1/search?sort=title_asc"), "sorts")
    _refused(client.get("/v1/search?type=map"), "filters")
    _refused(client.get("/v1/search?q=x"), "text_search")
    assert client.get("/v1/search?sort=relevance").status_code == 200
    names = _query_names(client.get("/v1/openapi.json").json(), "/v1/search")
    assert {"q", "sort", "type", "date_from"}.isdisjoint(names)
    assert "collection" in names
    schema = client.get("/v1/schema").json()
    assert schema["allowed_sorts"] == ["relevance"]
    assert schema["filters"] == ["collection"]


def test_missing_date_range_refuses_the_bounds(client: TestClient) -> None:
    from tests._publication import approve

    approve(container.config_manager.config, "date", filter=True)
    _use(_Limited(date_range=False))
    _refused(client.get("/v1/search?q=x&date_from=1900"), "date_range")
    assert "date_from" not in client.get("/v1/schema").json()["filters"]


def test_depth_beyond_the_source_window_is_refused(client: TestClient) -> None:
    _use(_Limited(max_depth=40))
    assert client.get("/v1/search?q=x&page=2&page_size=20").status_code == 200
    response = client.get("/v1/search?q=x&page=3&page_size=20")
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "unsupported_operation"
    assert response.json()["error"]["details"] == {"max_depth": 40, "requested": 60}


def test_unknown_capabilities_remove_nothing(client: TestClient) -> None:
    class Unreachable(FakeAdapter):
        def capabilities(self) -> Capabilities:
            raise ConnectorError("unavailable", "Backend settings are unavailable")

    _use(Unreachable())
    assert client.get("/v1/search?q=x&facet=type").status_code == 200
    assert client.get("/v1/schema").json()["unavailable"] == []
    assert "/v1/facets" in client.get("/v1/openapi.json").json()["paths"]


def test_probed_once_per_adapter_and_only_for_valid_authorized_requests(
    client: TestClient,
) -> None:
    adapter = _use(_Limited())
    assert client.get("/v1/search?q=x&page_size=100000").status_code == 400
    assert client.get("/v1/records/a%0Ab").status_code == 400
    assert adapter.probes == 0
    for _ in range(3):
        assert client.get("/v1/search?q=x").status_code == 200
    assert adapter.probes == 1
    # A new adapter (a reload) is measured afresh.
    other = _use(_Limited())
    client.get("/v1/search?q=x")
    assert other.probes == 1


def test_unauthorized_caller_never_triggers_the_probe(client: TestClient) -> None:
    container.config_manager.config.publication.status = "partners"
    adapter = _use(_Limited(facets=False))
    assert client.get("/v1/facets?q=x&facet=type").status_code == 401
    assert adapter.probes == 0


def test_unpublished_instance_never_asks_the_source(client: TestClient) -> None:
    container.config_manager.config.publication.status = "unpublished"
    adapter = _use(_Limited(facets=False))
    paths = client.get("/v1/openapi.json").json()["paths"]
    assert "/v1/facets" in paths
    assert adapter.probes == 0


def test_capability_check_is_pure() -> None:
    from app.query_policy.capabilities import check_query, unavailable
    from app.schemas.query import NormalizedQuery

    caps = dataclasses.replace(FULL_CAPABILITIES, facets=False, max_depth=None)
    assert unavailable(caps) == {"facets"}
    assert unavailable(None) == frozenset()
    check_query(NormalizedQuery(q="x", page=500, page_size=100), caps)  # no window known
    check_query(NormalizedQuery(q="x", facets=["type"]), None)  # unknown: nothing refused
    with pytest.raises(ConnectorError) as exc:
        check_query(NormalizedQuery(q="x", facets=["type"]), caps)
    assert exc.value.status_code == 400
    # ``collection`` narrows the scope; it is not a filter capability.
    no_filters = dataclasses.replace(FULL_CAPABILITIES, filters=False)
    check_query(NormalizedQuery(q="x", filters={"collection": ["main"]}), no_filters)
