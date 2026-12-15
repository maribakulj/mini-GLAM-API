"""Usage, security and maintenance zones (spec V1 §13.1, lot L6-d).

Pure functions of :class:`~app.dashboard.readings.Readings`, as
:mod:`app.dashboard.zones`.
"""

from __future__ import annotations

from typing import Any

from app.dashboard.models import Indicator, Level
from app.dashboard.readings import Readings, UsageWindow
from app.dashboard.zones import DUE_SHARE, make, parse

# Share of server errors (5xx) in a day of public requests that is an
# incident rather than advice.
SERVER_ERROR_INCIDENT_SHARE = 0.05
# A last backup older than this is advice (I-34 bounds manual backups by
# count and space; their age is advice only).
BACKUP_ADVICE_DAYS = 30
_MB = 1024 * 1024

# ---------------------------------------------------------------------------
# Usage
# ---------------------------------------------------------------------------


def _window(w: UsageWindow) -> dict[str, Any]:
    return {"total": w.total, "status_429": w.status_429, "status_5xx": w.status_5xx}


def usage(r: Readings) -> list[Indicator]:
    if r.usage is None:
        return [
            make(name, "inconnu", "unreadable", None, {})
            for name in ("usage.requests", "usage.errors", "usage.latency", "usage.keys")
        ]
    day, week = r.usage.day, r.usage.week
    out = [
        make(
            "usage.requests",
            "ok",
            "counted",
            r.at,
            {"day": day.total, "week": week.total},
            "usage",
        )
    ]
    errors = {"day": _window(day), "week": _window(week)}
    flat = {
        "day_total": day.total,
        "day_429": day.status_429,
        "day_5xx": day.status_5xx,
        "week_429": week.status_429,
        "week_5xx": week.status_5xx,
    }
    value = {**errors, **flat}
    if day.total == 0:
        out.append(make("usage.errors", "ok", "no_traffic", r.at, value))
    elif day.status_5xx >= day.total * SERVER_ERROR_INCIDENT_SHARE:
        out.append(make("usage.errors", "incident", "server_errors", r.at, value, "usage"))
    elif day.status_5xx:
        out.append(make("usage.errors", "conseil", "some_server_errors", r.at, value, "usage"))
    elif day.status_429:
        out.append(make("usage.errors", "conseil", "rate_limited", r.at, value, "keys"))
    else:
        out.append(make("usage.errors", "ok", "none", r.at, value))
    if day.total == 0 or day.p50_ms is None or day.p95_ms is None:
        out.append(make("usage.latency", "inconnu", "no_traffic", None, {}))
    else:
        latency = {"p50_ms": day.p50_ms, "p95_ms": day.p95_ms}
        out.append(make("usage.latency", "ok", "measured", r.at, latency))
    if r.keys is None:
        out.append(make("usage.keys", "inconnu", "unreadable", None, {}))
    else:
        keys = {
            "partner": sum(n for role, n in r.keys.items() if role != "admin"),
            "admin": r.keys.get("admin", 0),
        }
        out.append(make("usage.keys", "ok", "counted", r.at, keys, "keys"))
    return out


# ---------------------------------------------------------------------------
# Security
# ---------------------------------------------------------------------------


def _https(r: Readings) -> Indicator:
    base = r.network.get("public_base_url")
    report = r.network.get("report") or {}
    if not base:
        return make("security.https", "inconnu", "not_declared", None, {}, "network")
    value: dict[str, Any] = {"public_base_url": base}
    serving_widely = r.config.publication.status in {"partners", "public"}
    if not str(base).startswith("https://"):
        level: Level = "incident" if serving_widely else "conseil"
        return make("security.https", level, "plain_http", r.at, value, "network")
    checked = str(report.get("checked_at") or "") or None
    if not report or checked is None:
        return make("security.https", "inconnu", "not_checked", None, value, "network")
    if report.get("ok"):
        return make("security.https", "ok", "verified", checked, value)
    reasons = {str(c.get("reason")) for c in report.get("checks") or [] if isinstance(c, dict)}
    if "tls_failed" in reasons:
        return make("security.https", "incident", "tls_failed", checked, value, "network")
    return make("security.https", "conseil", "not_verified", checked, value, "network")


