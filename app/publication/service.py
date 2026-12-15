"""The single path that applies a configuration (spec V1 §12.1, lot L1).

``PUT /admin/v1/config``, ``POST /admin/v1/import-config``,
``POST /admin/v1/setup/create-config``, the admin UI settings form, the
setup wizard's publish button and the emergency suspend / resume all go
through :func:`apply_config`, so they share one validation:

1. backend credentials are bound to their origin;
2. the publication revision is server-managed: it moves on whenever the
   ``publication`` block changes, and only then;
3. a configuration that serves records is checked against the real
   index first (``_field_caps``): blocking issues refuse it;
4. its support level (A-D, decision I-2) is measured on the source: D is
   refused, C needs ``publication.level_override``;
5. the service swaps atomically to the new configuration.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from app.admin_ui.capability_check import (
    CapabilityIssue,
    check_before_publish,
    check_capabilities,
)
from app.config.credential_binding import bind_backend_credentials
from app.config.models import AppConfig
from app.config.revisions import RevisionNote
from app.connectors.levels import LevelAssessment
from app.dependencies import container
from app.errors import AppError
from app.maintenance.credentials import require_credentials
from app.publication import level_check
from app.publication.models import SERVING_STATUSES, PublicationConfig, PublicationStatus
from app.publication.revision import publication_body, with_revision

logger = logging.getLogger("silene.publication")

# What the backend capability check reads: when none of it changes and the
# live configuration already serves, the check has nothing new to say.
_CHECKED_PARTS = ("backend", "mapping", "query_fields", "oai")


def _needs_check(previous: AppConfig, candidate: AppConfig) -> bool:
    if candidate.publication.status not in SERVING_STATUSES:
        return False
    if previous.publication.status not in SERVING_STATUSES:
        return True
    if publication_body(previous) != publication_body(candidate):
        return True
    return any(getattr(previous, part) != getattr(candidate, part) for part in _CHECKED_PARTS)


def _same_backend(a: AppConfig, b: AppConfig) -> bool:
    return a.backend == b.backend


def verify_backend(candidate: AppConfig, *, previous: AppConfig) -> list[CapabilityIssue]:
    """Ask the index what each field ``candidate`` relies on can do.

    The live adapter answers when the backend settings are unchanged;
    otherwise a throwaway adapter for the candidate does.
    """
    if _same_backend(previous, candidate):
        return check_capabilities(candidate, container.adapter)
    return check_before_publish(candidate)


def assess_backend(
    candidate: AppConfig, *, previous: AppConfig, issues: list[CapabilityIssue]
) -> LevelAssessment:
    """The support level of ``candidate``'s source (decision I-2)."""
    if _same_backend(previous, candidate):
        return level_check.assess(candidate, container.adapter, issues)
    return level_check.assess_with_new_adapter(candidate, issues)


def _require_published_store(previous: AppConfig, candidate: AppConfig) -> None:
    """A serving status in mirror mode needs a servable store (I-15).

    Something synchronised (``409 mirror_empty``), and no harvested source
    whose visibility check expired (``409 visibility_stale``: run a full
    synchronisation first, I-6).
    """
    from app.sync.projection import expired_generations

    generations = container.mirror_store.active_generations() if previous.mirror_mode else []
    if not generations:
        raise AppError(
            "mirror_empty",
            "Nothing is synchronised yet: switch to mirror mode unpublished, run or "
            "upload a source, then publish",
            status_code=409,
        )
    expired = expired_generations(candidate, generations)
    if expired:
        raise AppError(
            "visibility_stale",
            "The visibility of a harvested source was not checked in time: run a full "
            "synchronisation of it first",
            {"sources": [g.source_id for g in expired]},
            status_code=409,
        )


def _maintain_mirror() -> None:
    """Catch the store up with the configuration just applied (I-15)."""
    from app.sync.maintenance import maintain_live

    try:
        maintain_live()
    except Exception:  # the configuration is applied; the tick will retry
        logger.exception("mirror_maintenance_failed")


