"""Lot L2-d: support levels A-D (spec V1 §2.1, decision I-2).

* :func:`support_level` is pure: each rule is tested on its own;
* the single apply path measures the level on the source: D is refused,
  C is refused unless ``publication.level_override`` acknowledges it;
* the acknowledgement lives in the publication block (revision moves);
* a live publication that falls to D is suspended with its reason, and an
  outage never suspends anything;
* the dashboard shows the level, and its security zone the acknowledgement.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config.models import AppConfig
from app.connectors.contracts import Capabilities
from app.connectors.errors import ConnectorError
from app.connectors.levels import LiveChecks, SourceIdentity, support_level
from app.connectors.registry import RegistryEntry, load_registry
from app.dependencies import container
from app.errors import AppError
from app.publication import service
from tests._fakes import PermissiveCapsAdapter
from tests._publication import published

CAPS = Capabilities(
    text_search=True,
    lookup=True,
    filters=True,
    facets=True,
    sorts=True,
    suggest=True,
    date_range=True,
    enumeration=True,
    exact_totals=True,
    deletions=False,
    max_depth=10_000,
    visibility="predicate",
)
LIVE = LiveChecks(CAPS)
ES = SourceIdentity("elasticsearch", "confirmed", "8.15.3")


def _entry(base: str, **changes: Any) -> RegistryEntry:
    data = load_registry()[base].model_dump(mode="python")
    data.update(changes)
    return RegistryEntry.model_validate(data)


def _certified_koha() -> RegistryEntry:
    """A hypothetical certified application profile on synthetic lines.

    Its refused versions are dropped: this ladder (A, B, C, fallback) is
    about qualification; the refused versions of the real profile are
    tested by lot L5-d (``test_v1_l5d_koha``).
    """
    koha = load_registry()["koha"].model_dump(mode="python")
    koha["unsafe_ranges"] = []
    koha["interfaces"] = [
        {**koha["interfaces"][0], "adapter": "koha"},
    ]
    koha["qualification"] = {
        "status": "certified",
        "tested_versions": [
            {
                "line": "24.11",
                "exact": "24.11.2",
                "qualified_on": "2026-12-14",
                "ci": "synthetic ci",
                "dataset": "synthetic dataset",
            }
        ],
        "supported_ranges": [
            {
                "minimum": "24.05",
                "maximum_exclusive": "25",
                "justification": "synthetic range for the level tests",
            }
        ],
    }
    return RegistryEntry.model_validate(koha)


# ---------------------------------------------------------------------------
# The pure function
# ---------------------------------------------------------------------------


def test_certified_engine_in_range_is_b_never_a() -> None:
    es = load_registry()["elasticsearch"]
    for version in ("8.15.3", "8.17.0", "7.17.29"):
        result = support_level(
            SourceIdentity("elasticsearch", "confirmed", version), es, LIVE, "passed"
        )
        assert result.level == "B", version
        assert result.publishable
    assert "mapping and the visibility" in result.reasons[0]


@pytest.mark.parametrize("version", ["9.0.0", "8.14.9", "7.16.0", None, "garbage"])
def test_engine_version_outside_every_range_or_unknown_is_c(version: str | None) -> None:
    es = load_registry()["elasticsearch"]
    result = support_level(
        SourceIdentity("elasticsearch", "confirmed", version), es, LIVE, "passed"
    )
    assert result.level == "C"
    assert not result.publishable


def test_snapshot_suffix_is_ignored() -> None:
    es = load_registry()["elasticsearch"]
    result = support_level(
        SourceIdentity("elasticsearch", "confirmed", "8.15.3-SNAPSHOT"), es, LIVE, "passed"
    )
    assert result.level == "B"
    assert result.version == "8.15.3"


@pytest.mark.parametrize("proof", ["absent", "failed"])
def test_no_visibility_proof_is_d(proof: Any) -> None:
    result = support_level(ES, load_registry()["elasticsearch"], LIVE, proof)
    assert result.level == "D"
    assert "visibility" in " ".join(result.reasons)


def test_access_refused_is_d() -> None:
    identity = SourceIdentity("elasticsearch", "auth_required")
    result = support_level(identity, load_registry()["elasticsearch"], LIVE, "passed")
    assert result.level == "D"
    assert "refused" in result.reasons[0]


def test_no_usable_interface_is_d() -> None:
    assert support_level(ES, None, LIVE, "passed").level == "D"
    koha = load_registry()["koha"].model_dump(mode="python")
    koha["interfaces"] = [{**koha["interfaces"][0], "adapter": None}]
    unimplemented = RegistryEntry.model_validate(koha)
    result = support_level(
        SourceIdentity("koha", "confirmed", "25.11.11"), unimplemented, LIVE, "passed"
    )
    assert result.level == "D"
    assert "no connector implements" in result.reasons[0]


def test_another_product_than_the_entry_is_d() -> None:
    identity = SourceIdentity("opensearch", "unsupported", "2.19.0")
    result = support_level(identity, load_registry()["elasticsearch"], LIVE, "passed")
    assert result.level == "D"
    assert "answers as opensearch" in result.reasons[0]


def test_d_outranks_c() -> None:
    result = support_level(
        SourceIdentity("elasticsearch", "auth_required", "9.0.0"),
        load_registry()["elasticsearch"],
        LiveChecks(None),
        "passed",
    )
    assert result.level == "D"


def test_experimental_entry_is_c() -> None:
    entry = _entry(
        "elasticsearch",
        qualification={
            **load_registry()["elasticsearch"].qualification.model_dump(mode="python"),
            "status": "experimental",
            "note": "under qualification on a partner dataset",
        },
    )
    result = support_level(ES, entry, LIVE, "passed")
    assert result.level == "C"
    assert "experimental" in result.reasons[0]


def test_failed_live_checks_are_c() -> None:
    es = load_registry()["elasticsearch"]
    unmeasured = support_level(ES, es, LiveChecks(None), "passed")
    assert unmeasured.level == "C"
    failing = support_level(ES, es, LiveChecks(CAPS, ("Sort 'date': unfit",)), "passed")
    assert failing.level == "C"
    no_enum = Capabilities(**{**CAPS.__dict__, "enumeration": False})
    missing = support_level(ES, es, LiveChecks(no_enum), "passed")
    assert missing.level == "C"
    assert "'enumeration' promised" in missing.reasons[0]


def test_engines_promise_the_capabilities_they_measure() -> None:
    for name in ("elasticsearch", "opensearch"):
        assert "enumeration" in load_registry()[name].capabilities
    assert load_registry()["koha"].capabilities == ()


def test_certified_application_on_a_tested_line_is_a() -> None:
    koha = _certified_koha()
    a = support_level(SourceIdentity("koha", "confirmed", "24.11.2"), koha, LIVE, "passed")
    assert a.level == "A"
    assert a.fallback is None
    # Supported but untested line: B, with the generic fallback offered.
    b = support_level(SourceIdentity("koha", "confirmed", "24.05.1"), koha, LIVE, "passed")
    assert b.level == "B"
    assert b.fallback == "oai-pmh"
    assert "continue with the generic oai-pmh connector" in b.notes[0]
    # Tested line but only probable detection: B.
    probable = support_level(SourceIdentity("koha", "probable", "24.11.2"), koha, LIVE, "passed")
    assert probable.level == "B"
    # Out of range: C, still with the fallback.
    old = support_level(SourceIdentity("koha", "confirmed", "23.11"), koha, LIVE, "passed")
    assert old.level == "C"
    assert old.fallback == "oai-pmh"


# ---------------------------------------------------------------------------
# The apply path
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _unpublished_start(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start each test unpublished, so publishing runs the checks.

    The index serves every field (the field check is not under test) and
    a reload keeps the test's adapter.
    """
    import app.dependencies as dependencies

    container.adapter = PermissiveCapsAdapter()
    monkeypatch.setattr(dependencies, "build_adapter", lambda _cfg: container.adapter)
    live = container.config_manager.config.model_copy(deep=True)
    live.publication.status = "unpublished"
    container.config = live