def _access(r: Readings) -> Indicator:
    pub = r.config.publication
    value: dict[str, Any] = {"status": pub.status, "anonymous": list(pub.anonymous_capabilities)}
    if pub.status == "suspended":
        value["resume_status"] = pub.resume_status
    return make("security.access", "ok", pub.status, r.at, value)


def _policy(r: Readings) -> Indicator:
    visibility = r.config.publication.scope.visibility
    value = {"strategy": visibility.strategy}
    if visibility.strategy == "undeclared":
        return make("security.policy", "conseil", "undeclared", r.at, value, "setup")
    if r.config.mirror_mode:
        sources = r.mirror_sources
        if sources is None:
            return make("security.policy", "inconnu", "store_unreadable", None, value)
        served = [s for s in sources if s.records is not None]
        if not served:
            return make("security.policy", "inconnu", "nothing", None, value, "imports")
        if any(s.state in {"rebuilding", "resync_required", "reupload_required"} for s in served):
            return make("security.policy", "conseil", "outdated", r.at, value, "imports")
        return make("security.policy", "ok", "applied", r.at, value)
    record = r.assessment
    if record is None:
        return make("security.policy", "inconnu", "not_checked", None, value, "check_source")
    at = record.assessed_at.isoformat(timespec="seconds")
    if record.assessment.visibility == "passed":
        return make("security.policy", "ok", "validated", at, value)
    return make("security.policy", "incident", "proof_failed", at, value, "setup")


def _freshness(r: Readings) -> Indicator:
    if not r.config.mirror_mode:
        if r.backend is not None and r.backend.ok:
            return make("security.visibility", "ok", "live", r.backend.at, {})
        return make("security.visibility", "inconnu", "live_unchecked", None, {}, "config")
    sources = r.mirror_sources
    if sources is None:
        return make("security.visibility", "inconnu", "store_unreadable", None, {})
    checked = [s for s in sources if s.records is not None and s.visibility_deadline]
    if not checked:
        if not [s for s in sources if s.records is not None]:
            return make("security.visibility", "inconnu", "nothing", None, {}, "imports")
        return make("security.visibility", "ok", "not_harvested", r.at, {})
    limit = r.config.mirror.visibility_max_age_hours
    oldest = min(checked, key=lambda s: parse(s.visibility_checked_at) or r.now)
    value = {
        "checked_at": oldest.visibility_checked_at,
        "deadline": oldest.visibility_deadline,
        "limit_hours": limit,
    }
    at = oldest.visibility_checked_at or r.at
    if any(s.state == "visibility_stale" for s in checked):
        return make("security.visibility", "incident", "expired", r.at, value, "imports")
    deadline = parse(oldest.visibility_deadline)
    if deadline is not None and (deadline - r.now).total_seconds() <= limit * 3600 * (
        1 - DUE_SHARE
    ):
        if deadline <= r.now:
            return make("security.visibility", "incident", "expired", r.at, value, "imports")
        return make("security.visibility", "conseil", "due", at, value, "imports")
    return make("security.visibility", "ok", "fresh", at, value)


def _level_c(r: Readings) -> Indicator | None:
    """The expert acknowledgement of a level C source (decision I-2)."""
    from app.publication.level_check import fingerprint

    override = r.config.publication.level_override
    record = r.assessment
    is_c = record is not None and record.assessment.level == "C"
    if override is not None:
        acknowledged = override.acknowledged_at.isoformat(timespec="seconds")
        value: dict[str, Any] = {"reason": override.reason, "acknowledged_at": acknowledged}
        if (
            is_c
            and record is not None
            and override.source is not None
            and override.source != fingerprint(r.config, record.assessment)
        ):
            return make(
                "security.level_c", "incident", "renew", acknowledged, value, "check_source"
            )
        return make("security.level_c", "conseil", "acknowledged", acknowledged, value)
    if is_c and record is not None:
        at = record.assessed_at.isoformat(timespec="seconds")
        value = {"reasons": list(record.assessment.reasons)}
        return make("security.level_c", "conseil", "required", at, value, "acknowledge_level_c")
    return None