def apply_config(
    candidate: AppConfig,
    *,
    verify: Callable[..., list[CapabilityIssue]] | None = None,
    assess: Callable[..., LevelAssessment] | None = None,
    base: AppConfig | None = None,
    note: RevisionNote | None = None,
) -> list[CapabilityIssue]:
    """Validate, check and swap to ``candidate``; return the warnings.

    ``note`` says why, for the revision it writes (OPS-01): by default a
    configuration change.

    Raises :class:`AppError` (400, ``capability_check_failed``) with the
    blocking issues when the index cannot serve the configuration,
    (400, ``support_level_refused``) when the source's level forbids it,
    and (409, ``conflict``) when the live configuration changed since
    ``base`` (default: the live configuration when the call starts) —
    the index check runs outside the reload lock, and a suspension that
    lands meanwhile must not be undone.
    """
    previous = base if base is not None else container.config_manager.config
    if note is None or not note.from_server_file:
        candidate = bind_backend_credentials(previous, candidate)
    candidate = with_revision(previous, candidate)
    issues: list[CapabilityIssue] = []
    assessment: LevelAssessment | None = None
    if _needs_check(previous, candidate) and candidate.mirror_mode:
        # Nothing to ask an engine (I-15): the store must publish something.
        _require_published_store(previous, candidate)
    elif _needs_check(previous, candidate):
        # A source without its credentials (a restored backup holds none,
        # I-10) is named as such, never refused by the source itself.
        require_credentials(candidate)
        issues = (verify or verify_backend)(candidate, previous=previous)
        blocking = [i.message for i in issues if i.blocking]
        if blocking:
            raise AppError(
                "capability_check_failed",
                "The index cannot serve this configuration",
                {"issues": blocking},
                status_code=400,
            )
        assessment = (assess or assess_backend)(candidate, previous=previous, issues=issues)
        publication = level_check.enforce(candidate, assessment)
        if publication is not candidate.publication:
            candidate = candidate.model_copy(update={"publication": publication})
    container.reload(candidate, expected=previous, note=note)
    if assessment is not None:
        container.support_assessment = level_check.record(assessment)
    if candidate.mirror_mode:
        # What is visible from now on is served, or no longer (I-7).
        container.mirror_store.sync_serving(
            candidate.publication.status in SERVING_STATUSES,
            [c.id for c in candidate.publication.published_collections()],
        )
        _maintain_mirror()
    return [i for i in issues if not i.blocking]


def suspend(
    reason: str | None = None, *, base: AppConfig | None = None, key_id: str | None = None
) -> AppConfig:
    """Emergency unpublication (SEC-05): every public surface answers 503.

    Idempotent. The status to restore is kept in ``resume_status``;
    ``reason`` says why when Silene suspends on its own (level D). With
    ``base``, the suspension applies only if the live configuration is
    still ``base`` (``409 conflict`` otherwise).
    """
    live = base if base is not None else container.config_manager.config
    if live.publication.status == "suspended":
        return live
    resume_status: PublicationStatus = live.publication.status
    publication = live.publication.model_copy(
        update={
            "status": "suspended",
            "resume_status": resume_status,
            "suspension_reason": reason[:1000] if reason else None,
        }
    )
    apply_config(
        AppConfig.model_validate(_with_publication(live, publication)),
        base=live,
        note=RevisionNote(
            reason=f"suspend: {reason}"[:500] if reason else "suspend", key_id=key_id
        ),
    )
    return container.config_manager.config


def resume(*, key_id: str | None = None) -> tuple[AppConfig, list[CapabilityIssue]]:
    """Lift a suspension: restore the status in force before it."""
    live = container.config_manager.config
    pub = live.publication
    if pub.status != "suspended" or pub.resume_status is None:
        raise AppError(
            "conflict",
            "Publication is not suspended",
            {"status": pub.status},
            status_code=409,
        )
    publication = pub.model_copy(
        update={"status": pub.resume_status, "resume_status": None, "suspension_reason": None}
    )
    warnings = apply_config(
        AppConfig.model_validate(_with_publication(live, publication)),
        base=live,
        note=RevisionNote(reason="resume", key_id=key_id),
    )
    return container.config_manager.config, warnings


def reassess() -> LevelAssessment:
    """Measure the live source's level again; suspend a publication at D.

    The dashboard's "Check the source now" button and ``POST
    /admin/v1/support-level/check`` call it. The periodic control of
    MAP-05 needs the job executor of lot L3 (I-4): until then nothing
    calls it on a schedule. Only D suspends (decision I-2); an
    unreachable source raises and changes nothing, since an outage is not
    a reason to unpublish. The suspension applies to the configuration
    that was assessed: if it changed meanwhile, ``409 conflict``.
    """
    live = container.config_manager.config
    assessment = level_check.assess(live, container.adapter)
    container.support_assessment = level_check.record(assessment)
    if assessment.level == "D" and live.publication.status in SERVING_STATUSES:
        suspend(reason="Support level D: " + "; ".join(assessment.reasons), base=live)
    return assessment


def _with_publication(config: AppConfig, publication: PublicationConfig) -> dict[str, object]:
    payload = config.model_dump(mode="python")
    payload["publication"] = publication.model_dump(mode="python")
    return payload
