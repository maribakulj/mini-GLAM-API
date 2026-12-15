"""Configuration history: revision 1, rollback and import (OPS-01; I-31, I-32).

The admin API (``/admin/v1/config/revisions``, ``/admin/v1/config/import``),
the History page and ``silene config`` call these functions; each change
goes through :func:`app.publication.service.apply_config` (checks,
compare-and-swap, a publication revision that only moves forward) and is
written as a new revision.

* :func:`bootstrap`: at the first start without a revision, the legacy
  ``config/silene.yaml``, else the seed, becomes revision 1 (after a
  backup when there is data, I-12);
* :func:`rollback`: revision n+1 with the content of revision k;
* :func:`import_file`: revision n+1 with the content of the seed (or, from
  the CLI only, a named file).

Rollback and import keep the active service state and refuse, without an
explicit confirmation of the pair (active revision, target), a
configuration wider than the active one (:mod:`app.publication.widening`).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.config.manager import ConfigManager
from app.config.models import AppConfig
from app.config.revisions import KEEP_REVISIONS, RevisionInfo, RevisionNote
from app.config.seed import ConfigFile, read_file, read_seed, seed_state
from app.dependencies import container
from app.errors import AppError
from app.publication import widening
from app.user_errors import safe_error_text

logger = logging.getLogger("silene.config.history")


@dataclass(frozen=True)
class Confirmation:
    """An operator's yes to a widening, for one pair (active, target) only."""

    active: int
    target: str

    @classmethod
    def parse(cls, text: str) -> Confirmation:
        """``"<active>:<target>"`` (the CLI's ``--confirm-widening``)."""
        head, sep, tail = text.partition(":")
        if not sep or not head.isdigit() or not tail:
            raise AppError(
                "invalid_parameter",
                "The confirmation is '<active revision>:<target>', as the refusal names it",
                {"confirm": text[:100]},
                status_code=400,
            )
        return cls(active=int(head), target=tail)


def _manager() -> ConfigManager:
    return container.config_manager


def history_state() -> dict[str, object]:
    """Revisions kept, the active one, and the seed's state (I-31)."""
    manager = _manager()
    pointer = manager.store.pointer()
    return {
        "active": manager.store.active_number(),
        # The revision this process serves: differs from ``active`` only
        # if another process wrote one (restart to serve it).
        "live": manager.revision,
        "keep": KEEP_REVISIONS,
        "pending_import": manager.pending.origin if manager.pending is not None else None,
        "seed": seed_state(pointer.seed_sha256 if pointer is not None else None).as_dict(),
        "revisions": [info.as_dict() for info in manager.store.history()],
    }


def revision_detail(number: int) -> dict[str, object]:
    """A kept revision: its manifest and its configuration, secrets masked."""
    manager = _manager()
    active = manager.store.active_number()
    if active is None or number > active:
        raise AppError(
            "not_found", f"No configuration revision {number}", {"revision": number}, 404
        )
    data = manager.store.load_data(number)
    return {
        **manager.store.info(number).as_dict(),
        "active": number == active,
        "config": ConfigManager.redact(data, mask=True),
    }


# ---------------------------------------------------------------------------
# Revision 1
# ---------------------------------------------------------------------------


def _backup_before_import() -> str | None:
    """A backup before revision 1 when there is data (I-12, I-31)."""
    from app.update import backup

    layout = backup.Layout.current()
    if not any(path.exists() for _, path in layout.databases()):
        return None
    archive = backup.create(layout, label="pre-revisions", extra={"reason": "pre-revisions"})
    backup.prune(layout.backups_dir)
    return str(archive)


