"""Consistent ``.silene-backup`` archives (decisions I-10, I-12; OPS-04).

A zip holding:

* ``manifest.json``: format version, Silene version, date, SHA-256 of
  each member, ``contains_secrets: false``, the schema versions found and
  the SHA-256 of the configuration file as it was on disk;
* ``state.sqlite3``: the state database (keys as hashes, sessions, jobs);
* ``mirror.sqlite3``: the mirror store, when there is one;
* ``config/silene.yaml``: the configuration, redacted: the active
  revision (decision I-31), or the configuration file of an installation
  older than the revisions (lot L6-b).

Databases are copied hot with SQLite's ``backup()`` API. Secrets are
never included (source credentials, OAI HMAC key, signing keys stay in
``SILENE_HOME/secrets`` and ``SILENE_HOME/data``, which an update does
not touch); admin and partner keys survive as hashes in the state
database.

Automatic backups (``auto-*``) live in ``SILENE_HOME/backups`` (0700),
the last :data:`KEEP_AUTOMATIC` are kept. A backup is refused, before
anything is written, when the disk lacks the room for it and for the
migration that follows.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from app import __version__
from app.errors import AppError

FORMAT_VERSION = 1
SUFFIX = ".silene-backup"
AUTO_PREFIX = "auto-"
KEEP_AUTOMATIC = 7
STATE_MEMBER = "state.sqlite3"
MIRROR_MEMBER = "mirror.sqlite3"
CONFIG_MEMBER = "config/silene.yaml"
MARGIN_BYTES = 16 * 1024 * 1024


@dataclass(frozen=True)
class Layout:
    """The files of one installation that a backup covers."""

    home: Path
    config: Path
    state_db: Path
    mirror_db: Path
    # The active configuration revision ``config`` is; ``None`` for the
    # configuration file of an installation older than L6-b (or none).
    config_revision: int | None = None

    @classmethod
    def current(cls) -> Layout:
        """The paths of this installation, without validating its configuration.

        ``update migrate`` and ``update restore`` must work on a
        configuration the current model refuses (a block renamed since, a
        value a newer version tightened): only ``storage.sqlite_path`` is
        read from the raw YAML, and the default stands when it is absent
        or not a string. A file that is not YAML, or not a mapping, is an
        :class:`AppError` (``update_config_unreadable``), never a
        traceback.

        The configuration is the active revision (decision I-31), else the
        ``config/silene.yaml`` of an installation older than the revisions.
        """
        from app.config.revisions import RevisionStore, current_config_file
        from app.runtime_paths import get_home_dir, get_mirror_db_path, get_state_db_path

        home = get_home_dir()
        revision = RevisionStore(home).active_number()
        config = current_config_file(home)
        sqlite_path = _raw_sqlite_path(config) if config.exists() else None
        return cls(
            home=home,
            config=config,
            state_db=get_state_db_path(sqlite_path),
            mirror_db=get_mirror_db_path(),
            config_revision=revision,
        )

    @property
    def backups_dir(self) -> Path:
        return self.home / "backups"

    def databases(self) -> list[tuple[str, Path]]:
        return [(STATE_MEMBER, self.state_db), (MIRROR_MEMBER, self.mirror_db)]


def _raw_sqlite_path(config: Path) -> str | None:
    """``storage.sqlite_path`` as written in ``config``, or ``None`` (the default)."""
    try:
        data = yaml.safe_load(config.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise AppError(
            "update_config_unreadable",
            f"{config} cannot be read as YAML ({type(exc).__name__}): fix or restore it, "
            "then run the command again. Nothing was changed.",
            {"config": str(config)},
            status_code=409,
        ) from None
    if data is None:
        return None
    if not isinstance(data, dict):
        raise AppError(
            "update_config_unreadable",
            f"{config} is not a YAML mapping: fix or restore it, then run the command "
            "again. Nothing was changed.",
            {"config": str(config)},
            status_code=409,
        )
    storage = data.get("storage")
    value = storage.get("sqlite_path") if isinstance(storage, dict) else None
    return value if isinstance(value, str) and value.strip() else None


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _size(path: Path) -> int:
    total = 0
    for suffix in ("", "-wal"):
        with contextlib.suppress(OSError):
            total += Path(f"{path}{suffix}").stat().st_size
    return total


def required_bytes(layout: Layout) -> int:
    """Room for the backup (copy, then zip) and for migrating in place."""
    sizes = [_size(path) for _, path in layout.databases()]
    config = _size(layout.config)
    return 2 * (sum(sizes) + config) + max(sizes, default=0) + MARGIN_BYTES


def _free_bytes(path: Path) -> int:
    return shutil.disk_usage(path).free


def check_space(layout: Layout, free: Callable[[Path], int] = _free_bytes) -> None:
    layout.backups_dir.mkdir(parents=True, exist_ok=True)
    needed = required_bytes(layout)
    available = free(layout.backups_dir)
    if available < needed:
        raise AppError(
            "update_insufficient_space",
            f"Not enough free disk space for the backup taken before migrating: "
            f"{needed // (1024 * 1024)} MiB needed, {available // (1024 * 1024)} MiB "
            f"available in {layout.backups_dir}. Nothing was changed.",
            {"required_bytes": needed, "available_bytes": available},
            status_code=507,
        )


def _schema_version(conn: sqlite3.Connection) -> int:
    """The schema version a database records.

    The state database keeps its migrations in a ``schema_version`` table
    (``app/storage/migrations.py``); the mirror store in ``user_version``.
    """
    has_table = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_version'"
    ).fetchone()
    if has_table:
        return int(
            conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_version").fetchone()[0]
        )
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def _copy_database(source: Path, target: Path) -> int:
    """Hot, consistent copy through SQLite's backup API; returns its schema version."""
    src = sqlite3.connect(source)
    try:
        dst = sqlite3.connect(target)
        try:
            src.backup(dst)
            # A standalone file in the archive: no -wal beside it.
            dst.execute("PRAGMA journal_mode=DELETE")
            version = _schema_version(dst)
        finally:
            dst.close()
    finally:
        src.close()
    return version


