"""Support level of the configured source, measured on it (decision I-2).

:func:`assess` gathers what :func:`app.connectors.levels.support_level`
needs from a live adapter: who answers (``detect``), what it can do
(``capabilities`` and the field check) and whether visibility is proven.
:func:`enforce` turns the level into a publication decision:

* A and B publish (B is shown as "compatible under conditions");
* C publishes only with ``publication.level_override``, an expert
  acknowledgement recorded in the publication revision;
* D never publishes.

An unreachable source raises (``backend_unavailable``): an unverified
configuration is not published, and a passing outage never suspends one.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone

from app.adapters.base import BackendAdapter
from app.adapters.source_load import with_live_ceiling
from app.admin_ui import capability_check
from app.admin_ui.capability_check import CapabilityIssue, check_capabilities
from app.config.models import AppConfig
from app.connectors.engine_version import engine_evidence
from app.connectors.errors import ConnectorError
from app.connectors.levels import (
    LevelAssessment,
    LiveChecks,
    SourceIdentity,
    VisibilityProof,
    support_level,
)
from app.connectors.registry import load_registry
from app.errors import AppError
from app.publication.models import PublicationConfig

_SCOPE_USAGE = "Publication scope"


@dataclass(frozen=True)
class AssessmentRecord:
    """The last assessment and when it ran, shown on the dashboard."""

    assessment: LevelAssessment
    assessed_at: datetime

    def as_dict(self) -> dict[str, object]:
        return {**self.assessment.as_dict(), "assessed_at": self.assessed_at.isoformat()}


def identify(adapter: BackendAdapter, backend_type: str) -> SourceIdentity:
    """Who answers at the configured URL, from the adapter's root check."""
    try:
        info = adapter.detect()
    except ConnectorError as exc:
        if exc.kind == "access_denied":
            if exc.details.get("status_code") == 403:
                return _identify_from_indices(adapter, backend_type)
            return SourceIdentity(backend_type, "auth_required")
        if exc.kind == "unsupported":
            found = exc.details.get("found")
            version = exc.details.get("version")
            return SourceIdentity(
                str(found) if found else backend_type,
                "unsupported",
                str(version) if version else None,
            )
        raise
    version_info = info.get("version")
    number = version_info.get("number") if isinstance(version_info, dict) else None
    product = info.get("distribution") or backend_type
    return SourceIdentity(str(product), "confirmed", str(number) if number else None)


def _identify_from_indices(adapter: BackendAdapter, backend_type: str) -> SourceIdentity:
    """The root needs ``monitor``; the indices still prove who answers (I-2).

    A 403 on ``GET /`` is the recommended least-privilege account, not a
    refusal. The indices' ``index.version.created`` prove the product and
    a version floor; a refusal there (no ``view_index_metadata``) is.
    """
    read = getattr(adapter, "index_creation", None)
    if not callable(read):
        return SourceIdentity(backend_type, "auth_required")
    try:
        created, elastic_header = read()
    except ConnectorError as exc:
        if exc.kind == "access_denied":
            return SourceIdentity(backend_type, "auth_required")
        raise
    evidence = engine_evidence(list(created), bool(elastic_header))
    return SourceIdentity(
        evidence.product,
        "probable",
        None,
        restricted=True,
        version_floor=evidence.floor,
    )


def visibility_proof(config: AppConfig, issues: list[CapabilityIssue]) -> VisibilityProof:
    """Absent when undeclared; failed when the source cannot apply it."""
    visibility = config.publication.scope.visibility
    if visibility.strategy == "undeclared":
        return "absent"
    predicate = visibility.predicate()
    if predicate is not None and any(
        i.blocking and i.usage == _SCOPE_USAGE and i.field == predicate.field for i in issues
    ):
        return "failed"
    return "passed"


def assess(
    config: AppConfig,
    adapter: BackendAdapter,
    issues: list[CapabilityIssue] | None = None,
) -> LevelAssessment:
    """The level of ``config``'s source, measured through ``adapter``."""
    identity = identify(adapter, config.backend.type)
    failures: list[str] = []
    caps = None
    try:
        try:
            caps = adapter.capabilities()
        except ConnectorError as exc:
            if exc.kind in {"unavailable", "access_denied"}:
                raise
            failures.append(f"capabilities: {exc.message}")
        if issues is None:
            issues = check_capabilities(config, adapter)
    except ConnectorError as exc:
        if exc.kind != "access_denied":
            raise
        # The data itself is refused (revoked or narrowed credentials):
        # level D, and a serving publication is suspended (I-2).
        identity = SourceIdentity(config.backend.type, "auth_required", identity.version)
        issues = []
    failures.extend(i.message for i in issues if i.blocking and i.usage != _SCOPE_USAGE)
    entry = load_registry().get(config.backend.type)
    return support_level(
        identity, entry, LiveChecks(caps, tuple(failures)), visibility_proof(config, issues)
    )


def assess_with_new_adapter(
    config: AppConfig, issues: list[CapabilityIssue] | None = None
) -> LevelAssessment:
    """:func:`assess` through a throwaway adapter for ``config``'s backend."""
    # The live ceiling when it reads the live server (second review of L8, F3).
    adapter = with_live_ceiling(capability_check.build_adapter(config))
    try:
        return assess(config, adapter, issues)
    finally:
        client = getattr(adapter, "client", None)
        if client is not None:
            client.close()


def fingerprint(config: AppConfig, assessment: LevelAssessment) -> str:
    """What a level C acknowledgement covers: this source, these reasons."""
    backend = config.backend
    payload = [
        backend.type,
        backend.url,
        backend.index,
        assessment.version,
        sorted(assessment.reasons),
    ]
    return hashlib.sha256(json.dumps(payload).encode("utf-8")).hexdigest()[:16]


def enforce(config: AppConfig, assessment: LevelAssessment) -> PublicationConfig:
    """Refuse a publication its level does not allow (decision I-2).

    Returns the publication block to apply: a new level C acknowledgement
    is stamped with the source and reasons it covers; one stamped for
    another source or other reasons is refused.
    """
    publication = config.publication
    details: dict[str, object] = {
        "level": assessment.level,
        "reasons": list(assessment.reasons),
    }
    if assessment.fallback is not None:
        details["fallback"] = assessment.fallback
    if assessment.level == "D":
        raise AppError(
            "support_level_refused",
            "This source cannot be published (level D)",
            details,
            status_code=400,
        )
    if assessment.level != "C":
        return publication
    override = publication.level_override
    if override is None:
        raise AppError(
            "support_level_refused",
            "This source is level C: publishing it needs an expert acknowledgement "
            "(publication.level_override with a reason)",
            details,
            status_code=400,
        )
    covered = fingerprint(config, assessment)
    if override.source is None:
        stamped = override.model_copy(update={"source": covered})
        return publication.model_copy(update={"level_override": stamped})
    if override.source != covered:
        raise AppError(
            "support_level_refused",
            "The level C acknowledgement covers another source or other reasons: "
            "renew it (publication.level_override without 'source')",
            details,
            status_code=400,
        )
    return publication


def record(assessment: LevelAssessment) -> AssessmentRecord:
    return AssessmentRecord(assessment, datetime.now(timezone.utc))