def bootstrap(*, take_backup: bool = True) -> RevisionInfo | None:
    """Import the legacy file, else the seed, as revision 1 (I-31).

    Nothing when a revision exists or nothing is to import (``silene
    init``, or the first change, writes revision 1 then). The import goes
    through :func:`apply_config`: a seed that publishes is checked like
    any publication; a refusal stops the start with its reason, and
    nothing is written.
    """
    from app.publication.service import apply_config

    manager = _manager()
    pending = manager.pending
    if manager.revision is not None or pending is None:
        return None
    backup = _backup_before_import() if take_backup else None
    live = manager.config
    candidate = live if pending.origin == "legacy" else pending.config
    note = RevisionNote(
        reason=f"first revision, imported from {pending.file.path}",
        origin=pending.origin,
        source_sha256=pending.sha256,
        seed_sha256=pending.sha256 if pending.origin == "seed" else None,
    )
    apply_config(candidate, base=live, note=note)
    info = manager.store.info(manager.revision or 0)
    if pending.origin == "legacy":
        retired = manager.store.retire_legacy(pending.sha256)
        logger.warning(
            "config_legacy_imported revision=%s renamed=%s backup=%s",
            info.revision,
            retired,
            backup,
        )
    else:
        logger.warning(
            "config_seed_imported revision=%s seed=%s backup=%s",
            info.revision,
            pending.file.path,
            backup,
        )
    return info


def initialize(*, force: bool = False) -> str:
    """``silene init``, ``silene start``, the desktop launcher: revision 1.

    ``exists`` when there is a revision (``force``: a new one with the
    defaults); ``imported`` when the legacy file or the seed became
    revision 1 (:func:`bootstrap`); ``initialized`` for the defaults.
    """
    from app.publication.service import apply_config
    from app.runtime_paths import get_state_db_path

    manager = _manager()
    if manager.revision is not None and not force:
        return "exists"
    if manager.revision is None and manager.pending is not None and not force:
        bootstrap()
        return "imported"
    defaults = AppConfig()
    defaults.storage.sqlite_path = str(get_state_db_path(defaults.storage.sqlite_path))
    note = RevisionNote(reason="silene init" + (" --force" if force else ""), origin="init")
    apply_config(defaults, base=manager.config, note=note)
    return "initialized"


def startup() -> None:
    """At each start: clean an interrupted write, then revision 1 if needed.

    Then report, never apply, a seed that changed since its last import
    and a legacy file left beside the revisions (I-31).
    """
    manager = _manager()
    removed = manager.store.recover()
    if removed:
        logger.warning("config_orphans_removed %s", ", ".join(removed))
    bootstrap()
    pointer = manager.store.pointer()
    state = seed_state(pointer.seed_sha256 if pointer is not None else None)
    if state.changed:
        logger.warning(
            "config_seed_changed seed=%s: the declared configuration file changed since "
            "it was last imported; it is not applied (silene config import)",
            state.path,
        )
    if manager.revision is not None and manager.store.legacy_path.exists():
        logger.warning(
            "config_legacy_file_ignored path=%s: the configuration is the active revision; "
            "this file is not read (silene config import %s)",
            manager.store.legacy_path,
            manager.store.legacy_path,
        )


# ---------------------------------------------------------------------------
# Rollback and import
# ---------------------------------------------------------------------------


def _require_revision() -> tuple[AppConfig, int]:
    manager = _manager()
    if manager.revision is None:
        raise AppError(
            "no_revision",
            "There is no configuration revision yet: start Silene once, or run `silene init`",
            status_code=409,
        )
    on_disk = manager.store.active_number()
    if on_disk != manager.revision:
        raise AppError(
            "conflict",
            f"The active revision is {on_disk}, this process serves {manager.revision}: "
            "restart Silene to serve it, then try again",
            {"active": on_disk, "live": manager.revision},
            status_code=409,
        )
    return manager.config, manager.revision


def _under_service_state(live: AppConfig, target: AppConfig, what: str) -> AppConfig:
    try:
        return widening.carry_service_state(live, target)
    except ValidationError as exc:
        raise AppError(
            "target_unservable",
            f"{what} cannot take the active service state ({live.publication.status}): "
            f"{safe_error_text(exc)}. Suspend or unpublish first, or fix it.",
            {"status": live.publication.status},
            status_code=409,
        ) from None


def _check_widening(
    live: AppConfig,
    candidate: AppConfig,
    *,
    active: int,
    target: str,
    confirm: Confirmation | None,
    code: str,
) -> widening.Comparison:
    if confirm is not None and (confirm.active != active or confirm.target != target):
        raise AppError(
            "conflict",
            f"The confirmation names {confirm.active}:{confirm.target}, the change is now "
            f"{active}:{target}: check it again",
            {"active": active, "target": target},
            status_code=409,
        )
    comparison = widening.classify(live, candidate)
    if comparison.widens and confirm is None:
        raise AppError(
            code,
            "This configuration exposes more than the active one: confirm it explicitly "
            "for this pair (active revision, target)",
            {
                "active": active,
                "target": target,
                "confirm": f"{active}:{target}",
                "axes": [c.as_dict() for c in comparison.wider],
            },
            status_code=409,
        )
    return comparison