def security(r: Readings) -> list[Indicator]:
    out = [_https(r), _access(r), _policy(r), _freshness(r)]
    out.append(make("security.expiry", "inconnu", "not_measured", None, {}))
    level_c = _level_c(r)
    if level_c is not None:
        out.append(level_c)
    return out


# ---------------------------------------------------------------------------
# Maintenance
# ---------------------------------------------------------------------------


def _update(r: Readings) -> Indicator:
    if not r.release.get("enabled"):
        return make("maintenance.update", "inconnu", "disabled", None, {}, "release_check")
    payload = r.release.get("payload") or {}
    checked = payload.get("checked_at")
    value = {"current": payload.get("current_version") or r.version}
    if payload.get("latest_version") is None or not checked:
        return make("maintenance.update", "inconnu", "no_answer", checked, value, "release_check")
    value["latest"] = payload["latest_version"]
    if payload.get("update_available"):
        value["html_url"] = payload.get("html_url")
        return make("maintenance.update", "conseil", "available", checked, value, "release_notes")
    return make("maintenance.update", "ok", "current", checked, value)


def _backup(r: Readings) -> Indicator:
    if r.retention is None:
        return make("maintenance.backup", "inconnu", "unreadable", None, {}, "maintenance")
    latest = r.latest_backup
    if latest is None:
        return make("maintenance.backup", "incident", "none", r.at, {}, "maintenance")
    created = parse(str(latest.get("created_at") or ""))
    value: dict[str, Any] = {"name": latest.get("name"), "created_at": latest.get("created_at")}
    if created is None:
        return make("maintenance.backup", "inconnu", "unreadable", None, value, "maintenance")
    age = max(0, int((r.now - created).total_seconds() // 86400))
    value["age_days"] = age
    if age > BACKUP_ADVICE_DAYS:
        return make("maintenance.backup", "conseil", "old", r.at, value, "maintenance")
    return make("maintenance.backup", "ok", "recent", r.at, value)


def _megabytes(value: dict[str, Any]) -> dict[str, Any]:
    out = dict(value)
    for key, raw in value.items():
        if key.endswith("_bytes") and isinstance(raw, int):
            out[key[: -len("_bytes")] + "_mb"] = -(-raw // _MB)
    return out


def _retention(r: Readings) -> list[Indicator]:
    """The indicators of decision I-34, measured by the backups module (L6-c)."""
    if r.retention is None:
        return []
    out = []
    for raw in r.retention.get("indicators") or []:
        level = raw["level"]
        out.append(
            Indicator(
                id=raw["id"],
                level=level,
                message=f"{raw['id']}.{level}",
                measured_at=raw.get("measured_at"),
                value=_megabytes(dict(raw.get("value") or {})),
                action="maintenance" if raw.get("action") else None,
            )
        )
    return out


def _restore(r: Readings) -> list[Indicator]:
    pending = (r.restore or {}).get("pending")
    if not pending:
        return []
    at = str(pending.get("prepared_at") or "") or r.at
    value = {"archive": pending.get("archive"), "prepared_at": pending.get("prepared_at")}
    return [make("restore.pending", "conseil", "prepared", at, value, "maintenance")]


def _diagnostic(r: Readings) -> Indicator:
    check = r.selfcheck
    if check is None:
        return make("maintenance.diagnostic", "inconnu", "not_run", None, {})
    if check.ok:
        return make("maintenance.diagnostic", "ok", "passed", check.at, {})
    return make("maintenance.diagnostic", "incident", "failed", check.at, {"problem": check.detail})


def maintenance(r: Readings) -> list[Indicator]:
    out = [make("maintenance.version", "ok", "installed", r.at, {"version": r.version})]
    out.append(_update(r))
    out.append(_backup(r))
    out.extend(_retention(r))
    out.extend(_restore(r))
    out.append(_diagnostic(r))
    return out
