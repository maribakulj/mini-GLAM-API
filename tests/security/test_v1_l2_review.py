"""Lot L2: the independent review's findings, each pinned by a test.

* a least-privilege engine account (no ``monitor``: 403 on the root) is
  identified from its indices' ``index.version.created`` and is level B
  with its version unverified; a 401, or a refusal on the index, is D
  (decision I-2, finding 1);
* a state and its publication epoch are pinned together (finding 2);
* ``/v1/openapi.json`` gives this instance's contract only to a caller
  who passes the publication gate, and never calls the backend for
  anyone else (finding 3);
* the wizard never sends credentials in clear to a remote host, and its
  evidence comes from the registry's detectors (findings 4 and 10);
* a level C acknowledgement covers one source and its reasons (finding 5);
* an unqualified connector is C (finding 6);
* ``reassess`` suspends only the configuration it assessed (finding 7);
* a fractional discovery budget is refused (finding 9).
"""

from __future__ import annotations

import inspect
import json
from datetime import datetime, timezone
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.adapters.elasticsearch.adapter import ElasticsearchAdapter
from app.adapters.opensearch.adapter import OpenSearchAdapter
from app.config.models import AppConfig
from app.connectors.engine_version import decode_created, engine_evidence
from app.connectors.errors import ConnectorError
from app.connectors.levels import LiveChecks, SourceIdentity, support_level
from app.connectors.registry import RegistryEntry, load_registry
from app.dependencies import container
from app.errors import AppError
from app.publication import level_check, service
from tests._fakes import FULL_CAPABILITIES, PermissiveCapsAdapter

LIVE = LiveChecks(FULL_CAPABILITIES)