def _outcome(comparison: widening.Comparison, warnings: list[str]) -> dict[str, object]:
    manager = _manager()
    info = manager.store.info(manager.revision or 0)
    return {
        "status": "applied",
        "revision": info.as_dict(),
        "comparison": comparison.as_dict(),
        "warnings": warnings,
    }


def rollback(
    target: int,
    *,
    confirm: Confirmation | None = None,
    key_id: str | None = None,
    reason: str | None = None,
) -> dict[str, object]:
    """Revision n+1 with the content of revision ``target`` (I-32)."""
    from app.publication.service import apply_config

    live, active = _require_revision()
    if target == active:
        raise AppError(
            "invalid_parameter",
            f"Revision {target} is the active one",
            {"revision": target},
            status_code=400,
        )
    manager = _manager()
    if target > active:
        raise AppError(
            "not_found", f"No configuration revision {target}", {"revision": target}, 404
        )
    try:
        stored = AppConfig.model_validate(manager.store.load_data(target))
    except ValidationError as exc:
        raise AppError(
            "revision_unreadable",
            f"Revision {target} is not valid for this version: {safe_error_text(exc)}",
            {"revision": target},
            status_code=409,
        ) from None
    candidate = _under_service_state(live, stored, f"Revision {target}")
    comparison = _check_widening(
        live,
        candidate,
        active=active,
        target=str(target),
        confirm=confirm,
        code="rollback_widens",
    )
    note = RevisionNote(
        reason=(reason or f"rollback to revision {target}")[:500],
        origin="rollback",
        key_id=key_id,
        rollback_of=target,
    )
    warnings = apply_config(candidate, base=live, note=note)
    logger.warning(
        "config_rolled_back from=%s to_content_of=%s revision=%s key_id=%s widened=%s",
        active,
        target,
        manager.revision,
        key_id,
        [c.axis for c in comparison.wider],
    )
    return _outcome(comparison, [w.message for w in warnings])


def import_file(
    path: Path | None = None,
    *,
    confirm: Confirmation | None = None,
    key_id: str | None = None,
    reason: str | None = None,
) -> dict[str, object]:
    """Revision n+1 with the content of the seed, or of ``path`` (CLI only).

    The API and the History page never pass ``path``: they import the
    declared seed only, never a path they received (I-31). Without a
    revision yet, this is the first import (:func:`bootstrap`).
    """
    from app.publication.service import apply_config

    file = _file_to_import(path)
    if _manager().revision is None:
        raise AppError(
            "no_revision",
            "There is no configuration revision yet: start Silene once (it imports the "
            "seed as revision 1), or run `silene init`",
            status_code=409,
        )
    live, active = _require_revision()
    candidate = _under_service_state(live, file.config(), str(file.path))
    comparison = _check_widening(
        live,
        candidate,
        active=active,
        target=file.sha256,
        confirm=confirm,
        code="import_widens",
    )
    note = RevisionNote(
        reason=(reason or f"imported from {file.path}")[:500],
        origin="import",
        key_id=key_id,
        source_sha256=file.sha256,
        seed_sha256=file.sha256 if file.origin == "seed" else None,
    )
    warnings = apply_config(candidate, base=live, note=note)
    logger.warning(
        "config_imported path=%s revision=%s key_id=%s widened=%s",
        file.path,
        _manager().revision,
        key_id,
        [c.axis for c in comparison.wider],
    )
    return _outcome(comparison, [w.message for w in warnings])


def _file_to_import(path: Path | None) -> ConfigFile:
    if path is not None:
        return read_file(path, "import")
    seed = read_seed()
    if seed is None:
        raise AppError(
            "seed_not_declared",
            "No seed is declared (SILENE_CONFIG_SEED): nothing to import",
            status_code=409,
        )
    return seed


def describe(result: dict[str, Any]) -> str:
    """One line for the CLI and the log."""
    revision = result.get("revision")
    number = revision.get("revision") if isinstance(revision, dict) else None
    return f"revision {number} active"
