"""Lot L2-g: decision DP-12, one frozen state per request (OPS-02).

* a public request reads configuration, policy, adapter and mapper from
  the snapshot taken when it started, whatever reloads meanwhile;
* a change that may restrict publication (publication block, key status
  or capabilities) moves ``publication_epoch``; a data route that sees it
  moved answers ``503 publication_changed`` with ``Retry-After: 1``;
* the snapshot holds the configuration the manager serves after a reload;
* a request leases its adapter: a reload closes the old one once drained,
  and at the latest ``RETIRE_MAX_SECONDS`` after.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.adapters.elasticsearch.adapter import ElasticsearchAdapter
from app.config.models import AppConfig
from app.connectors.contracts import SearchPage
from app.dependencies import container
from app.publication import service
from tests._fakes import PermissiveCapsAdapter


@pytest.fixture(autouse=True)
def _reloads_keep_fakes(monkeypatch: pytest.MonkeyPatch) -> None:
    """A reload builds a fresh fake adapter instead of reaching a backend."""
    import app.dependencies as dependencies

    monkeypatch.setattr(dependencies, "build_adapter", lambda _cfg: PermissiveCapsAdapter())


class _DuringSearch(PermissiveCapsAdapter):
    """Runs ``action`` in the middle of a search, as a concurrent admin would."""

    def __init__(self, action: Any) -> None:
        super().__init__()
        self.action = action

    def search(self, query: Any) -> SearchPage:
        page = super().search(query)
        self.action()
        return page


def _changed_mapping() -> AppConfig:
    data = container.config_manager.config.model_dump(mode="python")
    data["mapping"]["title"] = {"source": "description", "mode": "direct"}
    return AppConfig.model_validate(data)


def test_a_reload_during_a_request_does_not_change_what_it_reads(client: TestClient) -> None:
    seen: dict[str, Any] = {}

    def reload_mapping() -> None:
        container.reload(_changed_mapping())
        seen["mapper"] = container.mapper
        seen["config"] = container.config

    adapter = _DuringSearch(reload_mapping)
    container.adapter = adapter
    before_mapper = container.mapper
    before_config = container.config
    response = client.get("/v1/search?q=x")
    # The publication block did not change: the request is answered, with
    # the snapshot it started with.
    assert response.status_code == 200, response.text
    assert seen["mapper"] is before_mapper
    assert seen["config"] is before_config
    # Outside the request, the live state is the new one.
    assert container.mapper is not before_mapper
    assert container.config.mapping["title"].source == "description"


def test_a_suspension_during_a_request_is_a_503_publication_changed(client: TestClient) -> None:
    container.adapter = _DuringSearch(service.suspend)
    response = client.get("/v1/search?q=x")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "publication_changed"
    assert response.headers["Retry-After"] == "1"
    # The next request sees the suspension itself.
    after = client.get("/v1/search?q=x")
    assert after.json()["error"]["code"] == "publication_suspended"


def test_a_key_revoked_during_a_request_is_not_answered(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    from app.admin_api.keys import _service

    container.config_manager.config.publication.status = "partners"
    key = container.api_keys.create("partner-a").key
    container.adapter = _DuringSearch(lambda: _service().set_status("partner-a", "revoke"))
    response = client.get("/v1/search?q=x", headers={"x-api-key": key})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "publication_changed"
    assert client.get("/v1/search?q=x", headers={"x-api-key": key}).status_code == 401


@pytest.mark.parametrize(
    "path",
    ["/v1/records/r1", "/v1/facets?q=x&facet=type", "/v1/collections", "/v1/schema"],
)
def test_every_data_route_revalidates(client: TestClient, path: str) -> None:
    class _BumpOnAnyRead(PermissiveCapsAdapter):
        def get_record(self, record_id: str, scope: Any) -> Any:
            container.bump_publication_epoch()
            return super().get_record(record_id, scope)

        def get_facets(self, query: Any) -> Any:
            container.bump_publication_epoch()
            return super().get_facets(query)

        def capabilities(self) -> Any:
            container.bump_publication_epoch()
            return super().capabilities()

    container.adapter = _BumpOnAnyRead()
    if path == "/v1/collections":
        # Never touches the backend: bump from the epoch directly.
        original = container.revalidate

        def bump_then_check() -> None:
            container.bump_publication_epoch()
            original()

        container.revalidate = bump_then_check  # type: ignore[method-assign]
        try:
            response = client.get(path)
        finally:
            del container.revalidate
    else:
        response = client.get(path)
    assert response.status_code == 503, response.text
    assert response.json()["error"]["code"] == "publication_changed"


def test_a_change_that_keeps_the_publication_does_not_move_the_epoch() -> None:
    epoch = container.publication_epoch
    container.reload(_changed_mapping())
    assert container.publication_epoch == epoch
    service.suspend()
    assert container.publication_epoch == epoch + 1


def test_the_snapshot_holds_the_configuration_the_manager_serves() -> None:
    container.reload(_changed_mapping())
    assert container.state.config is container.config_manager.config


def test_admin_requests_see_the_live_state(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    container.adapter = PermissiveCapsAdapter()
    payload = container.config_manager.config.model_dump(mode="json")
    payload["publication"]["status"] = "partners"
    response = client.put("/admin/v1/config", headers=admin_headers, json=payload)
    assert response.status_code == 200, response.text
    state = client.get("/admin/v1/publication", headers=admin_headers).json()
    assert state["status"] == "partners"


def _real_adapter() -> ElasticsearchAdapter:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"hits": {"total": {"value": 0}, "hits": []}})

    return ElasticsearchAdapter(
        "https://es.example:9200",
        "records",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        max_retries=0,
    )


def test_a_leased_adapter_is_closed_once_released() -> None:
    adapter = _real_adapter()
    adapter.RETIRE_GRACE_SECONDS = 0.0  # type: ignore[misc]
    adapter.lease()
    adapter.retire()
    adapter._close_if_idle()
    assert not adapter.client.is_closed
    adapter.release()
    assert adapter.client.is_closed


def test_a_retired_adapter_is_closed_after_the_deadline_even_if_held() -> None:
    adapter = _real_adapter()
    adapter.lease()
    adapter.retire()
    adapter._close_now()
    assert adapter.client.is_closed
    adapter.release()  # late release is harmless


def test_pin_leases_and_unpin_releases() -> None:
    adapter = _real_adapter()
    container.adapter = adapter  # type: ignore[assignment]
    token = container.pin()
    assert adapter._inflight == 1
    container.unpin(token)
    assert adapter._inflight == 0
