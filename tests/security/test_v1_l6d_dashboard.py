"""Lot L6-d: the dashboard of spec V1 §13.1, in seven zones.

* every indicator is ``ok``, ``conseil``, ``incident`` or ``inconnu``,
  with the date of its measurement; ``ok`` needs a dated check (no
  constant "running"), and what was not measured is ``inconnu``;
* a measurement that is missing or failing (silent engine, version check
  off, no backup, no synchronisation) is never ``ok``;
* no count of private records is deduced; incident and advice differ;
* the page renders every state of every indicator, in French and in
  English, through ``t()``; ``GET /admin/v1/dashboard`` serves the same;
* the expert acknowledgement of a level C source (deferred from L2) is
  in the Security zone, and in the admin API.
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config.models import AppConfig
from app.connectors.levels import LevelAssessment
from app.dashboard import readings as readings_module, service
from app.dashboard.messages import EN as DASHBOARD_EN, FR as DASHBOARD_FR
from app.dashboard.models import ZONES, Dashboard, Indicator, Zone
from app.dashboard.readings import (
    Check,
    Job,
    MirrorSource,
    Readings,
    Revision,
    Run,
    Usage,
    UsageWindow,
)
from app.dependencies import container
from app.i18n import EN, FR
from app.publication.level_check import AssessmentRecord
from tests._publication import published

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)


def ago(**delta: float) -> str:
    return (NOW - timedelta(**delta)).isoformat(timespec="seconds")


AT = ago()

# ---------------------------------------------------------------------------
# Configurations and readings
# ---------------------------------------------------------------------------

FRESH = AppConfig()
PUBLIC = published()
SUSPENDED = published(status="suspended", resume_status="public")
BY_SILENE = published(
    status="suspended", resume_status="private", suspension_reason="Support level D: refused"
)
PRIVATE = published(status="private")
PARTNERS = published(status="partners")
MIRROR = published({"backend": {"type": "mirror"}})
MIRROR_FRESH = AppConfig.model_validate({"backend": {"type": "mirror"}})
WITH_PASSWORD = published(
    {"backend": {"auth": {"mode": "basic", "username": "silene", "password": "secret-pw"}}}
)
ACKNOWLEDGED = published(
    level_override={"reason": "Tested on our own copy first", "acknowledged_at": AT}
)
ACK_STAMPED = published(
    level_override={
        "reason": "Tested on our own copy first",
        "acknowledged_at": AT,
        "source": "0123456789abcdef",
    }
)


def record(level: str, *, alerts: tuple[str, ...] = (), proof: str = "passed") -> AssessmentRecord:
    reasons = {
        "A": ("Omeka S 4.1.1 is in tested line 4.1",),
        "B": ("Elasticsearch is a generic search engine",),
        "C": ("Elasticsearch 6.8.23 is outside every supported range",),
        "D": ("no visibility proof: declare how Silene knows a record is public",),
    }[level]
    assessment = LevelAssessment(
        level,  # type: ignore[arg-type]
        reasons,
        product="elasticsearch",
        version="8.15.3",
        schema_alerts=alerts,
        visibility=proof,  # type: ignore[arg-type]
    )
    return AssessmentRecord(assessment, NOW - timedelta(minutes=5))


def window(total: int = 0, s429: int = 0, s5xx: int = 0) -> UsageWindow:
    p50, p95 = (12, 140) if total else (None, None)
    return UsageWindow(total, s429, s5xx, p50, p95)


def run(state: str = "activated", ended: str | None = None, **counters: int) -> Run:
    return Run(
        job_id=1,
        state=state,
        ended_at=ended or ago(hours=2),
        error_code="unreachable" if state == "failed" else None,
        partial=bool(counters.pop("partial", 0)),
        counters={"read": 10, "accepted": 8, "excluded": 2, **counters},
    )


def src(
    *,
    harvested: bool = True,
    records: int | None = 8,
    state: str | None = "serving",
    success: Run | None = None,
    finished: Run | None = None,
    checked: str | None = None,
    deadline: str | None = None,
) -> MirrorSource:
    success = success if success is not None else run()
    if harvested and checked is None:
        checked, deadline = ago(hours=2), ago(hours=-22)
    return MirrorSource(
        source_id="source-1",
        kind="omeka_s" if harvested else "csv_file",
        label="Site",
        harvested=harvested,
        records=records,
        activated_at=ago(hours=2) if records is not None else None,
        state=state,
        visibility_checked_at=checked,
        visibility_deadline=deadline,
        last_success=success,
        last_finished=finished or success,
    )


def retention(free: int | None = 10 * 2**30, *, many: bool = False) -> dict[str, Any]:
    from app.maintenance.backups import Indicator as BackupIndicator

    count = 12 if many else 1
    largest, needed = 5 * 2**20, 50 * 2**20
    rows = [
        BackupIndicator(
            "backups.manual_count",
            "conseil" if many else "ok",
            AT,
            {"count": count, "total_bytes": count * largest},
            "download_then_delete_oldest" if many else None,
        ),
        BackupIndicator(
            "backups.free_space",
            "inconnu" if free is None else ("conseil" if free < largest else "ok"),
            AT,
            {"free_bytes": free, "largest_backup_bytes": largest},
        ),
        BackupIndicator(
            "backups.pre_migration_space",
            "inconnu" if free is None else ("incident" if free < needed else "ok"),
            AT,
            {"free_bytes": free, "required_bytes": needed},
        ),
    ]
    return {"indicators": [r.as_dict() for r in rows]}


LATEST = {"name": "manual-20261215-110000.silene-backup", "created_at": ago(hours=1)}
VERIFIED = {
    "state": "external_verified",
    "public_base_url": "https://collections.example.org",
    "report": {"checked_at": ago(minutes=30), "ok": True, "checks": []},
}


def readings(config: AppConfig = FRESH, **fields: Any) -> Readings:
    """A dashboard's measurements; by default everything measured and fine."""
    base: dict[str, Any] = {
        "now": NOW,
        "config": config,
        "version": "2.0.0",
        "revision": Revision(3, ago(days=1), "change"),
        "network": {"state": "not_declared", "public_base_url": None, "report": None},
        "usage": Usage(window(100, 0, 0), window(700, 0, 0)),
        "keys": {"admin": 1, "public": 2},
        "retention": retention(),
        "latest_backup": LATEST,
        "restore": {"pending": None, "failed": None},
        "release": {"enabled": False},
        "selfcheck": Check(AT, True),
        "paths": {"home": "/var/lib/silene", "config": "/var/lib/silene/config"},
    }
    if config.mirror_mode:
        base["mirror_sources"] = (src(),)
    else:
        base["backend"] = Check(AT, True)
        base["last_backend_success"] = AT
    base.update(fields)
    return Readings(**base)


