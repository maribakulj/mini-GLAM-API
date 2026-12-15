"""Lot L2-f: decision DP-10, aliases over several indices.

The publication check (administration only, never a public request)
reads ``GET <index>/_alias`` and warns, without blocking, when the
configured name covers several indices: identifier uniqueness across them
cannot be verified, and an index without the identifier field is named.
A 403 on ``_alias`` is "not verified", not an error.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
from fastapi.testclient import TestClient

from app.adapters.base import AliasLayout
from app.adapters.elasticsearch.adapter import ElasticsearchAdapter
from app.admin_ui.capability_check import alias_issues, check_capabilities
from app.config.models import AppConfig
from app.dependencies import container
from tests._fakes import PermissiveCapsAdapter
from tests._publication import published


def _adapter(routes: dict[str, httpx.Response], seen: list[str]) -> ElasticsearchAdapter:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(
            request.url.path + ("?" + request.url.query.decode() if request.url.query else "")
        )
        for prefix, response in routes.items():
            if request.url.path.endswith(prefix):
                return response
        return httpx.Response(404, json={"error": "unexpected"})

    return ElasticsearchAdapter(
        "https://es.example:9200",
        "records",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        max_retries=0,
    )


def _two_indices() -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "records-2025": {"aliases": {"records": {}}},
            "records-2026": {"aliases": {"records": {}}},
        },
    )


def test_a_concrete_index_is_one_index_and_asks_nothing_more() -> None:
    seen: list[str] = []
    adapter = _adapter({"/_alias": httpx.Response(200, json={"records": {"aliases": {}}})}, seen)
    assert adapter.alias_layout("id") == AliasLayout(indices=("records",))
    assert seen == ["/records/_alias"]


def test_an_alias_names_the_indices_without_the_identifier() -> None:
    seen: list[str] = []
    caps = {
        "fields": {
            "id": {
                "keyword": {"type": "keyword", "searchable": True, "aggregatable": True},
                "unmapped": {"type": "unmapped", "indices": ["records-2025"]},
            }
        }
    }
    adapter = _adapter(
        {"/_alias": _two_indices(), "/_field_caps": httpx.Response(200, json=caps)}, seen
    )
    layout = adapter.alias_layout("id")
    assert layout.indices == ("records-2025", "records-2026")
    assert layout.missing_identifier == ("records-2025",)
    assert seen[1] == "/records/_field_caps?fields=id&include_unmapped=true"


def test_identifier_present_everywhere_or_nowhere() -> None:
    everywhere = {"fields": {"id": {"keyword": {"type": "keyword"}}}}
    adapter = _adapter(
        {"/_alias": _two_indices(), "/_field_caps": httpx.Response(200, json=everywhere)}, []
    )
    assert adapter.alias_layout("id").missing_identifier == ()
    nowhere: dict[str, Any] = {"fields": {}}
    adapter = _adapter(
        {"/_alias": _two_indices(), "/_field_caps": httpx.Response(200, json=nowhere)}, []
    )
    assert adapter.alias_layout("id").missing_identifier == ("records-2025", "records-2026")


def test_lookups_by_underscore_id_skip_the_field_check() -> None:
    seen: list[str] = []
    adapter = _adapter({"/_alias": _two_indices()}, seen)
    assert adapter.alias_layout(None) == AliasLayout(indices=("records-2025", "records-2026"))
    assert seen == ["/records/_alias"]


def test_forbidden_alias_metadata_is_not_verified_not_an_error() -> None:
    for status in (401, 403):
        adapter = _adapter({"/_alias": httpx.Response(status, json={"error": "no"})}, [])
        assert adapter.alias_layout("id") == AliasLayout(indices=None)


def _config() -> AppConfig:
    return published()


def test_issues_are_warnings_never_blocking() -> None:
    fake = PermissiveCapsAdapter()
    cfg = _config()
    assert alias_issues(cfg, fake) == []
    fake.layout = AliasLayout(indices=("a", "b", "c"), missing_identifier=("c",))
    issues = alias_issues(cfg, fake)
    assert [i.problem for i in issues] == ["alias_spans", "alias_identifier_absent"]
    assert not any(i.blocking for i in issues)
    assert "3 indices: a, b, c" in issues[0].message
    assert "cannot verify" in issues[0].message
    assert "missing in c" in issues[1].message
    fake.layout = AliasLayout(indices=None)
    (unverified,) = alias_issues(cfg, fake)
    assert unverified.problem == "alias_unverified"
    assert "view_index_metadata" in unverified.message
    # Part of the capability check, after the field issues.
    assert check_capabilities(cfg, fake)[-1].problem == "alias_unverified"


def test_publishing_over_an_alias_returns_the_warnings(
    client: TestClient, admin_headers: dict[str, str], monkeypatch: Any
) -> None:
    import app.dependencies as dependencies

    fake = PermissiveCapsAdapter()
    fake.layout = AliasLayout(indices=("a", "b"))
    container.adapter = fake
    monkeypatch.setattr(dependencies, "build_adapter", lambda _cfg: container.adapter)
    payload = container.config_manager.config.model_dump(mode="json")
    payload["publication"]["status"] = "partners"
    response = client.put("/admin/v1/config", headers=admin_headers, json=payload)
    assert response.status_code == 200, response.text
    warnings = response.json()["warnings"]
    assert any("covers several indices" in w for w in warnings)


def test_public_requests_never_read_alias_metadata(client: TestClient) -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path.endswith("/_settings/index.max_result_window"):
            return httpx.Response(
                200, json={"records": {"defaults": {"index": {"max_result_window": "10000"}}}}
            )
        return httpx.Response(200, json={"hits": {"total": {"value": 0}, "hits": []}})

    container.adapter = ElasticsearchAdapter(
        "https://es.example:9200",
        "records",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        max_retries=0,
    )
    for path in ("/v1/search?q=x", "/v1/records/r1", "/v1/schema", "/v1/openapi.json"):
        client.get(path)
    assert seen and not any("_alias" in p for p in seen), json.dumps(seen)
