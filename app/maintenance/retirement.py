"""Unpublish, revoke, stop, delete the copy, export: « Retirer Silene » (spec V1 §13.4).

Lot L6-g (TST-22, INS-09; decisions I-7, I-38). Each action is one
function here, called by the admin API (``/admin/v1/retirement/*``) and
by the console page; none writes to the source (Silene never alters it):

* :func:`unpublish`: status ``unpublished`` through
  :func:`~app.publication.service.apply_config`, as a new configuration
  revision. Unlike the emergency suspension it keeps no status to resume:
  publishing again goes through the assistant;
* :func:`revoke_partner_keys`: every partner key at once, the
  publication epoch moved on so no request in flight is answered under
  a revoked key (DP-12); administration keys stay;
* :func:`stop_jobs` / :func:`resume_jobs`: every unfinished job
  cancelled, and no synchronisation queued (scheduler, maintenance,
  operator) until an explicit resume, kept across restarts;
* :func:`delete_mirror`: the synchronisations stopped first, then the
  whole copy deleted in one transaction, with a tombstone for each
  identifier already served and for it alone (I-7);
* :func:`export_config`: the active configuration without its secrets;
  a backup is :mod:`app.maintenance.backups` (L6-c).

Erasing the data of a workstation is :mod:`app.maintenance.erasure`.
"""

from __future__ import annotations

import logging
from typing import Any

import yaml

from app.config.models import AppConfig
from app.config.revisions import RevisionNote
from app.dependencies import container
from app.errors import AppError
from app.maintenance import erasure
from app.maintenance.restart import control as restart_control
from app.publication.service import apply_config

logger = logging.getLogger("silene.retirement")


def _publication() -> dict[str, Any]:
    pub = container.config_manager.config.publication
    return {
        "status": pub.status,
        "revision": pub.revision,
        "resume_status": pub.resume_status,
        "config_revision": container.config_manager.revision,
    }


def _keys() -> dict[str, int]:
    counts = {"partner_active": 0, "partner_suspended": 0, "partner_revoked": 0, "admin": 0}
    for record in container.store.list_api_keys():
        if record.role == "admin":
            counts["admin"] += 1
        elif record.status in {"active", "suspended", "revoked"}:
            counts[f"partner_{record.status}"] += 1
    return counts


def _jobs() -> dict[str, Any]:
    jobs = container.jobs
    unfinished = jobs.repository.unfinished()
    return {
        "halted": jobs.halted,
        "unfinished": len(unfinished),
        "running": [j.id for j in unfinished if j.state in {"running", "validating"}],
    }


def _mirror() -> dict[str, Any]:
    config = container.config_manager.config
    if not config.mirror_mode:
        return {"mode": "direct", "sources": 0, "records": 0}
    generations = container.mirror_store.active_generations()
    return {
        "mode": "mirror",
        "sources": len(generations),
        "records": sum(g.record_count for g in generations),
    }


def _installation() -> str:
    """``desktop``, ``server`` (a supervisor restarts it) or ``other``."""
    if container.desktop_loopback_bind is not None:
        return "desktop"
    if restart_control.supervisor() in {"systemd", "container"}:
        return "server"
    return "other"


def overview() -> dict[str, Any]:
    """Where each action stands, the data location and what erasing allows."""
    from app.runtime_paths import get_home_dir

    return {
        "publication": _publication(),
        "keys": _keys(),
        "jobs": _jobs(),
        "mirror": _mirror(),
        "installation": _installation(),
        "data_directory": str(get_home_dir().resolve()),
        "erase": erasure.state(),
    }


def unpublish(*, key_id: str | None = None) -> dict[str, Any]:
    """Status ``unpublished``: every public surface answers ``503 unpublished``.

    Idempotent. A new configuration revision, compare-and-swap on the
    live one (``409 conflict`` if it changed meanwhile).
    """
    live = container.config_manager.config
    if live.publication.status != "unpublished":
        publication = live.publication.model_copy(
            update={"status": "unpublished", "resume_status": None, "suspension_reason": None}
        )
        payload = live.model_dump(mode="python")
        payload["publication"] = publication.model_dump(mode="python")
        apply_config(
            AppConfig.model_validate(payload),
            base=live,
            note=RevisionNote(reason="unpublish", key_id=key_id),
        )
        logger.warning(
            "publication_unpublished key_id=%s previous=%s", key_id, live.publication.status
        )
    return _publication()


def revoke_partner_keys(*, key_id: str | None = None) -> dict[str, Any]:
    """Revoke every partner key in one transaction; the epoch moves on (DP-12)."""
    revoked = container.store.revoke_public_keys()
    container.bump_publication_epoch()
    logger.warning("partner_keys_revoked key_id=%s count=%s", key_id, len(revoked))
    return {"revoked": revoked, "keys": _keys()}


def stop_jobs(*, key_id: str | None = None) -> dict[str, Any]:
    """Cancel every unfinished synchronisation; none until :func:`resume_jobs`.

    A backup under way is not a synchronisation: it goes on (it is how the
    operator exports, I-38), as with :func:`delete_mirror`.
    """
    jobs = container.jobs
    outcome = jobs.stop_all(key_id, kinds=jobs.haltable)
    return {**outcome, "jobs": _jobs()}


def resume_jobs(*, key_id: str | None = None) -> dict[str, Any]:
    """Let the scheduler and the operator run synchronisations again."""
    resumed = container.jobs.resume_all()
    logger.info("jobs_resumed key_id=%s resumed=%s", key_id, resumed)
    return {"resumed": resumed, "jobs": _jobs()}


def delete_mirror(*, key_id: str | None = None) -> dict[str, Any]:
    """Delete Silene's copy of the records (spec V1 §13.4, I-7).

    The synchronisations are stopped first (as :func:`stop_jobs`, a
    backup under way excepted): nothing copies the records back until
    they are resumed. A synchronisation still running answers ``409
    jobs_running``: it stops at its next page, try again.
    The source declarations stay; the publication is unchanged (unpublish
    it apart): its surfaces then serve nothing, and OAI-PMH reports a
    deletion for each identifier it had served.
    """
    if not container.config_manager.config.mirror_mode:
        raise AppError(
            "no_mirror",
            "Silene reads its source directly here: it keeps no copy to delete",
            status_code=409,
        )
    jobs = container.jobs
    # The synchronisations only: a backup under way (the export) goes on.
    stopped = jobs.stop_all(key_id, kinds=jobs.haltable)
    with jobs.sources_lock:
        running = [j.id for j in jobs.repository.unfinished() if j.kind in jobs.haltable]
        if running:
            raise AppError(
                "jobs_running",
                "A job is still stopping: try again in a moment",
                {"jobs": running},
                status_code=409,
            )
        deleted = container.mirror_store.retire_all()
    logger.warning(
        "mirror_deleted key_id=%s records=%s tombstones=%s",
        key_id,
        deleted["records"],
        deleted["tombstones"],
    )
    return {"deleted": deleted, "cancelled": stopped["cancelled"], "mirror": _mirror()}


def export_config() -> str:
    """The active configuration, without any secret (inline credentials, keys)."""
    data = container.config_manager.config.model_dump(mode="python")
    redacted = container.config_manager.redact(data, mask=False)
    return yaml.safe_dump(redacted, sort_keys=False, allow_unicode=True)