@pytest.fixture(autouse=True)
def _unpublished_start(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each test starts unpublished, with a reload keeping its adapter."""
    import app.dependencies as dependencies

    container.adapter = PermissiveCapsAdapter()
    monkeypatch.setattr(dependencies, "build_adapter", lambda _cfg: container.adapter)
    live = container.config_manager.config.model_copy(deep=True)
    live.publication.status = "unpublished"
    container.config = live


def _publish(**publication: Any) -> AppConfig:
    data = container.config_manager.config.model_dump(mode="python")
    data["publication"].update({"status": "public", **publication})
    return AppConfig.model_validate(data)


def _override() -> dict[str, Any]:
    return {
        "reason": "Elasticsearch 9 tested by hand on our staging index",
        "acknowledged_at": datetime(2026, 12, 14, tzinfo=timezone.utc),
    }


# ---------------------------------------------------------------------------
# Finding 1 — no ``monitor``: the indices prove the product (I-2)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "product", "floor", "exact"),
    [
        ("7172999", "elasticsearch", "7.17.29", True),
        ("8100499", "elasticsearch", "8.10.4", True),
        ("8512000", "elasticsearch", "8.0", False),
        ("9000000", "elasticsearch", "9.0", False),
        ("136408627", "opensearch", "2.19.8", True),
        ("135249827", "opensearch", "1.3.20", True),
    ],
)
def test_created_versions_decode(raw: str, product: str, floor: str, exact: bool) -> None:
    decoded = decode_created(raw)
    assert (decoded.product, decoded.floor, decoded.exact) == (product, floor, exact)


@pytest.mark.parametrize("raw", ["8.15.3", "", None, "-1"])
def test_a_malformed_created_version_is_an_explicit_error(raw: object) -> None:
    with pytest.raises(ConnectorError) as exc:
        decode_created(raw)
    assert exc.value.kind == "invalid_data"


def test_an_alias_floor_is_its_newest_index_and_old_indices_prove_nothing() -> None:
    both = engine_evidence(["7172999", "8512000"], elastic_header=False)
    assert (both.product, both.floor) == ("elasticsearch", "8.0")
    old = engine_evidence(["7172999"], elastic_header=False)
    assert old.product is None
    assert engine_evidence(["7172999"], elastic_header=True).product == "elasticsearch"
    with pytest.raises(ConnectorError):
        engine_evidence(["136408627", "8512000"], elastic_header=False)


def _restricted(product: str | None, floor: str | None) -> SourceIdentity:
    return SourceIdentity(product, "probable", None, restricted=True, version_floor=floor)


def test_a_restricted_engine_in_range_is_b_with_the_version_unverified() -> None:
    es = load_registry()["elasticsearch"]
    result = support_level(_restricted("elasticsearch", "8.0"), es, LIVE, "passed")
    assert result.level == "B"
    assert any("cluster version not verified" in r for r in result.reasons)
    assert any("8.0 or later" in r for r in result.reasons)
    assert any("cluster:monitor/main" in n for n in result.notes)
    assert result.version is None


def test_a_restricted_engine_past_every_range_is_c() -> None:
    es = load_registry()["elasticsearch"]
    result = support_level(_restricted("elasticsearch", "9.0"), es, LIVE, "passed")
    assert result.level == "C"
    assert any("outside every supported range" in r for r in result.reasons)


def test_a_restricted_engine_without_product_proof_is_c() -> None:
    es = load_registry()["elasticsearch"]
    result = support_level(_restricted(None, "7.17.29"), es, LIVE, "passed")
    assert result.level == "C"
    assert any("monitor privilege" in r for r in result.reasons)


def test_a_restricted_engine_of_another_product_is_d() -> None:
    es = load_registry()["elasticsearch"]
    result = support_level(_restricted("opensearch", "2.19.8"), es, LIVE, "passed")
    assert result.level == "D"


def _engine(
    cls: type[ElasticsearchAdapter], routes: dict[str, httpx.Response]
) -> ElasticsearchAdapter:
    def handler(request: httpx.Request) -> httpx.Response:
        return routes.get(request.url.path, httpx.Response(404, json={}))

    return cls(
        "https://es.example:9200",
        "records",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        max_retries=0,
    )


def _created(value: str, header: bool = True) -> httpx.Response:
    body = {"records-v1": {"settings": {"index": {"version": {"created": value}}}}}
    headers = {"X-Elastic-Product": "Elasticsearch"} if header else {}
    return httpx.Response(200, content=json.dumps(body).encode(), headers=headers)


def test_root_403_identifies_elasticsearch_from_its_indices() -> None:
    adapter = _engine(
        ElasticsearchAdapter,
        {
            "/": httpx.Response(403, json={"error": "monitor needed"}),
            "/records/_settings/index.version.created": _created("8512000"),
        },
    )
    identity = level_check.identify(adapter, "elasticsearch")
    assert identity == _restricted("elasticsearch", "8.0")


def test_root_403_identifies_opensearch_without_the_header() -> None:
    adapter = _engine(
        OpenSearchAdapter,
        {
            "/": httpx.Response(403, json={}),
            "/records/_settings/index.version.created": _created("136408627", header=False),
        },
    )
    assert level_check.identify(adapter, "opensearch") == _restricted("opensearch", "2.19.8")


def test_root_401_or_a_refused_index_is_access_refused() -> None:
    rejected = _engine(ElasticsearchAdapter, {"/": httpx.Response(401, json={})})
    assert level_check.identify(rejected, "elasticsearch").detection_class == "auth_required"
    no_metadata = _engine(
        ElasticsearchAdapter,
        {
            "/": httpx.Response(403, json={}),
            "/records/_settings/index.version.created": httpx.Response(403, json={}),
        },
    )
    assert level_check.identify(no_metadata, "elasticsearch").detection_class == "auth_required"


class _LeastPrivilege(PermissiveCapsAdapter):
    """The recommended account: index reads, no cluster ``monitor``."""

    def __init__(self, created: str = "8512000") -> None:
        super().__init__()
        self.created = created

    def detect(self) -> dict[str, Any]:
        raise ConnectorError("access_denied", "monitor needed", {"status_code": 403})

    def index_creation(self) -> tuple[list[object], bool]:
        return [self.created], True


def test_a_least_privilege_account_publishes_at_b() -> None:
    container.adapter = _LeastPrivilege()
    service.apply_config(_publish())
    record = container.support_assessment
    assert record is not None
    assert record.assessment.level == "B"
    assert container.config_manager.config.publication.status == "public"


def test_revoked_credentials_suspend_the_publication() -> None:
    service.apply_config(_publish())

    def refused() -> dict[str, Any]:
        raise ConnectorError("access_denied", "rejected", {"status_code": 401})

    container.adapter.detect = refused  # type: ignore[method-assign]
    assert service.reassess().level == "D"
    assert container.config_manager.config.publication.status == "suspended"


def test_wizard_probe_falls_back_to_the_indices() -> None:
    from app.admin_ui.routes import _probe_root_or_indices

    probe = _probe_root_or_indices(_LeastPrivilege())
    (evidence,) = probe["evidence"]
    assert evidence["signature"] == "index_version_created"
    assert evidence["product"] == "elasticsearch"
    assert evidence["version_floor"] == "8.0"


# ---------------------------------------------------------------------------
# Finding 2 — a state and its epoch are pinned together (DP-12)
# ---------------------------------------------------------------------------


def test_a_change_between_reading_the_state_and_its_epoch_is_seen(client: TestClient) -> None:
    container.config = _publish()

    class _BumpOnLease(PermissiveCapsAdapter):
        bumped = False

        def lease(self) -> None:
            # ``pin`` has read the state; a change lands right now.
            if not self.bumped:
                self.bumped = True
                container.bump_publication_epoch()

        def release(self) -> None:
            return None

    container.adapter = _BumpOnLease()
    response = client.get("/v1/search?q=x")
    assert response.status_code == 503, response.text
    assert response.json()["error"]["code"] == "publication_changed"


@pytest.mark.parametrize("name", ["suggest", "iiif_manifest_redirect", "oai_pmh_endpoint"])
def test_every_remaining_data_route_revalidates_after_its_reads(name: str) -> None:
    from app.public_api import routes

    source = inspect.getsource(getattr(routes, name))
    body = source.split('"""', 2)[-1]
    reads = max(body.rfind("container.adapter"), body.rfind("handle("))
    assert 0 <= reads < body.rfind("container.revalidate()")


def test_suggest_is_not_answered_after_a_change(client: TestClient) -> None:
    container.config = _publish()

    class _BumpOnSuggest(PermissiveCapsAdapter):
        def suggest(self, query: Any) -> Any:
            container.bump_publication_epoch()
            return super().suggest(query)

    container.adapter = _BumpOnSuggest()
    response = client.get("/v1/suggest?q=ab")
    assert response.status_code == 503, response.text
    assert response.json()["error"]["code"] == "publication_changed"


# ---------------------------------------------------------------------------
# Finding 3 — the instance contract only past the publication gate
# ---------------------------------------------------------------------------


class _CountingCaps(PermissiveCapsAdapter):
    probes = 0

    def capabilities(self) -> Any:
        type(self).probes += 1
        return super().capabilities()


def _search_params(doc: dict[str, Any]) -> list[str]:
    return [p["name"] for p in doc["paths"]["/v1/search"]["get"].get("parameters", [])]


def test_openapi_for_an_anonymous_caller_of_a_partner_instance_is_generic(
    client: TestClient,
) -> None:
    from app.main import app

    container.config = _publish(status="partners")
    _CountingCaps.probes = 0
    container.adapter = _CountingCaps()
    response = client.get("/v1/openapi.json")
    assert response.status_code == 200
    generic = app.openapi()["paths"]["/v1/search"]["get"].get("parameters", [])
    assert _search_params(response.json()) == [p["name"] for p in generic]
    assert _CountingCaps.probes == 0


def test_openapi_for_an_authorized_caller_is_the_instance_contract(
    client: TestClient,
) -> None:
    container.config = _publish(status="partners")
    key = container.api_keys.create("partner-openapi").key
    _CountingCaps.probes = 0
    container.adapter = _CountingCaps()
    response = client.get("/v1/openapi.json", headers={"x-api-key": key})
    assert response.status_code == 200
    assert _CountingCaps.probes >= 1


# ---------------------------------------------------------------------------
# Findings 4 and 10 — the wizard probe
# ---------------------------------------------------------------------------


def test_wizard_probe_refuses_credentials_in_clear_to_a_remote_host() -> None:
    from app.admin_ui.setup_service import SetupDraft, build_probe_adapter

    draft = SetupDraft()
    draft.backend = {
        "type": "elasticsearch",
        "url": "http://es.internal:9200",
        "auth": {"mode": "basic", "username": "reader", "password": "typed-in-the-wizard"},
    }
    with pytest.raises(AppError) as exc:
        build_probe_adapter(draft, container.config_manager.config)
    assert exc.value.status_code == 400
    assert exc.value.details["field"] == "backend.url"


def test_wizard_evidence_comes_from_the_registry_detectors() -> None:
    from pathlib import Path

    from app.connectors.detection import root_evidence

    corpus = Path(__file__).resolve().parents[1] / "fixtures" / "detection"
    root = json.loads((corpus / "es-8.15-root.json").read_text(encoding="utf-8"))
    (evidence,) = root_evidence(root)
    assert evidence["signature"] == "es_root_version"
    assert evidence["class"] == "confirmed"
    assert evidence["version"] == "8.15.3"
    # Something that only looks like a root proves nothing.
    (nothing,) = root_evidence({"version": {"number": "8.15.3"}})
    assert nothing["signature"] is None


# ---------------------------------------------------------------------------
# Finding 5 — an acknowledgement covers one source and its reasons
# ---------------------------------------------------------------------------


def test_an_acknowledgement_is_stamped_with_its_source() -> None:
    container.adapter.version_number = "9.1.0"
    service.apply_config(_publish(level_override=_override()))
    override = container.config_manager.config.publication.level_override
    assert override is not None and override.source is not None
    # The same source: the stamped acknowledgement still holds.
    service.apply_config(container.config_manager.config.model_copy(deep=True))


def test_an_acknowledgement_does_not_follow_another_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.admin_ui import capability_check

    container.adapter.version_number = "9.1.0"
    service.apply_config(_publish(level_override=_override()))
    other = PermissiveCapsAdapter()
    other.version_number = "9.1.0"
    monkeypatch.setattr(capability_check, "build_adapter", lambda _cfg: other)
    data = container.config_manager.config.model_dump(mode="python")
    data["backend"]["url"] = "https://other.example:9200"
    with pytest.raises(AppError) as exc:
        service.apply_config(AppConfig.model_validate(data))
    assert exc.value.code == "support_level_refused"
    assert "another source" in exc.value.message
    # Renewing the acknowledgement (without ``source``) publishes it.
    data["publication"]["level_override"]["source"] = None
    service.apply_config(AppConfig.model_validate(data))
    assert container.config_manager.config.backend.url == "https://other.example:9200"


# ---------------------------------------------------------------------------
# Findings 6, 7 and 9
# ---------------------------------------------------------------------------


def test_an_unqualified_connector_is_c() -> None:
    data = load_registry()["elasticsearch"].model_dump(mode="python")
    data["qualification"] = {"status": "none", "note": "not qualified in this test"}
    entry = RegistryEntry.model_validate(data)
    result = support_level(
        SourceIdentity("elasticsearch", "confirmed", "8.15.3"), entry, LIVE, "passed"
    )
    assert result.level == "C"
    assert any("not qualified" in r for r in result.reasons)


def test_reassess_suspends_only_the_configuration_it_assessed() -> None:
    service.apply_config(_publish())
    changed = container.config_manager.config.model_dump(mode="python")
    changed["mapping"]["title"] = {"source": "description", "mode": "direct"}

    def changed_then_refused() -> dict[str, Any]:
        container.reload(AppConfig.model_validate(changed))
        raise ConnectorError("access_denied", "rejected", {"status_code": 401})

    container.adapter.detect = changed_then_refused  # type: ignore[method-assign]
    with pytest.raises(AppError) as exc:
        service.reassess()
    assert exc.value.status_code == 409
    assert container.config_manager.config.publication.status == "public"


@pytest.mark.parametrize("name", ["DISCOVERY_MAX_REQUESTS", "DISCOVERY_CONCURRENCY"])
def test_a_fractional_discovery_budget_is_refused(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    from app.connectors.detection import ProbeBudget

    monkeypatch.setenv(f"SILENE_{name}", "2.5")
    with pytest.raises(ConnectorError) as exc:
        ProbeBudget.from_env()
    assert "whole number" in exc.value.message
