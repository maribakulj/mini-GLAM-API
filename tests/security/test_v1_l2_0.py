"""Lot L2-0: decisions D-8 (opt-in version check) and DP-11 (/metrics).

D-2 (imports frozen) is covered in ``test_audit_2026_12.py``.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.admin_api import releases as releases_mod
from app.dependencies import container


@pytest.fixture(autouse=True)
def _fresh_release_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    from app import dependencies
    from tests._fakes import FakeAdapter

    releases_mod._invalidate_cache()
    # A configuration change rebuilds the adapter: keep the fake one.
    monkeypatch.setattr(dependencies, "build_adapter", lambda _cfg: FakeAdapter())


def _no_network(*_: Any, **__: Any) -> Any:  # pragma: no cover - the failure
    raise AssertionError("the release check contacted GitHub")


def test_d8_release_check_is_off_by_default_and_never_calls_out(
    client: TestClient,
    admin_headers: dict[str, str],
    admin_ui_session: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.config.models import AppConfig

    assert AppConfig().maintenance.release_check is False
    monkeypatch.setattr(releases_mod, "_fetch_latest_from_github", _no_network)
    body = client.get("/admin/v1/releases", headers=admin_headers).json()
    assert body["release_check_disabled"] is True
    assert body["update_available"] is None
    page = client.get("/admin/ui")
    assert page.status_code == 200
    assert "Update check disabled" in page.text


def test_d8_the_old_environment_switch_is_gone(
    client: TestClient, admin_headers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """One source of truth: the configuration, not SILENE_DISABLE_RELEASE_CHECK."""
    container.config_manager.config.maintenance.release_check = True
    monkeypatch.setenv("SILENE_DISABLE_RELEASE_CHECK", "1")
    monkeypatch.setattr(
        releases_mod, "_fetch_latest_from_github", lambda *a, **kw: {"latest_version": "9.9.9"}
    )
    body = client.get("/admin/v1/releases", headers=admin_headers).json()
    assert body["release_check_disabled"] is False
    assert body["latest_version"] == "9.9.9"


def test_d8_dashboard_toggle_turns_the_check_on_and_off(
    client: TestClient, admin_ui_session: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        releases_mod,
        "_fetch_latest_from_github",
        lambda *a, **kw: {"latest_version": "9.9.9", "html_url": "https://example.org/r"},
    )
    resp = client.post(
        "/admin/ui/maintenance/release-check",
        data={"csrf_token": admin_ui_session, "enabled": "true"},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert container.config_manager.config.maintenance.release_check is True
    assert "9.9.9 is available" in client.get("/admin/ui").text

    resp = client.post(
        "/admin/ui/maintenance/release-check",
        data={"csrf_token": admin_ui_session, "enabled": "false"},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert container.config_manager.config.maintenance.release_check is False


def test_d8_toggle_requires_csrf(client: TestClient, admin_ui_session: str) -> None:
    resp = client.post("/admin/ui/maintenance/release-check", data={"enabled": "true"})
    assert resp.status_code == 403
    assert container.config_manager.config.maintenance.release_check is False


def test_d8_request_carries_no_version_or_instance_identifier() -> None:
    from importlib import import_module, reload

    fetch = reload(import_module("app.admin_api.releases"))._fetch_latest_from_github
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"tag_name": "v9.9.9"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert fetch("o/r", client=client)["latest_version"] == "9.9.9"
    (request,) = seen
    assert request.headers["user-agent"] == "Silene"
    from app import __version__

    assert __version__ not in str(request.url) + str(dict(request.headers))


# ---------------------------------------------------------------------------
# DP-11: /metrics is protected in every environment
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("env", ["development", "production"])
def test_dp11_metrics_needs_the_token_or_the_admin_key(
    client: TestClient,
    admin_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    env: str,
) -> None:
    monkeypatch.setenv("SILENE_ENV", env)
    monkeypatch.delenv("SILENE_METRICS_TOKEN", raising=False)
    assert client.get("/metrics").status_code == 401
    assert client.get("/metrics", headers=admin_headers).status_code == 200
    monkeypatch.setenv("SILENE_METRICS_TOKEN", "scrape-secret")
    assert client.get("/metrics").status_code == 401
    assert client.get("/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 401
    ok = client.get("/metrics", headers={"Authorization": "Bearer scrape-secret"})
    assert ok.status_code == 200


# ---------------------------------------------------------------------------
# DP-9: OAI-PMH over a directly-read engine needs an explicit acknowledgment
# ---------------------------------------------------------------------------


def test_dp9_oai_in_direct_mode_requires_the_completeness_acknowledgment() -> None:
    from pydantic import ValidationError

    from app.config.models import AppConfig

    oai = {
        "enabled": True,
        "datestamp_field": "modified",
        "repository_identifier": "repo.example.org",
        "admin_email": "oai@example.org",
    }
    with pytest.raises(ValidationError, match="direct_completeness_acknowledged"):
        AppConfig.model_validate({"oai": oai})
    cfg = AppConfig.model_validate({"oai": {**oai, "direct_completeness_acknowledged": True}})
    assert cfg.oai.enabled
    # Off, nothing to acknowledge.
    assert AppConfig.model_validate({"oai": {"enabled": False}}).oai.enabled is False