def _publish(**publication: Any) -> AppConfig:
    """The live configuration, published, with ``publication`` changes."""
    data = container.config_manager.config.model_dump(mode="python")
    data["publication"].update({"status": "public", **publication})
    return AppConfig.model_validate(data)


def _override() -> dict[str, Any]:
    return {
        "reason": "Elasticsearch 9 tested by hand on our staging index",
        "acknowledged_at": datetime(2026, 12, 14, tzinfo=timezone.utc),
    }


def test_publishing_a_b_source_records_the_assessment() -> None:
    service.apply_config(_publish())
    record = container.support_assessment
    assert record is not None
    assert record.assessment.level == "B"
    assert record.assessment.version == "8.15.3"


def test_level_c_is_refused_without_an_acknowledgement() -> None:
    container.adapter.version_number = "9.1.0"
    with pytest.raises(AppError) as exc:
        service.apply_config(_publish())
    assert exc.value.code == "support_level_refused"
    assert exc.value.status_code == 400
    assert exc.value.details["level"] == "C"
    assert container.config_manager.config.publication.status == "unpublished"
    assert container.support_assessment is None


def test_level_c_publishes_with_an_acknowledgement_that_moves_the_revision() -> None:
    container.adapter.version_number = "9.1.0"
    before = container.config_manager.config.publication.revision
    service.apply_config(_publish(level_override=_override()))
    pub = container.config_manager.config.publication
    assert pub.status == "public"
    assert pub.level_override is not None
    assert pub.revision == before + 1
    assert container.support_assessment is not None
    assert container.support_assessment.assessment.level == "C"


def test_an_acknowledgement_never_publishes_level_d() -> None:
    def refused() -> dict[str, Any]:
        raise ConnectorError("access_denied", "Backend refused the credentials")

    container.adapter.detect = refused  # type: ignore[method-assign]
    with pytest.raises(AppError) as exc:
        service.apply_config(_publish(level_override=_override()))
    assert exc.value.code == "support_level_refused"
    assert exc.value.details["level"] == "D"


