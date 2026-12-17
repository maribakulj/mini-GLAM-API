"""Publication, source, collections and synchronisation zones (spec V1 §13.1, L6-d).

Pure functions of :class:`~app.dashboard.readings.Readings`: no I/O, so
every state is built and rendered by the tests. Each indicator's
message is ``<indicator id>.<state>``; its level follows from what was
measured, and a check that did not run is ``inconnu``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.dashboard.models import Indicator, Level
from app.dashboard.readings import MirrorSource, Readings, Run

# Store states that stop the whole publication (I-15): it answers 503.
_NOT_SERVING = {"rebuilding", "resync_required", "reupload_required", "visibility_stale"}
# Share of ``mirror.visibility_max_age_hours`` after which a source is due.
DUE_SHARE = 0.75


def make(
    indicator_id: str,
    level: Level,
    state: str,
    measured_at: str | None,
    value: dict[str, Any] | None = None,
    action: str | None = None,
) -> Indicator:
    return Indicator(
        id=indicator_id,
        level=level,
        message=f"{indicator_id}.{state}",
        measured_at=measured_at,
        value=value or {},
        action=action,
    )


def parse(moment: str | None) -> datetime | None:
    if not moment:
        return None
    try:
        parsed = datetime.fromisoformat(moment.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _latest(moments: list[str | None]) -> str | None:
    dated = [m for m in moments if parse(m) is not None]
    return max(dated, key=lambda m: parse(m) or datetime.min) if dated else None


def _oldest(moments: list[str | None]) -> str | None:
    dated = [m for m in moments if parse(m) is not None]
    return min(dated, key=lambda m: parse(m) or datetime.max) if dated else None


# ---------------------------------------------------------------------------
# Publication
# ---------------------------------------------------------------------------


def _store_problem(r: Readings) -> bool:
    if r.mirror_sources is None:
        return True
    served = [s for s in r.mirror_sources if s.records is not None]
    return not served or any(s.state in _NOT_SERVING for s in served)


def publication(r: Readings) -> list[Indicator]:
    pub = r.config.publication
    value: dict[str, Any] = {
        "status": pub.status,
        "revision": pub.revision,
        "public_base_url": r.network.get("public_base_url"),
    }
    if pub.status == "unpublished":
        return [make("publication.status", "conseil", "not_published", r.at, value, "setup")]
    if pub.status == "suspended":
        value.update(resume_status=pub.resume_status, reason=pub.suspension_reason)
        if pub.suspension_reason:
            return [make("publication.status", "incident", "suspended_by_silene", r.at, value)]
        return [make("publication.status", "conseil", "suspended", r.at, value)]
    if r.config.mirror_mode:
        if _store_problem(r):
            return [make("publication.status", "incident", "error_store", r.at, value, "imports")]
    elif r.backend is None or not r.backend.ok:
        return [make("publication.status", "incident", "error_source", r.at, value, "config")]
    state = r.network.get("state")
    report = r.network.get("report") or {}
    if state == "external_verified":
        checked = str(report.get("checked_at") or "") or None
        if checked:
            return [make("publication.status", "ok", "external_verified", checked, value)]
    if state in {"local_only", "external_verified"}:
        return [make("publication.status", "conseil", "local_unverified", r.at, value, "network")]
    return [make("publication.status", "ok", "local", r.at, value)]


# ---------------------------------------------------------------------------
# Source
# ---------------------------------------------------------------------------


def _connection(r: Readings) -> Indicator:
    interface = r.config.backend.type
    if not r.config.mirror_mode:
        value: dict[str, Any] = {"interface": interface, "last_success": r.last_backend_success}
        if r.backend is not None and r.backend.ok:
            return make("source.connection", "ok", "answering", r.backend.at, value)
        at = r.backend.at if r.backend is not None else None
        if at is None:
            return make("source.connection", "inconnu", "not_checked", None, value, "config")
        if r.backend is not None and r.backend.detail == "internal_not_confirmed":
            # Refused by its declared perimeter (I-60): one confirmation away.
            return make(
                "source.connection",
                "incident",
                "internal_not_confirmed",
                at,
                value,
                "confirm_internal",
            )
        state = "not_answering" if r.last_backend_success else "never_answered"
        return make("source.connection", "incident", state, at, value, "config")
    if r.mirror_sources is None:
        return make("source.connection", "inconnu", "store_unreadable", None, {})
    if not r.mirror_sources:
        return make("source.connection", "inconnu", "no_source", None, {}, "setup")
    kinds = sorted({s.kind for s in r.mirror_sources if s.kind})
    successes = [s.last_success.ended_at for s in r.mirror_sources if s.last_success]
    last = _latest(successes)
    value = {"interface": ", ".join(kinds) or interface, "last_success": last}
    failed = [s for s in r.mirror_sources if s.last_finished and s.last_finished.state == "failed"]
    if failed:
        at = _latest([s.last_finished.ended_at for s in failed if s.last_finished]) or r.at
        return make("source.connection", "incident", "last_failed", at, value, "imports")
    if last is None:
        return make("source.connection", "inconnu", "never", None, value, "imports")
    return make("source.connection", "ok", "last_success", last, value)


def _level(r: Readings) -> Indicator:
    record = r.assessment
    if record is None:
        if r.config.mirror_mode:
            return make("source.level", "inconnu", "not_checked_mirror", None, {})
        return make("source.level", "inconnu", "not_checked", None, {}, "check_source")
    a = record.assessment
    at = record.assessed_at.isoformat(timespec="seconds")
    value = {
        "level": a.level,
        "product": a.product,
        "version": a.version,
        "reasons": list(a.reasons),
        "notes": list(a.notes),
    }
    if a.level == "A":
        return make("source.level", "ok", "level_a", at, value)
    if a.level == "B":
        return make("source.level", "ok", "level_b", at, value)
    if a.level == "C":
        if r.config.publication.level_override is not None:
            return make("source.level", "conseil", "level_c_acknowledged", at, value)
        return make("source.level", "conseil", "level_c", at, value, "acknowledge_level_c")
    return make("source.level", "incident", "level_d", at, value, "check_source")


def _schema(r: Readings) -> Indicator:
    record = r.assessment
    if record is None:
        action = None if r.config.mirror_mode else "check_source"
        return make("source.schema", "inconnu", "not_checked", None, {}, action)
    at = record.assessed_at.isoformat(timespec="seconds")
    alerts = list(record.assessment.schema_alerts)
    if alerts:
        return make("source.schema", "incident", "alert", at, {"alerts": alerts}, "check_source")
    return make("source.schema", "ok", "none", at, {})


def _credentials(r: Readings) -> Indicator:
    if r.credentials_missing:
        value = {"missing": [m.get("field") for m in r.credentials_missing]}
        return make("source.credentials", "incident", "missing", r.at, value, "credentials")
    if r.config.backend.auth.mode == "none":
        return make("source.credentials", "ok", "not_needed", r.at, {})
    return make("source.credentials", "ok", "present", r.at, {})


def source(r: Readings) -> list[Indicator]:
    return [_connection(r), _level(r), _schema(r), _credentials(r)]


# ---------------------------------------------------------------------------
# Collections
# ---------------------------------------------------------------------------


def collections(r: Readings) -> list[Indicator]:
    scope = r.config.publication.scope.collections
    declared = {"collections": [c.label for c in scope], "estimated": None}
    out: list[Indicator] = []
    if not r.config.mirror_mode:
        out.append(make("collections.published", "inconnu", "direct", None, declared))
        out.append(make("collections.exclusions", "inconnu", "direct", None, {}))
    elif r.mirror_sources is None:
        out.append(make("collections.published", "inconnu", "store_unreadable", None, declared))
        out.append(make("collections.exclusions", "inconnu", "store_unreadable", None, {}))
    else:
        served = [s for s in r.mirror_sources if s.records is not None]
        if not served:
            out.append(
                make("collections.published", "inconnu", "nothing", None, declared, "imports")
            )
        else:
            value = {**declared, "records": sum(s.records or 0 for s in served)}
            value["sources"] = len(served)
            at = _latest([s.activated_at for s in served]) or r.at
            out.append(make("collections.published", "ok", "counted", at, value))
        out.append(_exclusions(r.mirror_sources))
    out.append(_revision(r))
    return out


def _exclusions(sources: tuple[MirrorSource, ...]) -> Indicator:
    runs: list[Run] = [s.last_success for s in sources if s.last_success is not None]
    if not runs:
        return make("collections.exclusions", "inconnu", "not_measured", None, {}, "imports")
    value = {
        "read": sum(run.counters.get("read", 0) for run in runs),
        "excluded": sum(run.counters.get("excluded", 0) for run in runs),
        "invalid": sum(run.counters.get("invalid", 0) for run in runs),
    }
    at = _latest([run.ended_at for run in runs])
    if at is None:
        return make("collections.exclusions", "inconnu", "not_measured", None, value, "imports")
    if value["invalid"]:
        return make("collections.exclusions", "conseil", "invalid", at, value, "imports")
    return make("collections.exclusions", "ok", "measured", at, value)


def _revision(r: Readings) -> Indicator:
    if r.revision is None:
        return make("collections.revision", "inconnu", "unreadable", None, {}, "history")
    value = {
        "config_revision": r.revision.number,
        "created_at": r.revision.created_at,
        "publication_revision": r.config.publication.revision,
    }
    if r.seed_changed:
        return make("collections.revision", "conseil", "seed_changed", r.at, value, "history")
    return make("collections.revision", "ok", "active", r.at, value)


# ---------------------------------------------------------------------------
# Synchronisation
# ---------------------------------------------------------------------------


def sync(r: Readings) -> list[Indicator]:
    if not r.config.mirror_mode:
        return [make("sync.mode", "ok", "direct", r.at, {"mode": "direct"})]
    sources = r.mirror_sources
    out = [make("sync.mode", "ok", "mirror", r.at, {"mode": "mirror"})]
    if sources is None:
        for name in ("sync.last_success", "sync.delay", "sync.progress", "sync.errors"):
            out.append(make(name, "inconnu", "store_unreadable", None, {}))
        return out
    out.append(_last_success(r, sources))
    out.append(_delay(r, sources))
    out.append(_progress(r))
    out.append(_errors(sources))
    return out


def _last_success(r: Readings, sources: tuple[MirrorSource, ...]) -> Indicator:
    if not sources:
        return make("sync.last_success", "inconnu", "no_source", None, {}, "setup")
    successes = [s.last_success.ended_at for s in sources if s.last_success]
    value = {"last_success": _latest(successes), "sources": len(sources)}
    never = [s.source_id for s in sources if s.last_success is None]
    if never:
        value["never"] = len(never)
        return make("sync.last_success", "inconnu", "never", None, value, "imports")
    for state in ("resync_required", "reupload_required"):
        if any(s.state == state for s in sources):
            return make("sync.last_success", "conseil", state, r.at, value, "imports")
    oldest = _oldest(successes) or r.at
    return make("sync.last_success", "ok", "done", oldest, value)


def _delay(r: Readings, sources: tuple[MirrorSource, ...]) -> Indicator:
    limit = r.config.mirror.visibility_max_age_hours
    harvested = [s for s in sources if s.harvested]
    if not harvested:
        return make("sync.delay", "ok", "not_harvested", r.at, {"limit_hours": limit})
    if any(s.last_success is None for s in harvested):
        return make("sync.delay", "inconnu", "never", None, {"limit_hours": limit}, "imports")
    ages = []
    for s in harvested:
        ended = parse(s.last_success.ended_at if s.last_success else None)
        if ended is None:
            return make("sync.delay", "inconnu", "never", None, {"limit_hours": limit}, "imports")
        ages.append((r.now - ended).total_seconds() / 3600)
    value = {"age_hours": int(max(ages)), "limit_hours": limit}
    if max(ages) >= limit:
        return make("sync.delay", "incident", "late", r.at, value, "imports")
    if max(ages) >= limit * DUE_SHARE:
        return make("sync.delay", "conseil", "due", r.at, value, "imports")
    return make("sync.delay", "ok", "on_time", r.at, value)


def _progress(r: Readings) -> Indicator:
    jobs = [
        {"source_id": j.source_id, "state": j.state, "read": j.counters.get("read", 0)}
        for j in r.sync_jobs
    ]
    value: dict[str, Any] = {"jobs": jobs, "count": len(jobs)}
    if not jobs:
        return make("sync.progress", "ok", "idle", r.at, value)
    if any(j.state == "paused" for j in r.sync_jobs):
        return make("sync.progress", "conseil", "paused", r.at, value, "imports")
    if any(j.state == "ready" for j in r.sync_jobs):
        return make("sync.progress", "conseil", "ready", r.at, value, "imports")
    return make("sync.progress", "ok", "running", r.at, value)


def _errors(sources: tuple[MirrorSource, ...]) -> Indicator:
    finished = [s for s in sources if s.last_finished is not None]
    if not finished:
        return make("sync.errors", "inconnu", "never", None, {}, "imports")
    at = _latest([s.last_finished.ended_at for s in finished if s.last_finished])
    failed = [
        {"source_id": s.source_id, "error_code": s.last_finished.error_code}
        for s in finished
        if s.last_finished and s.last_finished.state == "failed"
    ]
    if at is None:
        return make("sync.errors", "inconnu", "never", None, {}, "imports")
    if failed:
        value = {"failed": failed, "count": len(failed)}
        return make("sync.errors", "incident", "failed", at, value, "imports")
    partial = [s.source_id for s in finished if s.last_finished and s.last_finished.partial]
    if partial:
        return make("sync.errors", "conseil", "partial", at, {"count": len(partial)}, "imports")
    return make("sync.errors", "ok", "none", at, {})