def _redacted_config(path: Path) -> tuple[str, bool]:
    from app.config.manager import ConfigManager

    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise AppError("configuration_error", f"{path} is not a YAML mapping")
    original = copy.deepcopy(data)
    ConfigManager.redact(data, mask=False)
    return yaml.safe_dump(data, sort_keys=False), data != original


def _private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(path, 0o700)


def create(
    layout: Layout,
    *,
    label: str,
    automatic: bool = True,
    free: Callable[[Path], int] = _free_bytes,
    extra: dict[str, Any] | None = None,
) -> Path:
    """Write a backup of ``layout`` and return its path."""
    _private_dir(layout.backups_dir)
    check_space(layout, free)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    safe_label = "".join(c if c.isalnum() or c in "-._" else "-" for c in label)[:60]
    name = f"{AUTO_PREFIX if automatic else ''}{stamp}-{safe_label}{SUFFIX}"
    target = layout.backups_dir / name
    members: dict[str, str] = {}
    manifest: dict[str, Any] = {
        "format_version": FORMAT_VERSION,
        "silene_version": __version__,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "contains_secrets": False,
        "label": label,
        "schema_versions": {},
        "config_sha256": None,
        "config_redacted": False,
        # The active revision the configuration is (lot L6-b); ``None``:
        # the configuration file of an installation older than revisions.
        "config_revision": layout.config_revision,
        **(extra or {}),
    }
    with tempfile.TemporaryDirectory(dir=layout.backups_dir, prefix=".tmp-") as tmp:
        work = Path(tmp)
        for member, source in layout.databases():
            if source.exists():
                copied = work / member
                manifest["schema_versions"][member] = _copy_database(source, copied)
                members[member] = _sha256_file(copied)
        if layout.config.exists():
            text, redacted = _redacted_config(layout.config)
            (work / "config").mkdir()
            (work / CONFIG_MEMBER).write_text(text, encoding="utf-8")
            members[CONFIG_MEMBER] = _sha256_file(work / CONFIG_MEMBER)
            manifest["config_sha256"] = _sha256_file(layout.config)
            manifest["config_redacted"] = redacted
        manifest["members"] = members
        archive = work / "archive.zip"
        fd = os.open(archive, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as handle, zipfile.ZipFile(handle, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("manifest.json", json.dumps(manifest, indent=2))
            for member in members:
                z.write(work / member, member)
        os.replace(archive, target)
    return target


def _invalid(path: Path, why: str) -> AppError:
    return AppError(
        "backup_invalid", f"{path.name} cannot be restored: {why}", {"backup": str(path)}
    )


def verify(path: Path) -> dict[str, Any]:
    """Check the archive's integrity; return its manifest."""
    try:
        with zipfile.ZipFile(path) as z:
            manifest = json.loads(z.read("manifest.json"))
            if not isinstance(manifest, dict):
                raise _invalid(path, "the manifest is not an object")
            version = manifest.get("format_version")
            if not isinstance(version, int) or version > FORMAT_VERSION:
                raise _invalid(path, f"format {version!r} is newer than this Silene reads")
            members = manifest.get("members")
            if not isinstance(members, dict):
                raise _invalid(path, "the manifest lists no members")
            for member, expected in members.items():
                if hashlib.sha256(z.read(member)).hexdigest() != expected:
                    raise _invalid(path, f"{member} does not match its checksum")
    except (OSError, KeyError, ValueError, zipfile.BadZipFile) as exc:
        raise _invalid(path, f"unreadable archive ({type(exc).__name__})") from None
    return manifest


@dataclass
class RestoreReport:
    backup: str
    created_at: str | None = None  # when the backup was taken (manifest)
    restored: list[str] = field(default_factory=list)
    set_aside: list[str] = field(default_factory=list)
    config_restored: bool = False
    config_redacted: bool = False


def _drop_sidecars(path: Path) -> None:
    for suffix in ("-wal", "-shm", "-journal"):
        with contextlib.suppress(FileNotFoundError):
            os.unlink(f"{path}{suffix}")


def _place(data: bytes, target: Path) -> None:
    """Write ``data`` next to ``target``, then swap it in atomically."""
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = target.with_name(f".{target.name}.restoring")
    fd = os.open(staging, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(staging, target)


def restore(path: Path, layout: Layout) -> RestoreReport:
    """Put the databases (and a changed configuration) back as in ``path``.

    An operation on files only: the publication consequence of a manual
    restore (decision I-19) is :mod:`app.update.restore_marker`'s. The
    service must be stopped. A database the backup did not hold (it
    did not exist then) is set aside as ``<name>.rolled-back-<time>``,
    never deleted. The configuration file is rewritten only if it changed
    since the backup: the archive holds it redacted, so an unchanged file
    keeps any secret written in it by hand.
    """
    manifest = verify(path)
    members: dict[str, str] = manifest["members"]
    created = manifest.get("created_at")
    report = RestoreReport(
        backup=str(path), created_at=created if isinstance(created, str) else None
    )
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    with zipfile.ZipFile(path) as z:
        for member, target in layout.databases():
            if member in members:
                data = z.read(member)
                _drop_sidecars(target)
                _place(data, target)
                report.restored.append(member)
            elif target.exists():
                aside = target.with_name(f"{target.name}.rolled-back-{stamp}")
                _drop_sidecars(target)
                os.replace(target, aside)
                report.set_aside.append(str(aside))
        if CONFIG_MEMBER in members and manifest.get("config_sha256"):
            current = _sha256_file(layout.config) if layout.config.exists() else None
            if current != manifest["config_sha256"]:
                _restore_config(path, z.read(CONFIG_MEMBER), manifest, layout, report, stamp)
    return report


def _restore_config(
    archive: Path,
    data: bytes,
    manifest: dict[str, Any],
    layout: Layout,
    report: RestoreReport,
    stamp: str,
) -> None:
    """Put the archived configuration back without changing a revision (I-31).

    * A backup of an installation older than the revisions (the one an
      update takes before its first start): the revisions written since
      are set aside, and its ``config/silene.yaml`` goes back (the
      ``.imported`` file itself when unchanged, which keeps a secret written
      in it by hand), for the version that reads it.
    * Otherwise the archived configuration becomes a new revision; its
      publication revision moves past both (it never goes back, I-32).
    """
    from app.config.revisions import IMPORTED_SUFFIX, RevisionNote, RevisionStore

    store = RevisionStore(layout.home)
    active = store.active_number()
    if manifest.get("config_revision") is None:
        if active is not None or store.pointer_path.exists():
            for item in (store.revisions_dir, store.pointer_path):
                if item.exists():
                    aside = item.with_name(f"{item.name}.rolled-back-{stamp}")
                    os.replace(item, aside)
                    report.set_aside.append(str(aside))
        imported = store.legacy_path.with_name(store.legacy_path.name + IMPORTED_SUFFIX)
        if imported.exists() and _sha256_file(imported) == manifest["config_sha256"]:
            os.replace(imported, store.legacy_path)
            report.config_restored = True
            return
        _place(data, store.legacy_path)
        report.config_restored = True
        report.config_redacted = bool(manifest.get("config_redacted"))
        return
    parsed = yaml.safe_load(data.decode("utf-8")) or {}
    if not isinstance(parsed, dict):
        raise _invalid(archive, "its configuration is not a YAML mapping")
    publication = parsed.setdefault("publication", {})
    if isinstance(publication, dict):
        archived = publication.get("revision")
        floor = store.info(active).publication_revision if active is not None else None
        publication["revision"] = max(archived if isinstance(archived, int) else 0, floor or 0) + 1
    store.commit(
        parsed,
        {},
        expected=active,
        note=RevisionNote(reason=f"restored from {archive.name}", origin="restore"),
    )
    report.config_restored = True
    report.config_redacted = bool(manifest.get("config_redacted"))


def prune(directory: Path, keep: int = KEEP_AUTOMATIC) -> list[Path]:
    """Delete the automatic backups beyond the ``keep`` most recent."""
    automatic = sorted(directory.glob(f"{AUTO_PREFIX}*{SUFFIX}"), key=lambda p: p.name)
    removed = automatic[:-keep] if keep > 0 else automatic
    for old in removed:
        with contextlib.suppress(FileNotFoundError):
            old.unlink()
    return removed