def _release(latest: str | None, available: bool | None) -> dict[str, Any]:
    payload = {
        "current_version": "2.0.0",
        "latest_version": latest,
        "update_available": available,
        "html_url": "https://github.com/example/silene/releases/tag/v9.9.9",
        "checked_at": AT,
    }
    return {"enabled": True, "payload": payload}


def _tls(reason: str) -> dict[str, Any]:
    report = {
        "checked_at": AT,
        "ok": False,
        "checks": [{"name": "reach", "status": "failed", "reason": reason}],
    }
    return {**VERIFIED, "state": "local_only", "report": report}


# Every state of every indicator: the coverage test checks that the
# scenarios reach each message of the catalogue, and only those.
SCENARIOS: dict[str, Readings] = {
    "fresh": readings(),
    "fresh-never-checked": readings(backend=None, last_backend_success=None),
    "public-local": readings(PUBLIC, assessment=record("B")),
    "public-external": readings(PUBLIC, network=VERIFIED, assessment=record("A")),
    "public-unverified": readings(
        PUBLIC,
        network={**VERIFIED, "state": "local_only", "report": None},
        assessment=record("C", alerts=("field 'title' is missing",)),
    ),
    "public-tls-failed": readings(PUBLIC, network=_tls("tls_failed")),
    "public-unreachable": readings(PUBLIC, network=_tls("unreachable")),
    "plain-http": readings(
        PARTNERS, network={**VERIFIED, "public_base_url": "http://collections.example.org"}
    ),
    "private": readings(PRIVATE),
    "silent-engine": readings(
        PUBLIC, backend=Check(AT, False, "unavailable"), last_backend_success=ago(hours=3)
    ),
    "silent-engine-never": readings(
        PUBLIC, backend=Check(AT, False, "unavailable"), last_backend_success=None
    ),
    # Decision I-60 (lot L8-p): a qualified name that leads to the internal
    # network without confirmation; the page proposes to confirm it.
    "engine-not-confirmed": readings(
        PUBLIC, backend=Check(AT, False, "internal_not_confirmed"), last_backend_success=None
    ),
    "suspended": readings(SUSPENDED, assessment=record("D", proof="absent")),
    "suspended-by-silene": readings(BY_SILENE),
    "level-c": readings(FRESH, assessment=record("C")),
    "level-c-acknowledged": readings(ACKNOWLEDGED, assessment=record("C")),
    "level-c-renew": readings(ACK_STAMPED, assessment=record("C")),
    "credentials": readings(
        WITH_PASSWORD,
        credentials_missing=[{"source": "backend", "field": "password", "reason": "file_missing"}],
    ),
    "credentials-present": readings(WITH_PASSWORD),
    "seed-changed": readings(seed_changed=True, revision=None),
    "seed-changed-revision": readings(seed_changed=True),
    "no-usage": readings(usage=None, keys=None),
    "no-traffic": readings(usage=Usage(window(), window())),
    "server-errors": readings(usage=Usage(window(100, 0, 10), window(700, 0, 10))),
    "some-server-errors": readings(usage=Usage(window(100, 3, 1), window(700, 3, 1))),
    "rate-limited": readings(usage=Usage(window(100, 7, 0), window(700, 9, 0))),
    "no-backup": readings(latest_backup=None, release=_release(None, None)),
    "old-backup": readings(
        latest_backup={**LATEST, "created_at": ago(days=45)},
        retention=retention(3 * 2**20, many=True),
        release=_release("9.9.9", True),
        restore={
            "pending": {"archive": "manual-a.silene-backup", "prepared_at": AT},
            "failed": None,
        },
    ),
    "maintained": readings(release=_release("2.0.0", False)),
    "tight-disk": readings(retention=retention(20 * 2**20), release=_release("2.0.0", False)),
    "unreadable-disk": readings(
        retention=retention(None), selfcheck=Check(AT, False, "fts5_missing")
    ),
    "unreadable-backups": readings(retention=None, latest_backup=None, selfcheck=None),
    "undated-backup": readings(latest_backup={"name": "manual-x.silene-backup"}),
    "abandoned-restore": readings(
        retention={
            "indicators": [
                *retention()["indicators"],
                {
                    "id": "restore.abandoned",
                    "level": "incident",
                    "measured_at": AT,
                    "value": {"archive": "manual-a.silene-backup", "error": "disk full"},
                    "action": "read_the_error_then_acknowledge",
                },
            ]
        }
    ),
    # Mirror mode
    "mirror-fresh": readings(MIRROR_FRESH, mirror_sources=()),
    "mirror-unreadable": readings(MIRROR, mirror_sources=None),
    "mirror-serving": readings(MIRROR),
    "mirror-files": readings(
        MIRROR,
        mirror_sources=(src(harvested=False),),
        sync_jobs=(Job(2, "source-1", "running", False),),
    ),
    "mirror-never": readings(
        MIRROR,
        mirror_sources=(
            replace(src(records=None, state=None), last_success=None, last_finished=None),
        ),
    ),
    "mirror-failed": readings(
        MIRROR,
        mirror_sources=(src(finished=run("failed", ago(minutes=10))),),
        sync_jobs=(Job(3, "source-1", "paused", True),),
    ),
    "mirror-partial": readings(
        MIRROR,
        mirror_sources=(src(success=run(invalid=2, partial=1), state="resync_required"),),
        sync_jobs=(Job(4, "source-1", "ready", False),),
    ),
    "mirror-reupload": readings(
        MIRROR, mirror_sources=(src(harvested=False, state="reupload_required"),)
    ),
    "mirror-late": readings(
        MIRROR,
        mirror_sources=(
            src(
                success=run(ended=ago(hours=30)),
                state="visibility_stale",
                checked=ago(hours=30),
                deadline=ago(hours=6),
            ),
        ),
    ),
    "mirror-due": readings(
        MIRROR,
        mirror_sources=(
            src(success=run(ended=ago(hours=20)), checked=ago(hours=20), deadline=ago(hours=-4)),
        ),
    ),
}


