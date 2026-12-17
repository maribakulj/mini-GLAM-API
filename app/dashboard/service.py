"""The dashboard service: the page and ``GET /admin/v1/dashboard`` (lot L6-d).

:func:`build` turns measurements into the seven zones of spec V1 §13.1;
:func:`current` measures now and builds. The expert acknowledgement of a
level C source (decision I-2), deferred from L2, is done here too, for
the Security zone and the admin API alike: it goes through
:func:`app.publication.service.apply_config` like any change.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pydantic import ValidationError

from app.config.models import AppConfig
from app.config.revisions import RevisionNote
from app.dashboard import zones, zones_ops
from app.dashboard.models import Dashboard, Zone
from app.dashboard.readings import Readings, collect
from app.errors import AppError
from app.publication.models import SERVING_STATUSES, LevelOverride

ACK_REASON = "acknowledge level C"
CONFIRM_INTERNAL_REASON = "confirm the source is the institution's internal server"
WITHDRAW_REASON = "withdraw the level C acknowledgement"


def build(readings: Readings) -> Dashboard:
    """The seven zones, from what was measured (pure)."""
    r = readings
    built = (
        Zone("publication", tuple(zones.publication(r))),
        Zone("source", tuple(zones.source(r))),
        Zone("collections", tuple(zones.collections(r))),
        Zone("sync", tuple(zones.sync(r))),
        Zone("usage", tuple(zones_ops.usage(r))),
        Zone("security", tuple(zones_ops.security(r))),
        Zone("maintenance", tuple(zones_ops.maintenance(r))),
    )
    return Dashboard(generated_at=r.at, zones=built, context=_context(r))


def _context(r: Readings) -> dict[str, Any]:
    """What the page draws beside the indicators: its forms."""
    pub = r.config.publication
    record = r.assessment
    level_c_form = (
        not r.config.mirror_mode
        and record is not None
        and record.assessment.level == "C"
        and pub.level_override is None
    )
    return {
        "status": pub.status,
        "resume_status": pub.resume_status,
        "serving": pub.status in SERVING_STATUSES,
        "mirror_mode": r.config.mirror_mode,
        "can_check_source": not r.config.mirror_mode,
        "level_c_form": level_c_form,
        "level_c_reasons": list(record.assessment.reasons) if level_c_form and record else [],
        "level_override": pub.level_override is not None,
        "confirm_internal": (
            not r.config.mirror_mode
            and r.backend is not None
            and r.backend.detail == "internal_not_confirmed"
        ),
        "release_check": bool(r.release.get("enabled")),
        "html_url": (r.release.get("payload") or {}).get("html_url"),
        "paths": dict(r.paths),
    }


def current() -> Dashboard:
    """Measure now, then build."""
    return build(collect())


# ---------------------------------------------------------------------------
# Level C acknowledgement (decision I-2; screen deferred from L2)
# ---------------------------------------------------------------------------


def acknowledge_level_c(reason: str, *, key_id: str | None = None) -> AppConfig:
    """Record the expert acknowledgement of the level C measured on the source.

    Refused (``409 level_c_not_measured``) unless the last check of the
    source measured level C: an acknowledgement is given knowing the
    reasons it covers. The server stamps it with the source and those
    reasons when it is published (:func:`app.publication.level_check.enforce`);
    it never covers visibility, which is level D.
    """
    from app.dependencies import container

    record = container.support_assessment
    if record is None or record.assessment.level != "C":
        raise AppError(
            "level_c_not_measured",
            "The last check of the source did not measure level C: check the source, "
            "then acknowledge the reasons it gives",
            {"level": record.assessment.level if record is not None else None},
            status_code=409,
        )
    live = container.config_manager.config
    try:
        override = LevelOverride(
            reason=reason.strip(), acknowledged_at=datetime.now(timezone.utc).replace(microsecond=0)
        )
    except ValidationError:
        raise AppError(
            "invalid_parameter",
            "Give the reason for publishing this source anyway (10 to 1000 characters)",
            {"field": "reason"},
            status_code=400,
        ) from None
    _apply_override(live, override, RevisionNote(reason=ACK_REASON, key_id=key_id))
    return container.config_manager.config


def withdraw_level_c(*, key_id: str | None = None) -> AppConfig:
    """Withdraw the acknowledgement; refused while it is what lets the source serve."""
    from app.dependencies import container

    live = container.config_manager.config
    if live.publication.level_override is None:
        raise AppError(
            "conflict", "There is no level C acknowledgement to withdraw", status_code=409
        )
    _apply_override(live, None, RevisionNote(reason=WITHDRAW_REASON, key_id=key_id))
    return container.config_manager.config


def _apply_override(live: AppConfig, override: LevelOverride | None, note: RevisionNote) -> None:
    from app.publication import service as publication_service

    payload = live.model_dump(mode="python")
    payload["publication"]["level_override"] = (
        override.model_dump(mode="python") if override is not None else None
    )
    publication_service.apply_config(AppConfig.model_validate(payload), base=live, note=note)


# ---------------------------------------------------------------------------
# The source's declared perimeter (decision I-60)
# ---------------------------------------------------------------------------


def confirm_internal(*, key_id: str | None = None) -> AppConfig:
    """Record that the source's qualified name is the institution's server.

    A new revision with ``backend.address_scope: internal``, through
    :func:`app.publication.service.apply_config` like any change. Its
    name is resolved first, nothing sent: a reserved address or a public
    answer is refused (``400 invalid_parameter``, with why).
    """
    from app.dependencies import container
    from app.network.egress import perimeter_error, preflight
    from app.publication import service as publication_service

    live = container.config_manager.config
    if live.mirror_mode:
        raise AppError(
            "conflict",
            "Silene reads its own store: there is no source address to confirm",
            status_code=409,
        )
    verdict = preflight(live.backend.url, "internal")
    if verdict != "ok":
        raise perimeter_error(verdict, live.backend.url, "internal", field="backend.url")
    payload = live.model_dump(mode="python")
    payload["backend"]["address_scope"] = "internal"
    publication_service.apply_config(
        AppConfig.model_validate(payload),
        base=live,
        note=RevisionNote(reason=CONFIRM_INTERNAL_REASON, key_id=key_id),
    )
    return container.config_manager.config