def test_acknowledgement_needs_a_reason() -> None:
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        published(level_override={"reason": "ok", "acknowledged_at": "2026-12-14T00:00:00Z"})
    with pytest.raises(ValidationError):
        published(
            level_override={
                "level": "D",
                "reason": "visibility cannot be acknowledged",
                "acknowledged_at": "2026-12-14T00:00:00Z",
            }
        )


def test_another_backend_is_assessed_through_its_own_adapter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.admin_ui import capability_check

    other = PermissiveCapsAdapter()
    other.version_number = "8.10.0"
    monkeypatch.setattr(capability_check, "build_adapter", lambda _cfg: other)
    candidate = _publish()
    candidate.backend.url = "https://other.example:9200"
    candidate = AppConfig.model_validate(candidate.model_dump(mode="python"))
    with pytest.raises(AppError) as exc:
        service.apply_config(candidate)
    assert exc.value.details["level"] == "C"


# ---------------------------------------------------------------------------
# Operation: D suspends, an outage does not
# ---------------------------------------------------------------------------


def test_falling_to_d_suspends_with_the_reason_and_resume_rechecks() -> None:
    service.apply_config(_publish())
    real_detect = container.adapter.detect

    def refused() -> dict[str, Any]:
        raise ConnectorError("access_denied", "Backend refused the credentials")

    container.adapter.detect = refused  # type: ignore[method-assign]
    assessment = service.reassess()
    assert assessment.level == "D"
    pub = container.config_manager.config.publication
    assert pub.status == "suspended"
    assert pub.resume_status == "public"
    assert pub.suspension_reason is not None
    assert "access to the source is refused" in pub.suspension_reason
    # Still D: resuming is refused.
    with pytest.raises(AppError) as exc:
        service.resume()
    assert exc.value.code == "support_level_refused"
    container.adapter.detect = real_detect  # type: ignore[method-assign]
    service.resume()
    pub = container.config_manager.config.publication
    assert pub.status == "public"
    assert pub.suspension_reason is None


def test_level_c_in_operation_is_shown_not_suspended() -> None:
    service.apply_config(_publish())
    container.adapter.version_number = "9.0.0"
    assert service.reassess().level == "C"
    assert container.config_manager.config.publication.status == "public"


def test_an_outage_never_suspends() -> None:
    service.apply_config(_publish())

    def down() -> dict[str, Any]:
        raise ConnectorError("unavailable", "Backend is unavailable")

    container.adapter.detect = down  # type: ignore[method-assign]
    with pytest.raises(ConnectorError):
        service.reassess()
    assert container.config_manager.config.publication.status == "public"


# ---------------------------------------------------------------------------
# Admin API and dashboard
# ---------------------------------------------------------------------------


def test_admin_api_reports_and_checks_the_level(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    assert client.get("/admin/v1/support-level").status_code == 401
    empty = client.get("/admin/v1/support-level", headers=admin_headers).json()
    assert empty["assessment"] is None
    service.apply_config(_publish())
    checked = client.post("/admin/v1/support-level/check", headers=admin_headers)
    assert checked.status_code == 200, checked.text
    body = checked.json()
    assert body["assessment"]["level"] == "B"
    assert body["assessment"]["label"] == "Compatible under conditions"
    assert body["publication"]["status"] == "public"

    def refused() -> dict[str, Any]:
        raise ConnectorError("access_denied", "Backend refused the credentials")

    container.adapter.detect = refused  # type: ignore[method-assign]
    body = client.post("/admin/v1/support-level/check", headers=admin_headers).json()
    assert body["assessment"]["level"] == "D"
    assert body["publication"]["status"] == "suspended"
    state = client.get("/admin/v1/publication", headers=admin_headers).json()
    assert "Support level D" in state["suspension_reason"]


def test_undeclared_visibility_is_d_and_nothing_to_suspend() -> None:
    live = container.config_manager.config.model_copy(deep=True)
    live.publication.scope.visibility.strategy = "undeclared"
    live.publication.scope.visibility.evidence = None
    container.config = live
    assert service.reassess().level == "D"
    assert container.config_manager.config.publication.status == "unpublished"


def test_dashboard_shows_the_level_and_the_security_zone(
    client: TestClient, admin_ui_session: str
) -> None:
    page = client.get("/admin/ui").text
    assert "Not checked since Silene started: check the source now." in page
    assert 'id="ind-security-level_c"' not in page
    response = client.post(
        "/admin/ui/support-level/check",
        data={"csrf_token": admin_ui_session},
        follow_redirects=False,
    )
    assert response.status_code == 303
    page = client.get("/admin/ui").text
    assert "Level B, compatible under conditions" in page


def test_dashboard_check_requires_csrf(client: TestClient, admin_ui_session: str) -> None:
    response = client.post("/admin/ui/support-level/check", data={}, follow_redirects=False)
    assert response.status_code in {400, 403}
    assert container.support_assessment is None