def _built(name: str) -> Dashboard:
    return service.build(SCENARIOS[name])


def _ind(name: str, indicator_id: str) -> Indicator:
    found = _built(name).indicator(indicator_id)
    assert found is not None, (name, indicator_id)
    return found


# ---------------------------------------------------------------------------
# The rules of an indicator
# ---------------------------------------------------------------------------


def test_ok_needs_a_dated_check() -> None:
    with pytest.raises(ValueError, match="without a dated measurement"):
        Indicator("sync.mode", "ok", "sync.mode.direct", None)
    for level in ("conseil", "incident"):
        with pytest.raises(ValueError, match="without a dated measurement"):
            Indicator("sync.mode", level, "sync.mode.direct", "")  # type: ignore[arg-type]
    assert Indicator("sync.mode", "inconnu", "sync.mode.direct", None).level == "inconnu"


def test_an_indicator_says_its_own_message_and_known_actions() -> None:
    with pytest.raises(ValueError, match="of another indicator"):
        Indicator("sync.mode", "inconnu", "usage.keys.counted", None)
    with pytest.raises(ValueError, match="unknown action"):
        Indicator("sync.mode", "inconnu", "sync.mode.direct", None, action="reboot")
    with pytest.raises(ValueError, match="unknown level"):
        Indicator("sync.mode", "green", "sync.mode.direct", AT)  # type: ignore[arg-type]


