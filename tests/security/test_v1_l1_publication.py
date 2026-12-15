"""Lot L1 — the publication policy (spec V1 §8, plan-v1 L1).

One boundary, applied before the backend, on every public surface:

- a fresh install publishes nothing and never calls the backend (INS-05);
- the status and the caller's key decide who may use what (§1.3, §8.2);
- the scope is compiled into every backend request (SEC-03, SEC-04, D-4);
- a field is used only for what it is approved for (SEC-02, TST-21);
- the revision moves with the policy: ETags and OAI tokens follow (TST-08);
- the emergency suspension cuts every surface at once (SEC-05);
- one apply path for the admin API, the UI and the wizard (§12.1).

The same guarantees against real Elasticsearch and OpenSearch are in
``tests/real_backend/test_publication_canary.py``.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.adapters.elasticsearch.adapter import ElasticsearchAdapter
from app.config.models import AppConfig, FieldMapping
from app.dependencies import container
from app.errors import AppError
from app.publication.policy import PublicationPolicy
from app.publication.scope import (
    _ISSUER,
    AuthorizedQuery,
    PublicationScope,
    UnauthorizedScopeError,
)
from app.schemas.query import NormalizedQuery
from tests._fakes import FakeAdapter, PermissiveCapsAdapter, harvest_page
from tests._publication import approve, authorized, published

VISIBILITY = {"strategy": "field_predicate", "field": "visibility", "values": ["public"]}
SCOPE_CLAUSE = {"terms": {"visibility": ["public"]}}

PUBLIC_ROUTES = (
    "/v1/search?q=x",
    "/v1/records/r1",
    "/v1/facets?q=x&facet=type",
    "/v1/suggest?q=ab",
    "/v1/collections",
    "/v1/schema",
    "/v1/manifest/r1",
)


class _CountingAdapter(PermissiveCapsAdapter):
    """Counts every call that could reach the backend."""

    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    def search(self, authorized: Any) -> dict[str, Any]:
        self.calls += 1
        return super().search(authorized)

    def get_record(self, record_id: str, scope: Any) -> dict[str, Any] | None:
        self.calls += 1
        return super().get_record(record_id, scope)

    def get_facets(self, authorized: Any) -> dict[str, dict[str, int]]:
        self.calls += 1
        return super().get_facets(authorized)

    def suggest(self, suggestion: Any) -> list[dict[str, Any]]:
        self.calls += 1
        return super().suggest(suggestion)


@pytest.fixture(autouse=True)
def _keep_adapter(monkeypatch: pytest.MonkeyPatch) -> None:
    """A reload keeps the test's adapter instead of reaching a real backend."""
    import app.dependencies as dependencies

    monkeypatch.setattr(dependencies, "build_adapter", lambda _cfg: container.adapter)


def _use(config: AppConfig) -> None:
    """Make ``config`` the live configuration (no backend check)."""
    container.reload(config)


def _key(capabilities: tuple[str, ...] = ("search",), quota: int | None = None) -> str:
    return container.api_keys.create(
        f"k{len(container.api_keys.list_keys())}", capabilities=capabilities, quota=quota
    ).key


# ---------------------------------------------------------------------------
# INS-05 — a fresh install publishes nothing, without asking the backend
# ---------------------------------------------------------------------------


def test_ins05_default_config_is_unpublished() -> None:
    cfg = AppConfig()
    assert cfg.publication.status == "unpublished"
    assert cfg.publication.scope.visibility.strategy == "undeclared"


@pytest.mark.parametrize("path", PUBLIC_ROUTES)
def test_ins05_fresh_install_answers_unpublished_without_backend_call(
    client: TestClient, path: str
) -> None:
    counting = _CountingAdapter()
    container.adapter = counting
    _use(AppConfig())
    response = client.get(path)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "unpublished"
    assert counting.calls == 0


def test_ins05_oai_is_unpublished_too(client: TestClient) -> None:
    cfg = AppConfig.model_validate(
        {
            "oai": {
                "enabled": True,
                "datestamp_field": "modified",
                "repository_identifier": "repo.example.org",
                "admin_email": "oai@example.org",
                "direct_completeness_acknowledged": True,
            },
            "publication": {"anonymous_capabilities": ["search", "oai"]},
        }
    )
    _use(cfg)
    counting = _CountingAdapter()
    container.adapter = counting
    response = client.get("/v1/oai?verb=Identify")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "unpublished"
    assert counting.calls == 0 and counting.scopes == []