def test_the_dashboard_has_the_seven_zones_in_order() -> None:
    assert ZONES == (
        "publication",
        "source",
        "collections",
        "sync",
        "usage",
        "security",
        "maintenance",
    )
    with pytest.raises(ValueError, match="seven zones"):
        Dashboard(AT, (Zone("publication", ()),))
    for name in SCENARIOS:
        assert tuple(z.id for z in _built(name).zones) == ZONES


def test_a_zone_is_as_bad_as_its_worst_indicator() -> None:
    ok = Indicator("sync.mode", "ok", "sync.mode.direct", AT)
    unknown = Indicator("sync.delay", "inconnu", "sync.delay.never", None)
    advice = Indicator("sync.progress", "conseil", "sync.progress.paused", AT)
    incident = Indicator("sync.errors", "incident", "sync.errors.failed", AT)
    assert Zone("sync", (ok,)).level == "ok"
    assert Zone("sync", (ok, unknown)).level == "inconnu"
    assert Zone("sync", (ok, unknown, advice)).level == "conseil"
    assert Zone("sync", (incident, unknown, advice)).level == "incident"
    assert Zone("sync", ()).level == "inconnu"


# ---------------------------------------------------------------------------
# Every state, every message, both languages
# ---------------------------------------------------------------------------


def test_the_scenarios_reach_every_message_and_only_those() -> None:
    produced = {i.message for name in SCENARIOS for i in _built(name).indicators()}
    catalogue = {k.removeprefix("dashboard.msg.") for k in EN if k.startswith("dashboard.msg.")}
    assert produced - catalogue == set(), "a message without words"
    assert catalogue - produced == set(), "a message no state reaches"
    levels = {(i.id, i.level) for name in SCENARIOS for i in _built(name).indicators()}
    # Every zone is seen green and not green (Security never green: the
    # expiry of secrets is not measured); every level is reached.
    for zone in ZONES:
        seen = {_built(name).zone(zone).level for name in SCENARIOS}
        assert len(seen) >= 2 and ("ok" in seen) == (zone != "security"), (zone, seen)
    assert {lv for _, lv in levels} == {"ok", "conseil", "incident", "inconnu"}
    assert ("publication.status", "incident") in levels
    assert ("publication.status", "conseil") in levels


def test_every_title_and_message_is_in_french_and_in_english() -> None:
    assert set(DASHBOARD_EN) == set(DASHBOARD_FR)
    for key in DASHBOARD_EN:
        assert EN[key] == DASHBOARD_EN[key] and FR[key] == DASHBOARD_FR[key]
        en_fields = set(re.findall(r"{(\w+)}", DASHBOARD_EN[key]))
        assert en_fields == set(re.findall(r"{(\w+)}", DASHBOARD_FR[key])), key
    ids = {i.id for name in SCENARIOS for i in _built(name).indicators()}
    for indicator_id in ids:
        assert f"dashboard.ind.{indicator_id}" in DASHBOARD_EN, indicator_id
    for action in {i.action for name in SCENARIOS for i in _built(name).indicators()} - {None}:
        assert f"dashboard.action.{action}" in DASHBOARD_EN, action


_LI = re.compile(r'<li class="indicator"[^>]*data-level="(\w+)"[^>]*>(.*?)</li>', re.S)


@pytest.mark.parametrize("lang", ["en", "fr"])
@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_the_page_renders_every_state(
    client: TestClient,
    admin_ui_session: str,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    lang: str,
) -> None:
    monkeypatch.setattr(service, "collect", lambda: SCENARIOS[name])
    page = client.get(f"/admin/ui?lang={lang}")
    assert page.status_code == 200
    text_html = page.text
    assert f'<html lang="{lang}">' in text_html
    board = _built(name)
    for zone in board.zones:
        assert f'id="zone-{zone.id}"' in text_html
    items = _LI.findall(text_html)
    assert len(items) == len(board.indicators())
    never = "Never measured" if lang == "en" else "Jamais mesuré"
    measured = "Measured on" if lang == "en" else "Mesuré le"
    for level, body in items:
        text = re.sub(r"<[^>]+>", " ", body)
        assert "{" not in text and "}" not in text, text
        assert "dashboard." not in text, text  # no raw key
        if level != "inconnu":
            assert measured in text and never not in text, text
    # The words of every level are in the page's language.
    other = FR if lang == "en" else EN
    for level in {lv for lv, _ in items}:
        word = (EN if lang == "en" else FR)[f"dashboard.level.{level}"]
        assert word in text_html
    if lang == "en":
        assert other["dashboard.title"] not in text_html
    # No constant "running" any more.
    assert "<p>running</p>" not in text_html