def test_sec01_serving_status_needs_a_declared_visibility() -> None:
    with pytest.raises(ValueError, match="declared visibility"):
        AppConfig.model_validate({"publication": {"status": "public"}})
    with pytest.raises(ValueError, match="evidence"):
        AppConfig.model_validate(
            {
                "publication": {
                    "status": "public",
                    "scope": {"visibility": {"strategy": "verified_public_surface"}},
                }
            }
        )
    with pytest.raises(ValueError, match="backend field"):
        AppConfig.model_validate(
            {
                "publication": {
                    "status": "public",
                    "scope": {"visibility": {"strategy": "field_predicate", "field": "v"}},
                }
            }
        )


# ---------------------------------------------------------------------------
# Status and capabilities (spec V1 §1.3, §8.2)
# ---------------------------------------------------------------------------


def test_private_publication_needs_a_preview_key(client: TestClient) -> None:
    _use(published(status="private"))
    assert client.get("/v1/search?q=x").status_code == 401
    search_only = {"x-api-key": _key()}
    assert client.get("/v1/search?q=x", headers=search_only).status_code == 403
    preview = {"x-api-key": _key(("search", "preview"))}
    response = client.get("/v1/search?q=x", headers=preview)
    assert response.status_code == 200
    # Never in a shared cache: the answer depends on the key.
    assert response.headers["Cache-Control"].startswith("private")


def test_partners_publication_needs_a_key(client: TestClient) -> None:
    _use(published(status="partners"))
    assert client.get("/v1/search?q=x").status_code == 401
    response = client.get("/v1/search?q=x", headers={"x-api-key": _key()})
    assert response.status_code == 200
    assert response.headers["Cache-Control"].startswith("private")


def test_public_publication_is_open_and_cacheable(client: TestClient) -> None:
    response = client.get("/v1/search?q=x")
    assert response.status_code == 200
    assert response.headers["Cache-Control"].startswith("public")


def test_invalid_key_is_refused_even_on_a_public_publication(client: TestClient) -> None:
    response = client.get("/v1/search?q=x", headers={"x-api-key": "nope"})
    assert response.status_code == 401


def test_csv_is_a_capability(client: TestClient) -> None:
    assert client.get("/v1/search?q=x&format=csv").status_code == 403
    no_csv = {"x-api-key": _key()}
    assert client.get("/v1/search?q=x&format=csv", headers=no_csv).status_code == 403
    exporter = {"x-api-key": _key(("search", "csv"))}
    assert client.get("/v1/search?q=x&format=csv", headers=exporter).status_code == 200


def test_oai_is_a_capability(client: TestClient) -> None:
    cfg = published(
        {
            "oai": {
                "enabled": True,
                "datestamp_field": "modified",
                "repository_identifier": "repo.example.org",
                "admin_email": "oai@example.org",
                "direct_completeness_acknowledged": True,
            }
        }
    )
    _use(cfg)
    assert client.get("/v1/oai?verb=Identify").status_code == 403
    harvester = {"x-api-key": _key(("oai",))}
    assert client.get("/v1/oai?verb=Identify", headers=harvester).status_code == 200


def test_per_key_quota_overrides_the_default(client: TestClient) -> None:
    small = {"x-api-key": _key(quota=2)}
    statuses = [client.get("/v1/search?q=x", headers=small).status_code for _ in range(3)]
    assert statuses == [200, 200, 429]
    # Another key keeps the default allowance.
    other = {"x-api-key": _key()}
    assert client.get("/v1/search?q=x", headers=other).status_code == 200


def test_key_access_is_managed_through_the_admin_api(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    created = client.post(
        "/admin/v1/keys",
        json={"key_id": "aggregator", "capabilities": ["search", "oai"], "quota": 500},
        headers=admin_headers,
    )
    assert created.status_code == 201, created.text
    assert created.json()["capabilities"] == ["oai", "search"]
    assert created.json()["quota"] == 500
    changed = client.put(
        "/admin/v1/keys/aggregator/access",
        json={"capabilities": ["search", "csv"], "quota": None},
        headers=admin_headers,
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["capabilities"] == ["csv", "search"]
    assert changed.json()["quota"] is None
    bad = client.post(
        "/admin/v1/keys",
        json={"key_id": "bad", "capabilities": ["delete_everything"]},
        headers=admin_headers,
    )
    assert bad.status_code in {400, 422}


# ---------------------------------------------------------------------------
# Strong types: only the policy issues an authorized query (spec V1 §3.3)
# ---------------------------------------------------------------------------


def test_scope_types_cannot_be_forged() -> None:
    with pytest.raises(UnauthorizedScopeError):
        PublicationScope(revision=1, required=(), any_of=(), collections=(), _token=object())
    scope = PublicationPolicy(published()).scope()
    with pytest.raises(UnauthorizedScopeError):
        AuthorizedQuery(query=NormalizedQuery(q="x"), scope=scope, _token=None)
    assert isinstance(
        AuthorizedQuery(query=NormalizedQuery(q="x"), scope=scope, _token=_ISSUER),
        AuthorizedQuery,
    )


# ---------------------------------------------------------------------------
# D-4 — the scope is compiled into every backend request
# ---------------------------------------------------------------------------


def _recording_es(bodies: list[dict[str, Any]]) -> ElasticsearchAdapter:
    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content) if request.content else {})
        return httpx.Response(
            200,
            json={"hits": {"total": {"value": 0}, "hits": []}, "aggregations": {}},
        )

    return ElasticsearchAdapter(
        "http://es:9200",
        "records",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        max_retries=0,
    )


def _filters(body: dict[str, Any]) -> list[Any]:
    return list(body.get("query", {}).get("bool", {}).get("filter", []))


def test_d4_every_backend_request_carries_the_visibility_predicate() -> None:
    cfg = published({"publication": {"scope": {"visibility": VISIBILITY}}})
    policy = PublicationPolicy(cfg)
    bodies: list[dict[str, Any]] = []
    adapter = _recording_es(bodies)
    adapter.search(policy.authorize(NormalizedQuery(q="x")))
    adapter.get_facets(policy.authorize(NormalizedQuery(q="x", facets=["type"])))
    adapter.suggest(policy.authorize_suggestion("ab", 5))
    adapter.get_record("r1", policy.scope())
    harvest_page(
        adapter,
        datestamp_field="modified",
        from_inclusive=None,
        until_exclusive="2030-01-01T00:00:00Z",
        search_after=None,
        size=5,
        scope=policy.scope(),
    )
    adapter.datestamp_stats("modified", policy.scope())
    assert len(bodies) >= 6
    for body in bodies:
        assert SCOPE_CLAUSE in _filters(body), body


def test_d4_collection_filter_narrows_the_scope_instead_of_reaching_the_backend() -> None:
    cfg = published(
        {
            "publication": {
                "scope": {
                    "visibility": VISIBILITY,
                    "collections": [
                        {
                            "id": "maps",
                            "label": "Maps",
                            "predicate": {"field": "fonds", "values": ["M"]},
                        },
                        {
                            "id": "prints",
                            "label": "Prints",
                            "predicate": {"field": "fonds", "values": ["P"]},
                        },
                    ],
                }
            }
        }
    )
    bound = authorized(NormalizedQuery(q="x", filters={"collection": ["maps"]}), cfg)
    assert "collection" not in bound.query.filters
    bodies: list[dict[str, Any]] = []
    _recording_es(bodies).search(bound)
    filters = _filters(bodies[0])
    assert SCOPE_CLAUSE in filters
    narrowed = [f for f in filters if "bool" in f]
    assert narrowed == [
        {
            "bool": {
                "should": [{"bool": {"filter": [{"terms": {"fonds": ["M"]}}]}}],
                "minimum_should_match": 1,
            }
        }
    ]
    with pytest.raises(AppError) as excinfo:
        authorized(NormalizedQuery(q="x", filters={"collection": ["nope"]}), cfg)
    assert excinfo.value.status_code == 400


def test_d4_unknown_collection_is_refused_by_the_public_api(client: TestClient) -> None:
    response = client.get("/v1/search?q=x&collection=nope")
    assert response.status_code == 400