def test_the_api_serves_the_same_zones(
    client: TestClient, admin_headers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "collect", lambda: SCENARIOS["old-backup"])
    body = client.get("/admin/v1/dashboard", headers=admin_headers).json()
    assert [z["id"] for z in body["zones"]] == list(ZONES)
    assert body == _built("old-backup").as_dict()
    for zone in body["zones"]:
        for ind in zone["indicators"]:
            assert set(ind) == {"id", "level", "message", "measured_at", "value", "action", "href"}
            assert ind["level"] in {"ok", "conseil", "incident", "inconnu"}
    assert client.get("/admin/v1/dashboard").status_code == 401


def test_the_page_needs_a_session(client: TestClient) -> None:
    response = client.get("/admin/ui", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/admin/login"


# ---------------------------------------------------------------------------
# Acceptance: what is missing or failing is never ok
# ---------------------------------------------------------------------------


def test_a_silent_engine_is_an_incident_never_ok() -> None:
    board = _built("silent-engine")
    assert board.indicator("source.connection").level == "incident"  # type: ignore[union-attr]
    assert board.indicator("publication.status").message == "publication.status.error_source"  # type: ignore[union-attr]
    assert board.indicator("security.visibility").level == "inconnu"  # type: ignore[union-attr]
    assert board.indicator("source.connection").value["last_success"] == ago(hours=3)  # type: ignore[union-attr]


def test_a_disabled_version_check_is_unknown() -> None:
    update = _ind("fresh", "maintenance.update")
    assert (update.level, update.message, update.measured_at) == (
        "inconnu",
        "maintenance.update.disabled",
        None,
    )
    assert _ind("no-backup", "maintenance.update").level == "inconnu"  # GitHub silent
    assert _ind("old-backup", "maintenance.update").level == "conseil"
    assert _ind("tight-disk", "maintenance.update").level == "ok"


def test_no_backup_is_an_incident() -> None:
    assert _ind("no-backup", "maintenance.backup").level == "incident"
    assert _ind("unreadable-backups", "maintenance.backup").level == "inconnu"
    assert _ind("old-backup", "maintenance.backup").level == "conseil"
    assert _ind("fresh", "maintenance.backup").level == "ok"


def test_no_synchronisation_is_unknown() -> None:
    for name in ("mirror-fresh", "mirror-never", "mirror-unreadable"):
        board = _built(name)
        for indicator_id in ("sync.last_success", "collections.published", "sync.errors"):
            assert board.indicator(indicator_id).level == "inconnu", (name, indicator_id)  # type: ignore[union-attr]


def test_no_private_count_is_deduced() -> None:
    """Direct mode: the source is not counted; mirror: only what was read."""
    for name in SCENARIOS:
        for ind in _built(name).indicators():
            assert not any("private" in key for key in ind.value), (name, ind.id)
    direct = _ind("public-local", "collections.published")
    assert direct.level == "inconnu" and "records" not in direct.value
    assert direct.value["estimated"] is None
    mirror = _ind("mirror-serving", "collections.exclusions")
    assert mirror.value == {"read": 10, "excluded": 2, "invalid": 0}


def test_incident_and_advice_are_told_apart() -> None:
    assert _ind("tight-disk", "backups.pre_migration_space").level == "incident"
    assert _ind("old-backup", "backups.free_space").level == "conseil"
    assert _ind("old-backup", "backups.manual_count").level == "conseil"
    assert _ind("server-errors", "usage.errors").level == "incident"
    assert _ind("some-server-errors", "usage.errors").level == "conseil"
    assert _ind("suspended-by-silene", "publication.status").level == "incident"
    assert _ind("suspended", "publication.status").level == "conseil"
    assert _ind("mirror-late", "sync.delay").level == "incident"
    assert _ind("mirror-due", "sync.delay").level == "conseil"


def test_the_expiry_of_secrets_is_unknown_until_measured() -> None:
    for name in SCENARIOS:
        expiry = _ind(name, "security.expiry")
        assert (expiry.level, expiry.measured_at) == ("inconnu", None)


def test_a_check_not_run_is_unknown() -> None:
    for indicator_id in ("source.level", "source.schema", "security.policy"):
        assert _ind("public-local", indicator_id).level != "inconnu"
    board = _built("fresh")
    for indicator_id in ("source.level", "source.schema"):
        assert board.indicator(indicator_id).level == "inconnu"  # type: ignore[union-attr]
    assert _ind("fresh-never-checked", "source.connection").level == "inconnu"


# ---------------------------------------------------------------------------
# Readings: what the running service measures
# ---------------------------------------------------------------------------


def test_a_backend_that_answers_health_but_cannot_search_is_not_ok(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The old dashboard said "ok" whenever ``health()`` answered."""
    adapter = container.adapter
    monkeypatch.setattr(adapter, "ready", lambda: False)
    monkeypatch.setattr(adapter, "health", lambda: {"status": "green"})
    found = readings_module.collect(NOW)
    assert found.backend is not None and not found.backend.ok
    assert found.backend.detail == "not_ready"
    board = service.build(found)
    assert board.indicator("source.connection").level == "incident"  # type: ignore[union-attr]


def test_a_backend_that_raises_is_a_failed_check(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom() -> bool:
        raise RuntimeError("connection refused")

    monkeypatch.setattr(container.adapter, "ready", boom)
    found = readings_module.collect(NOW)
    assert found.backend == Check(found.at, False, "unavailable")


def test_the_last_success_is_remembered(monkeypatch: pytest.MonkeyPatch) -> None:
    first = readings_module.collect(NOW - timedelta(minutes=10))
    assert first.backend is not None and first.backend.ok
    monkeypatch.setattr(container.adapter, "ready", lambda: False)
    later = readings_module.collect(NOW)
    assert later.last_backend_success == first.at


def test_usage_counts_public_requests_only_429_and_5xx_apart() -> None:
    store = container.store
    events = [
        ("/v1/search", 200, 10),
        ("/v1/search", 200, 30),
        ("/v1/records/{record_id}", 404, 5),
        ("/v1/search", 401, 4),
        ("/v1/search", 429, 1),
        ("/v1/search", 503, 900),
        ("/v1/readyz", 503, 2),
        ("/admin/v1/status", 500, 2),
        ("/admin/ui", 200, 2),
        ("unmatched", 404, 1),
    ]
    for endpoint, status, latency in events:
        store.log_usage_event("r", endpoint, "GET", status, None, "x", latency, None)
    since = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    window_ = store.public_usage_window(since)
    assert window_ == {"total": 6, "status_429": 1, "status_5xx": 1, "p50_ms": 5, "p95_ms": 900}
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    assert store.public_usage_window(future) == {
        "total": 0,
        "status_429": 0,
        "status_5xx": 0,
        "p50_ms": None,
        "p95_ms": None,
    }
    found = readings_module.collect()
    assert found.usage is not None and found.usage.day.total == 6
    assert found.keys == {"admin": 1}


def test_a_failing_store_is_not_measured(monkeypatch: pytest.MonkeyPatch) -> None:
    import sqlite3

    def broken(_since: str) -> dict[str, int | None]:
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(container.store, "public_usage_window", broken)
    found = readings_module.collect(NOW)
    assert found.usage is None and found.keys is None
    board = service.build(found)
    assert {i.level for i in board.zone("usage").indicators} == {"inconnu"}


def test_the_selfcheck_and_the_release_check_are_read_live(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.store import environment

    found = readings_module.collect(NOW)
    assert found.selfcheck == Check(found.at, True)
    assert found.release == {"enabled": False}
    monkeypatch.setattr(environment, "fts5_available", lambda: False)
    assert readings_module.collect(NOW).selfcheck == Check(found.at, False, "fts5_missing")


def test_no_backup_and_a_backup_are_read_from_disk() -> None:
    from app.maintenance import backups

    found = readings_module.collect(NOW)
    assert found.latest_backup is None and found.retention is not None
    assert service.build(found).indicator("maintenance.backup").level == "incident"  # type: ignore[union-attr]
    backups.create_manual(label="dash", include_mirror=False)
    found = readings_module.collect()
    assert found.latest_backup is not None
    assert service.build(found).indicator("maintenance.backup").level == "ok"  # type: ignore[union-attr]


def test_the_active_revision_and_the_seed_are_read(tmp_path: Any) -> None:
    container.config_manager.save(container.config_manager.config)
    found = readings_module.collect(NOW)
    assert found.revision is not None and found.revision.number >= 1
    assert found.seed_changed is False
    indicator = service.build(found).indicator("collections.revision")
    assert indicator is not None and indicator.level == "ok"


# Mirror mode: generations and jobs from the store ----------------------------


@pytest.fixture
def mirror(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    from app.adapters.factory import build_adapter

    monkeypatch.setenv("SILENE_MIRROR_DB_PATH", str(tmp_path / "mirror.sqlite3"))
    container.config.backend.type = "mirror"
    container.adapter = build_adapter(container.config)
    yield container.mirror_store
    container.mirror_store.close()


def _harvest(store: Any, checked_at: str) -> str:
    from app.connectors.contracts import ChangeBatch, Generation
    from app.store.writer import IndexSpec, MirrorWriter
    from app.sync.projection import canonical, fingerprint, projection_spec

    cfg = container.config
    declared = container.store.add_import_source(
        label="Site", kind="omeka_s", url="https://omeka.example.org"
    )
    source = f"source-{declared.id}"
    writer = MirrorWriter(store, IndexSpec(search=("title",), values=()))
    number = store.begin_generation(
        source,
        policy_revision=1,
        fingerprint=fingerprint(cfg),
        projection=canonical(projection_spec(cfg)),
        visibility_checked_at=checked_at,
    )
    record = {"id": "pub-1", "type": "book", "title": "Un"}
    writer.apply(Generation(source, number), ChangeBatch(upserts=(record,)))
    writer.activate(Generation(source, number))
    return source


def _job(source: str, target: str, **fields: Any) -> None:
    repository = container.jobs.repository
    job = repository.create(
        "mirror_sync", source, {"mode": "full"}, policy_revision=1, auto_activate=True
    )
    path = {
        "activated": ("running", "validating", "ready", "activated"),
        "failed": ("running", "failed"),
        "paused": ("running", "paused"),
    }[target]
    for step in path:
        extra = fields if step == path[-1] else {}
        repository.transition(job.id, step, **extra)  # type: ignore[arg-type]


def test_the_mirror_is_read_from_its_generations_and_jobs(mirror: Any) -> None:
    now = datetime.now(timezone.utc)
    source = _harvest(mirror, (now - timedelta(hours=1)).isoformat(timespec="milliseconds"))
    _job(source, "activated", counters={"read": 5, "accepted": 4, "excluded": 1})
    found = readings_module.collect()
    assert found.backend is None
    assert found.mirror_sources is not None and len(found.mirror_sources) == 1
    entry = found.mirror_sources[0]
    served = mirror.active_generations()[0].record_count
    assert (entry.source_id, entry.kind, entry.harvested, entry.records) == (
        source,
        "omeka_s",
        True,
        served,
    )
    assert entry.state == "serving" and entry.last_success is not None
    assert entry.last_success.counters["excluded"] == 1
    board = service.build(found)
    assert board.indicator("collections.published").value["records"] == served  # type: ignore[union-attr]
    assert board.indicator("sync.errors").level == "ok"  # type: ignore[union-attr]
    assert board.indicator("security.visibility").level == "ok"  # type: ignore[union-attr]
    assert board.indicator("source.level").message == "source.level.not_checked_mirror"  # type: ignore[union-attr]
    # A failed run after it, and a paused one: incident and advice.
    _job(source, "failed", error_code="unreachable")
    _job(source, "paused")
    board = service.build(readings_module.collect())
    assert board.indicator("sync.errors").level == "incident"  # type: ignore[union-attr]
    assert board.indicator("sync.progress").message == "sync.progress.paused"  # type: ignore[union-attr]
    assert board.indicator("source.connection").level == "incident"  # type: ignore[union-attr]


def test_a_mirror_without_anything_is_unknown(mirror: Any) -> None:
    board = service.build(readings_module.collect())
    assert board.indicator("sync.last_success").message == "sync.last_success.no_source"  # type: ignore[union-attr]
    assert board.indicator("collections.published").level == "inconnu"  # type: ignore[union-attr]


def test_an_unreadable_store_is_not_measured(mirror: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.errors import AppError

    def refuse() -> list[Any]:
        raise AppError("store_unavailable", "locked", status_code=503)

    monkeypatch.setattr(mirror, "active_generations", refuse)
    found = readings_module.collect()
    assert found.mirror_sources is None
    board = service.build(found)
    assert board.indicator("sync.last_success").level == "inconnu"  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# The level C acknowledgement, in the Security zone and the admin API
# ---------------------------------------------------------------------------


def _measured_c() -> None:
    container.support_assessment = record("C")


def _unpublished() -> None:
    cfg = container.config_manager.config.model_copy(deep=True)
    cfg.publication.status = "unpublished"
    container.config = cfg


def test_the_form_shows_when_level_c_is_measured(client: TestClient, admin_ui_session: str) -> None:
    _unpublished()
    assert 'id="level-c"' not in client.get("/admin/ui").text
    _measured_c()
    page = client.get("/admin/ui").text
    assert 'action="/admin/ui/support-level/acknowledge"' in page
    assert "Elasticsearch 6.8.23 is outside every supported range" in page
    assert 'name="confirm"' in page and 'name="reason"' in page


def test_the_acknowledgement_needs_csrf_a_confirmation_and_a_reason(
    client: TestClient, admin_ui_session: str
) -> None:
    _unpublished()
    _measured_c()
    path = "/admin/ui/support-level/acknowledge"
    reason = "Tested on our own copy first"
    no_csrf = client.post(path, data={"reason": reason, "confirm": "yes"})
    assert no_csrf.status_code == 403
    unconfirmed = client.post(path, data={"csrf_token": admin_ui_session, "reason": reason})
    assert unconfirmed.status_code == 400
    assert "Tick the box" in unconfirmed.text
    short = client.post(
        path, data={"csrf_token": admin_ui_session, "reason": "short", "confirm": "yes"}
    )
    assert short.status_code == 400
    assert container.config_manager.config.publication.level_override is None


def test_acknowledge_then_withdraw_from_the_page(client: TestClient, admin_ui_session: str) -> None:
    _unpublished()
    _measured_c()
    before = container.config_manager.config.publication.revision
    done = client.post(
        "/admin/ui/support-level/acknowledge",
        data={
            "csrf_token": admin_ui_session,
            "reason": "Tested on our own copy first",
            "confirm": "yes",
        },
        follow_redirects=False,
    )
    assert done.status_code == 303 and done.headers["location"] == "/admin/ui?done=level_c"
    override = container.config_manager.config.publication.level_override
    assert override is not None and override.reason == "Tested on our own copy first"
    assert container.config_manager.config.publication.revision == before + 1
    info = container.config_manager.store.info(container.config_manager.revision or 0)
    assert info.reason == service.ACK_REASON and info.key_id == "admin"
    page = html.unescape(client.get("/admin/ui?done=level_c&lang=fr").text)
    assert "L'acquittement du niveau C a été inscrit." in page
    assert 'data-message="security.level_c.acknowledged"' in page
    assert 'action="/admin/ui/support-level/withdraw"' in page
    withdrawn = client.post(
        "/admin/ui/support-level/withdraw",
        data={"csrf_token": admin_ui_session},
        follow_redirects=False,
    )
    assert withdrawn.status_code == 303
    assert container.config_manager.config.publication.level_override is None
    again = client.post("/admin/ui/support-level/withdraw", data={"csrf_token": admin_ui_session})
    assert again.status_code == 409


def test_the_api_acknowledges_only_a_measured_level_c(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    _unpublished()
    path = "/admin/v1/support-level/acknowledgement"
    body = {"reason": "Tested on our own copy first"}
    assert client.post(path, json=body).status_code == 401
    refused = client.post(path, json=body, headers=admin_headers)
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "level_c_not_measured"
    container.support_assessment = record("B")
    assert client.post(path, json=body, headers=admin_headers).status_code == 409
    _measured_c()
    assert client.post(path, json={"reason": "short"}, headers=admin_headers).status_code == 422
    done = client.post(path, json=body, headers=admin_headers)
    assert done.status_code == 200
    assert done.json()["level_override"]["reason"] == body["reason"]
    gone = client.delete(path, headers=admin_headers)
    assert gone.status_code == 200 and gone.json()["level_override"] is None
    assert client.delete(path, headers=admin_headers).status_code == 409


def test_a_published_acknowledgement_is_stamped_and_cannot_be_withdrawn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Serving at C: the acknowledgement is sealed to the source; withdrawing it is refused."""
    from app.errors import AppError
    from app.publication import service as publication_service

    c = record("C").assessment
    monkeypatch.setattr(publication_service, "verify_backend", lambda *a, **k: [])
    monkeypatch.setattr(publication_service, "assess_backend", lambda *a, **k: c)
    _measured_c()
    service.acknowledge_level_c("Tested on our own copy first", key_id="admin")
    override = container.config_manager.config.publication.level_override
    assert override is not None and override.source is not None
    assert re.fullmatch(r"[0-9a-f]{16}", override.source)
    with pytest.raises(AppError) as refused:
        service.withdraw_level_c(key_id="admin")
    assert refused.value.code == "support_level_refused"
    assert container.config_manager.config.publication.level_override is not None


def test_the_security_zone_shows_the_acknowledgement() -> None:
    acknowledged = _ind("level-c-acknowledged", "security.level_c")
    assert acknowledged.level == "conseil"
    assert acknowledged.value["reason"] == "Tested on our own copy first"
    assert _ind("level-c-renew", "security.level_c").level == "incident"
    assert _ind("level-c", "security.level_c").action == "acknowledge_level_c"
    assert _built("public-local").indicator("security.level_c") is None
    assert _built("level-c").context["level_c_form"] is True
    assert _built("level-c-acknowledged").context["level_c_form"] is False


def test_the_check_button_is_for_direct_mode_only() -> None:
    assert _built("fresh").context["can_check_source"] is True
    assert _built("mirror-serving").context["can_check_source"] is False


# ---------------------------------------------------------------------------
# The release payload dates its check (D-8)
# ---------------------------------------------------------------------------


def test_the_release_check_is_dated(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.admin_api import releases

    cfg = container.config_manager.config.model_copy(deep=True)
    cfg.maintenance.release_check = True
    container.config = cfg
    monkeypatch.setattr(releases, "_fetch_latest_from_github", lambda *a, **k: None)
    releases._invalidate_cache()
    payload = releases._get_payload_cached()
    assert payload["checked_at"] is not None and payload["latest_version"] is None
    releases._invalidate_cache()
    found = readings_module.collect(NOW)
    indicator = service.build(found).indicator("maintenance.update")
    assert indicator is not None
    assert (indicator.level, indicator.message) == ("inconnu", "maintenance.update.no_answer")


Translate = Callable[[str], str]