def test_d4_admin_translation_shows_the_scope(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    _use(published({"publication": {"scope": {"visibility": VISIBILITY}}}))
    body = client.get("/admin/v1/debug/translate?q=x", headers=admin_headers).json()
    assert SCOPE_CLAUSE in body["translated"]["scope"]


def test_sec03_out_of_scope_record_is_indistinguishable_from_a_missing_one(
    client: TestClient,
) -> None:
    """The index holds ``private-1``: only the scope keeps it out."""
    _use(published({"publication": {"scope": {"visibility": VISIBILITY}}}))
    stored = {"private-1": {"id": "private-1", "type": "object", "visibility": "internal"}}

    def engine(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        wanted = json.dumps(body)
        hits = [
            {"_id": rid, "_source": doc}
            for rid, doc in stored.items()
            # Like the engine: the scope filter drops non-public documents.
            if rid in wanted
            and (SCOPE_CLAUSE not in _filters(body) or doc["visibility"] == "public")
        ]
        return httpx.Response(200, json={"hits": {"total": {"value": len(hits)}, "hits": hits}})

    container.adapter = ElasticsearchAdapter(
        "http://es:9200",
        "records",
        client=httpx.Client(transport=httpx.MockTransport(engine)),
        max_retries=0,
    )
    # Without the scope the lookup would find it: the mock is not inert.
    from app.publication.scope import _ISSUER as issuer, PublicationScope as Scope

    unscoped = Scope(revision=1, required=(), any_of=(), collections=(), _token=issuer)
    assert container.adapter.get_record("private-1", unscoped) is not None
    hidden = client.get("/v1/records/private-1")
    missing = client.get("/v1/records/never-existed")
    assert hidden.status_code == missing.status_code == 404

    def strip(body: dict[str, Any]) -> dict[str, Any]:
        body["error"].pop("request_id", None)
        return body

    assert strip(hidden.json()) == strip(missing.json())


# ---------------------------------------------------------------------------
# SEC-02 / TST-21 — a field is used only for what it is approved for
# ---------------------------------------------------------------------------


def _with_secret_field() -> AppConfig:
    cfg = published()
    cfg.mapping["description"] = FieldMapping(source="internal_note", mode="direct")
    del cfg.publication.fields["description"]
    return AppConfig.model_validate(cfg.model_dump(mode="python"))


class _SecretAdapter(FakeAdapter):
    def search(self, authorized: Any) -> Any:
        page = super().search(authorized)
        page.documents[0]["internal_note"] = "CANARY-SECRET"
        return page

    def get_record(self, record_id: str, scope: Any) -> dict[str, Any] | None:
        return {"id": record_id, "type": "object", "internal_note": "CANARY-SECRET"}


@pytest.mark.parametrize(
    ("path", "headers"),
    [
        ("/v1/search?q=x", {}),
        ("/v1/search?q=x", {"accept": "application/ld+json"}),
        ("/v1/records/r1", {}),
        ("/v1/records/r1", {"accept": "application/ld+json"}),
        ("/v1/schema", {}),
    ],
)
def test_tst21_unapproved_field_never_leaves(
    client: TestClient, path: str, headers: dict[str, str]
) -> None:
    _use(_with_secret_field())
    container.adapter = _SecretAdapter()
    response = client.get(path, headers=headers)
    assert response.status_code == 200, response.text
    assert "CANARY-SECRET" not in response.text
    assert "internal_note" not in response.text
    body = response.json()
    if path == "/v1/schema":
        assert "description" not in {f["name"] for f in body["fields"]}
    else:
        # The record shape is the contract: the key stays, always empty.
        records = body.get("results") or body.get("itemListElement") or [body]
        assert all(r.get("description") is None for r in records)


def test_tst21_unapproved_field_is_absent_from_csv(client: TestClient) -> None:
    cfg = _with_secret_field()
    cfg.publication.anonymous_capabilities = ["search", "csv"]
    _use(cfg)
    container.adapter = _SecretAdapter()
    response = client.get("/v1/search?q=x&format=csv")
    assert response.status_code == 200
    assert "CANARY-SECRET" not in response.text


def test_tst21_unapproved_field_does_not_influence_search() -> None:
    cfg = _with_secret_field()
    assert "internal_note" not in cfg.effective_search_fields()
    bodies: list[dict[str, Any]] = []
    _recording_es(bodies).search(authorized(NormalizedQuery(q="x"), cfg))
    assert "internal_note" not in json.dumps(bodies[0])


def test_tst21_a_new_source_field_starts_with_no_use() -> None:
    from app.admin_ui.setup_service import default_field_matrix

    matrix = default_field_matrix(["id", "type", "title", "inventory_location"])
    assert not any(matrix["inventory_location"].values())


@pytest.mark.parametrize(
    "query",
    [
        "q=x&facet=subject",
        "q=x&sort=date_desc",
        "q=x&language=fr",
        "q=x&date_from=1900",
        "q=x&has_iiif=true",
        "q=x&include_fields=description",
    ],
)
def test_sec02_unapproved_uses_are_refused(client: TestClient, query: str) -> None:
    cfg = published()
    del cfg.publication.fields["description"]
    _use(AppConfig.model_validate(cfg.model_dump(mode="python")))
    response = client.get(f"/v1/search?{query}")
    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "forbidden"


def test_sec02_approved_filter_reaches_the_backend_through_query_fields() -> None:
    defaults = AppConfig().model_dump(mode="python")
    cfg = published(
        {
            "mapping": {**defaults["mapping"], "languages": {"source": "lang_code"}},
            "query_fields": {"fields": {"language": "lang_code"}},
        },
        fields={
            **defaults["publication"]["fields"],
            "languages": {"display": True, "filter": True},
        },
    )
    bodies: list[dict[str, Any]] = []
    adapter = _recording_es(bodies)
    adapter.query_fields = cfg.query_fields
    adapter.search(authorized(NormalizedQuery(q="x", filters={"language": ["fr"]}), cfg))
    assert {"terms": {"lang_code": ["fr"]}} in _filters(bodies[0])


def test_sec02_wizard_drops_translations_of_unapproved_params() -> None:
    from app.admin_ui.setup_service import SetupDraft, draft_to_config

    defaults = AppConfig().model_dump(mode="python")
    live = published(
        {
            "mapping": {**defaults["mapping"], "subjects": {"source": "subject_terms"}},
            "query_fields": {"fields": {"subject": "subject_terms"}},
        },
        fields={**defaults["publication"]["fields"], "subjects": {"display": True, "filter": True}},
    )
    draft = SetupDraft(
        backend={"type": "elasticsearch", "url": "http://x", "auth": {"mode": "none"}},
        source={"index": "records"},
        mapping={
            "id": {"source": "id", "mode": "direct", "criticality": "required"},
            "type": {"source": "type", "mode": "direct", "criticality": "required"},
            "title": {"source": "title", "mode": "direct"},
            "subjects": {"source": "subject_terms", "mode": "direct"},
        },
        visibility=VISIBILITY,
        field_matrix={"title": {"display": True}, "subjects": {"display": True}},
    )
    assert "subject" not in draft_to_config(draft, preserve=live).query_fields.fields
    draft.field_matrix["subjects"]["filter"] = True
    assert draft_to_config(draft, preserve=live).query_fields.fields == {"subject": "subject_terms"}


def test_suggest_reads_values_through_the_mapper(client: TestClient) -> None:
    response = client.get("/v1/suggest?q=ab")
    assert response.status_code == 200
    assert response.json()["suggestions"] == ["ab result 0", "ab result 1", "ab result 2"]


def test_suggest_without_an_approved_field_is_404(client: TestClient) -> None:
    cfg = published()
    cfg.publication.fields["title"].suggest = False
    _use(AppConfig.model_validate(cfg.model_dump(mode="python")))
    assert client.get("/v1/suggest?q=ab").status_code == 404


def test_suggest_requires_display() -> None:
    fields = AppConfig().publication.model_dump(mode="python")["fields"]
    fields["title"]["display"] = False
    with pytest.raises(ValueError, match="not for display"):
        AppConfig.model_validate({"publication": {"fields": fields}})


def test_one_suggest_field_only() -> None:
    fields = AppConfig().publication.model_dump(mode="python")["fields"]
    fields["description"]["suggest"] = True
    with pytest.raises(ValueError, match="only one field"):
        AppConfig.model_validate({"publication": {"fields": fields}})


def test_schema_lists_only_published_fields_and_their_uses(client: TestClient) -> None:
    body = client.get("/v1/schema").json()
    names = {f["name"] for f in body["fields"]}
    assert names <= set(container.config_manager.config.publication.uses("display")) | {
        "id",
        "type",
    }


# ---------------------------------------------------------------------------
# TST-08 — the revision moves with the policy; ETags and tokens follow
# ---------------------------------------------------------------------------


def test_tst08_revision_is_server_managed(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    container.adapter = PermissiveCapsAdapter()
    before = container.config_manager.config.publication.revision
    payload = container.config_manager.config.model_dump(mode="json")
    payload["publication"]["revision"] = 999
    assert client.put("/admin/v1/config", json=payload, headers=admin_headers).status_code == 200
    assert container.config_manager.config.publication.revision == before
    payload["publication"]["fields"]["description"]["display"] = False
    payload["publication"]["fields"]["description"]["search"] = False
    assert client.put("/admin/v1/config", json=payload, headers=admin_headers).status_code == 200
    assert container.config_manager.config.publication.revision == before + 1


def test_tst08_etag_changes_with_the_revision(client: TestClient) -> None:
    first = client.get("/v1/records/r1")
    etag = first.headers["ETag"]
    cfg = container.config_manager.config.model_copy(deep=True)
    cfg.publication.scope.collections[0].label = "Renamed"
    container.reload(cfg)
    again = client.get("/v1/records/r1", headers={"If-None-Match": etag})
    # Same body, new policy: the cached copy is not reused.
    assert again.status_code == 200
    assert again.headers["ETag"] != etag


def test_tst08_oai_tokens_die_with_the_revision(client: TestClient) -> None:
    cfg = published(
        {
            "oai": {
                "enabled": True,
                "datestamp_field": "modified",
                "repository_identifier": "repo.example.org",
                "admin_email": "oai@example.org",
                "direct_completeness_acknowledged": True,
            }
        },
        anonymous_capabilities=["search", "oai"],
    )
    _use(cfg)
    container.policy.profile.page_size_max = 1
    container.adapter.oai_docs = [  # type: ignore[attr-defined]
        {"id": str(i), "type": "object", "modified": f"2024-01-0{i}T00:00:00Z"} for i in range(1, 4)
    ]
    first = client.get("/v1/oai?verb=ListIdentifiers&metadataPrefix=oai_dc")
    token = first.text.split("<resumptionToken")[1].split(">")[1].split("<")[0]
    assert token
    changed = container.config_manager.config.model_copy(deep=True)
    changed.publication.scope.collections[0].label = "Renamed"
    container.reload(changed)
    container.policy.profile.page_size_max = 1
    resumed = client.get(f"/v1/oai?verb=ListIdentifiers&resumptionToken={token}")
    assert "badResumptionToken" in resumed.text


# ---------------------------------------------------------------------------
# SEC-05 — emergency suspension
# ---------------------------------------------------------------------------


def test_sec05_suspend_cuts_every_surface_and_resume_restores(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    counting = _CountingAdapter()
    container.adapter = counting
    revision = container.config_manager.config.publication.revision
    suspended = client.post("/admin/v1/publication/suspend", headers=admin_headers)
    assert suspended.status_code == 200
    assert suspended.json() == {
        "status": "suspended",
        "revision": revision + 1,
        "resume_status": "public",
    }
    for path in PUBLIC_ROUTES:
        response = client.get(path)
        assert response.status_code == 503, path
        assert response.json()["error"]["code"] == "publication_suspended"
    assert counting.calls == 0
    # Idempotent.
    assert client.post("/admin/v1/publication/suspend", headers=admin_headers).status_code == 200
    resumed = client.post("/admin/v1/publication/resume", headers=admin_headers)
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["status"] == "public"
    assert client.get("/v1/search?q=x").status_code == 200
    again = client.post("/admin/v1/publication/resume", headers=admin_headers)
    assert again.status_code == 409


def test_sec05_suspend_button_in_the_admin_ui(client: TestClient, admin_ui_session: str) -> None:
    page = client.get("/admin/ui")
    assert "Suspend publication" in page.text
    response = client.post(
        "/admin/ui/publication/suspend",
        data={"csrf_token": admin_ui_session},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert container.config_manager.config.publication.status == "suspended"
    assert container.config_manager.config.publication.resume_status == "public"


def test_sec05_dashboard_offers_resume_when_suspended(
    client: TestClient, admin_ui_session: str
) -> None:
    cfg = container.config_manager.config.model_copy(deep=True)
    cfg.publication.status = "suspended"
    cfg.publication.resume_status = "partners"
    container.config = cfg
    page = client.get("/admin/ui").text
    assert "Resume publication" in page
    assert "Suspend publication" not in page


def test_sec05_suspend_button_needs_csrf(client: TestClient, admin_ui_session: str) -> None:
    response = client.post("/admin/ui/publication/suspend", data={}, follow_redirects=False)
    assert response.status_code in {400, 403}
    assert container.config_manager.config.publication.status == "public"


# ---------------------------------------------------------------------------
# §12.1 — one apply path: the admin API checks the index like the wizard
# ---------------------------------------------------------------------------


def test_put_config_is_refused_when_the_index_cannot_serve_it(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    before = container.config_manager.config
    container.adapter.mapped_fields = {"id": "keyword", "type": "keyword", "title": "text"}  # type: ignore[attr-defined]
    payload = before.model_dump(mode="json")
    # ``title`` is text without a keyword sub-field: it cannot be sorted.
    payload["publication"]["fields"]["description"]["search"] = False
    response = client.put("/admin/v1/config", json=payload, headers=admin_headers)
    assert response.status_code == 400, response.text
    error = response.json()["error"]
    assert error["code"] == "capability_check_failed"
    assert any("title" in issue for issue in error["details"]["issues"])
    assert container.config_manager.config is before


def test_unpublished_config_is_applied_without_asking_the_index(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    class Down(FakeAdapter):
        def field_caps(self, fields: list[str]) -> dict[str, dict[str, Any]]:
            raise AppError("backend_unavailable", "down", status_code=503)

    container.adapter = Down()
    payload = AppConfig().model_dump(mode="json")
    payload["auth"]["admin_cookie_secure"] = False
    payload["auth"]["admin_cookie_samesite"] = "lax"
    response = client.put("/admin/v1/config", json=payload, headers=admin_headers)
    assert response.status_code == 200, response.text
    assert container.config_manager.config.publication.status == "unpublished"


def test_wizard_live_test_runs_the_candidate_scope(
    client: TestClient, admin_ui_session: str
) -> None:
    import app.admin_ui.routes as routes_mod

    container.store.save_setup_draft(
        "admin",
        {
            "backend": {"type": "elasticsearch", "url": "http://x", "auth": {"mode": "none"}},
            "source": {"index": "records"},
            "mapping": {
                "id": {"source": "id", "mode": "direct", "criticality": "required"},
                "type": {"source": "type", "mode": "direct", "criticality": "required"},
                "title": {"source": "title", "mode": "direct"},
            },
            "publication_status": "private",
            "visibility": VISIBILITY,
        },
        "test",
    )
    probe = FakeAdapter()
    original = routes_mod.build_candidate_adapter
    routes_mod.build_candidate_adapter = lambda _c, _live: probe  # type: ignore[assignment]
    try:
        response = client.post(
            "/admin/ui/setup/test",
            data={"csrf_token": admin_ui_session, "q": "x", "action": "run"},
        )
    finally:
        routes_mod.build_candidate_adapter = original
    assert response.status_code == 200, response.text
    scope = probe.scopes[-1]
    assert [(c.field, c.values) for c in scope.required] == [("visibility", ("public",))]


def test_approve_helper_is_consistent_with_validation() -> None:
    cfg = approve(published(), "title", sort=True)
    assert AppConfig.model_validate(cfg.model_dump(mode="python")).allowed_sorts == [
        "relevance",
        "title_asc",
        "title_desc",
    ]


# ---------------------------------------------------------------------------
# Independent review of lot L1
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("use", ["search", "filter", "facet", "sort", "suggest"])
def test_review_every_use_needs_display(use: str) -> None:
    """A field that is not published serves no other use (plan V1, L1)."""
    defaults = AppConfig().model_dump(mode="python")
    fields = {**defaults["publication"]["fields"], "subjects": {"display": False, use: True}}
    if use == "suggest":
        fields["title"]["suggest"] = False
    with pytest.raises(ValueError, match="not for display"):
        published(
            {"mapping": {**defaults["mapping"], "subjects": {"source": "internal_note"}}},
            fields=fields,
        )


def test_review_wizard_refuses_a_hidden_facet() -> None:
    from app.admin_ui.setup_service import SetupDraft, draft_to_config

    draft = SetupDraft(
        backend={"type": "elasticsearch", "url": "http://x", "auth": {"mode": "none"}},
        source={"index": "records"},
        mapping={
            "id": {"source": "id", "mode": "direct", "criticality": "required"},
            "type": {"source": "type", "mode": "direct", "criticality": "required"},
            "subjects": {"source": "internal_note", "mode": "direct"},
        },
        visibility=VISIBILITY,
        field_matrix={"subjects": {"facet": True}},
    )
    with pytest.raises(ValueError, match="not for display"):
        draft_to_config(draft)


def test_review_suspension_wins_over_a_change_checked_meanwhile(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """A change checked against the index while a suspension lands is refused."""
    from app.publication import service

    candidate = container.config_manager.config.model_copy(deep=True)
    candidate.publication.scope.collections[0].label = "Renamed"

    def slow_check(_candidate: AppConfig, *, previous: AppConfig) -> list[Any]:
        # The operator hits Suspend while the index is being asked.
        assert (
            client.post("/admin/v1/publication/suspend", headers=admin_headers).status_code == 200
        )
        return []

    with pytest.raises(AppError) as excinfo:
        service.apply_config(candidate, verify=slow_check)
    assert excinfo.value.status_code == 409
    assert excinfo.value.code == "conflict"
    live = container.config_manager.config.publication
    assert (live.status, live.resume_status) == ("suspended", "public")


def test_review_keyed_answers_never_go_to_shared_caches(client: TestClient) -> None:
    anonymous = client.get("/v1/search?q=x")
    assert anonymous.headers["Cache-Control"].startswith("public")
    exporter = {"x-api-key": _key(("search", "csv"))}
    csv = client.get("/v1/search?q=x&format=csv", headers=exporter)
    assert csv.status_code == 200
    assert csv.headers["Cache-Control"].startswith("private")
    keyed = client.get("/v1/search?q=x", headers={"x-api-key": _key()})
    assert keyed.headers["Cache-Control"].startswith("private")


def test_review_wizard_first_key_can_preview_a_private_publication(
    client: TestClient, admin_ui_session: str
) -> None:
    container.store.save_setup_draft(
        "admin",
        {
            "backend": {"type": "elasticsearch", "url": "http://x", "auth": {"mode": "none"}},
            "source": {"index": "records"},
            "mapping": {
                "id": {"source": "id", "mode": "direct", "criticality": "required"},
                "type": {"source": "type", "mode": "direct", "criticality": "required"},
            },
            "publication_status": "private",
            "visibility": VISIBILITY,
        },
        "keys",
    )
    response = client.post(
        "/admin/ui/setup/keys",
        data={"csrf_token": admin_ui_session, "key_id": "first", "action": "create"},
    )
    assert response.status_code == 200, response.text
    record = next(k for k in container.api_keys.list_keys() if k.key_id == "first")
    assert set(record.capabilities) == {"search", "preview"}


def test_review_admin_ui_changes_a_key_access(client: TestClient, admin_ui_session: str) -> None:
    _key()
    key_id = container.api_keys.list_keys()[-1].key_id
    page = client.get("/admin/ui/keys")
    assert f"/admin/ui/keys/{key_id}/access" in page.text
    response = client.post(
        f"/admin/ui/keys/{key_id}/access",
        data={"csrf_token": admin_ui_session, "capability": ["search", "oai"], "quota": "7"},
    )
    assert response.status_code == 200, response.text
    record = next(k for k in container.api_keys.list_keys() if k.key_id == key_id)
    assert (set(record.capabilities), record.quota) == ({"search", "oai"}, 7)
    refused = client.post(
        f"/admin/ui/keys/{key_id}/access",
        data={"csrf_token": admin_ui_session, "capability": ["root"]},
    )
    assert refused.status_code == 400


def test_review_live_test_adapter_is_the_candidates() -> None:
    from app.admin_ui.setup_service import build_candidate_adapter

    defaults = AppConfig().model_dump(mode="python")
    candidate = published(
        {
            "mapping": {
                "id": {"source": "ref", "mode": "direct", "criticality": "required"},
                "type": {"source": "type", "mode": "direct", "criticality": "required"},
                "title": {"source": "dc_title", "mode": "direct"},
            },
        },
        fields={"id": {"display": True}, "title": {"display": True, "search": True}},
    )
    adapter = build_candidate_adapter(candidate, AppConfig.model_validate(defaults))
    assert adapter.search_fields == ["dc_title"]  # type: ignore[attr-defined]
    assert adapter.id_field == "ref"  # type: ignore[attr-defined]


def test_review_full_text_without_a_search_field_is_refused(client: TestClient) -> None:
    counting = _CountingAdapter()
    container.adapter = counting
    fields = {name: {"display": True} for name in ("id", "type", "title")}
    _use(published(fields=fields))
    response = client.get("/v1/search?q=x")
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "forbidden"
    assert counting.calls == 0


def test_review_whoami_and_disabled_oai_follow_the_gate(client: TestClient) -> None:
    _use(AppConfig())
    for path in ("/v1/auth/whoami", "/v1/oai?verb=Identify"):
        response = client.get(path)
        assert response.status_code == 503, path
        assert response.json()["error"]["code"] == "unpublished"


def test_review_suspended_needs_a_status_to_resume() -> None:
    with pytest.raises(ValueError, match="resume_status"):
        published(status="suspended")
    assert published(status="suspended", resume_status="partners").publication.status == "suspended"


def test_review_date_sort_may_name_its_field() -> None:
    defaults = AppConfig().model_dump(mode="python")
    cfg = published(
        {
            "mapping": {**defaults["mapping"], "date.sort": {"source": "year"}},
            "query_fields": {"fields": {"date": "year"}},
        },
        fields={**defaults["publication"]["fields"], "date": {"display": True, "sort": True}},
    )
    assert cfg.resolved_query_fields().sort_backend_field("date_desc") == ("year", "desc")
