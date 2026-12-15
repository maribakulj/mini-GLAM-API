"""Restore a backup: prepared while serving, switched at the next start (I-33).

Decisions I-10, I-19 and I-33 (lot L6-c). Nothing here opens a database.

*Preparation* (:func:`prepare`: the admin API, the Maintenance page, or
the CLI): everything that can fail is done while Silene serves, changing
nothing it serves:

1. the archive is checked (every checksum, ``contains_secrets: false``,
   a format and schemas this version reads, a configuration it accepts);
   the disk must hold the extraction and the backup below;
2. the present state is backed up (``auto-pre-restore-*``, unless it is
   an update's own rollback): a restore is undone by another one;
3. the archive is extracted under ``SILENE_HOME/restore/.staging-<id>``,
   checked again, then renamed ``staged-<id>``;
4. ``restore/pending.json`` is written last, atomically.

A preparation is cancelled (:func:`cancel`) as long as no start applied it.

*Switch* (:func:`apply_at_start`), in the pre-start of ``silene run``,
``silene start`` and the desktop launcher, before the migration of I-12
and before any database is opened:

1. the journal ``restore/switch.json`` is written first, listing every
   move it will make;
2. unless it is an update's own rollback, a new revision (number and
   ``publication.revision``: the greater of the archive's and the
   replaced state's, plus one, I-32) is written among the staged ones;
   a publication that served is ``suspended`` there, ``resume_status``
   its access mode, reason ``restored_from_backup: <archive>`` (I-19);
3. the replaced state (databases and their journals, revisions, pointer,
   the secrets the restored revisions cannot use) goes to
   ``restore/replaced-<date>-<id>/``; the staged state takes its place;
4. the pointer ``config/active.json``; then the journal is marked
   committed, and ``pending.json``, the staged directory and the journal
   are removed.

A start that finds a journal not committed undoes it (the replaced state
put back, in reverse order) and tries again once; a second failure
abandons the prepared restore and records an incident
(``restore/failed.json``). A committed journal is only cleaned up. The
state is the previous one or the restored one, never a mix.

``silene update mark-restored`` (a raw copy put back by ``install.sh
--rollback``) writes the suspended revision alone (:func:`mark_restored`).
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets as _secrets
import shutil
import stat
import time
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import IO, Any

import yaml

from app.errors import AppError
from app.update import backup

# Windows opens a descriptor in text mode unless asked: bytes would be
# rewritten (LF to CRLF), breaking digests and archives.
_O_BINARY = getattr(os, "O_BINARY", 0)

RESTORE_DIR = "restore"
PENDING_FILE = "pending.json"
JOURNAL_FILE = "switch.json"
FAILED_FILE = "failed.json"
LAST_FILE = "last.json"
LOCK_FILE = ".lock"
STAGED_PREFIX = "staged-"
STAGING_PREFIX = ".staging-"
REPLACED_PREFIX = "replaced-"
ARCHIVE_MANIFEST = "archive-manifest.json"
REASON_PREFIX = "restored_from_backup"
MAX_ATTEMPTS = 2
JOURNAL_FORMAT = 1
SERVING = frozenset({"private", "partners", "public"})
_SIDECARS = ("-wal", "-shm", "-journal")
LOCK_TIMEOUT_SECONDS = 30.0


def _checkpoint(step: str) -> None:
    """Between two steps of a preparation or of the switch.

    Does nothing. Named so the crash tests can stop a real process at
    each step and check what the next start finds.
    """


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class Paths:
    """``SILENE_HOME/restore`` and what lives in it."""

    home: Path

    @property
    def root(self) -> Path:
        return self.home / RESTORE_DIR

    @property
    def pending(self) -> Path:
        return self.root / PENDING_FILE

    @property
    def journal(self) -> Path:
        return self.root / JOURNAL_FILE

    @property
    def failed(self) -> Path:
        return self.root / FAILED_FILE

    @property
    def last(self) -> Path:
        return self.root / LAST_FILE

    def staged(self, name: str) -> Path:
        if not name.startswith(STAGED_PREFIX) or "/" in name or "\\" in name or ".." in name:
            raise _store_error(f"{self.pending} names an unexpected directory")
        return self.root / name


def _store_error(message: str) -> AppError:
    return AppError("restore_state_invalid", message, status_code=500)


# ---------------------------------------------------------------------------
# Small file primitives (0700 directories, 0600 files, durable renames)
# ---------------------------------------------------------------------------


def _private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    with contextlib.suppress(OSError):
        os.chmod(path, stat.S_IRWXU)


def _fsync_dir(path: Path) -> None:
    from app.config.revisions import _fsync_dir as fsync_dir

    with contextlib.suppress(FileNotFoundError):
        fsync_dir(path)


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    """Write ``path`` atomically (temporary file, fsync, ``os.replace``)."""
    from app.config.revisions import _write_new_file

    staged = path.with_name(f".{path.name}.{_secrets.token_hex(6)}.tmp")
    _write_new_file(staged, json.dumps(payload, indent=2).encode("utf-8"))
    os.replace(staged, path)
    _fsync_dir(path.parent)


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        raise _store_error(f"{path} cannot be read: remove it only once you know why") from None
    if not isinstance(data, dict):
        raise _store_error(f"{path} is not a JSON object")
    return data


def _remove_path(path: Path) -> None:
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return
    if stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode):
        shutil.rmtree(path, ignore_errors=True)
    else:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(path)


def _copy_member(z: zipfile.ZipFile, member: str, target: Path, expected: str) -> None:
    """Extract ``member`` to ``target`` (0600, fsynced), checked against ``expected``."""
    import hashlib

    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    digest = hashlib.sha256()
    fd = os.open(
        target,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | _O_BINARY,
        0o600,
    )
    with os.fdopen(fd, "wb") as out, z.open(member) as src:
        while chunk := src.read(1 << 20):
            digest.update(chunk)
            out.write(chunk)
        out.flush()
        os.fsync(out.fileno())
    if digest.hexdigest() != expected:
        raise AppError(
            "backup_invalid",
            f"{member} does not match its checksum once extracted",
            {"member": member},
        )


@contextlib.contextmanager
def _locked(paths: Paths, timeout: float = LOCK_TIMEOUT_SECONDS) -> Iterator[None]:
    """One preparation, cancellation or switch at a time, across processes."""
    from app.config.revisions import _open_lock, _try_lock, _unlock

    _private_dir(paths.root)
    handle: IO[Any] = _open_lock(paths.root / LOCK_FILE)
    try:
        deadline = time.monotonic() + timeout
        while not _try_lock(handle, shared=False):
            if time.monotonic() > deadline:
                raise AppError(
                    "restore_locked",
                    "Another restore is being prepared or cancelled: try again",
                    status_code=503,
                    headers={"Retry-After": "1"},
                )
            time.sleep(0.05)
        try:
            yield
        finally:
            _unlock(handle)
    finally:
        handle.close()


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------


def state(home: Path) -> dict[str, Any]:
    """What the Maintenance page and the API show: pending, failed, last."""
    paths = Paths(home)
    return {
        "pending": _read_json(paths.pending),
        "switching": paths.journal.exists(),
        "failed": _read_json(paths.failed),
        "last": _read_json(paths.last),
    }


def has_pending(home: Path) -> bool:
    paths = Paths(home)
    return paths.pending.exists() or paths.journal.exists()


def refuse_if_pending(home: Path) -> None:
    """A start that does not apply restores (uvicorn alone) refuses to serve.

    ``silene run``, ``silene start`` and the desktop launcher apply a
    prepared restore before opening any database; a process started
    otherwise would serve the state about to be replaced.
    """
    paths = Paths(home)
    if paths.journal.exists() or paths.pending.exists():
        raise AppError(
            "restore_not_applied",
            "A restore is prepared, or its switch was interrupted, in "
            f"{paths.root}: start Silene with `silene run` (or `silene start`, or the "
            "desktop launcher), which applies it before opening the data. This process "
            "does not apply it and does not serve.",
            {"restore": str(paths.root)},
            status_code=500,
        )


# ---------------------------------------------------------------------------
# Preparation
# ---------------------------------------------------------------------------


def _supported_schemas() -> dict[str, int]:
    from app.storage.migrations import MIGRATIONS
    from app.store.schema import SCHEMA_VERSION

    return {
        backup.STATE_MEMBER: max(m.version for m in MIGRATIONS),
        backup.MIRROR_MEMBER: SCHEMA_VERSION,
    }


def _check_schemas(archive: Path, manifest: dict[str, Any]) -> None:
    found = manifest.get("schema_versions")
    found = found if isinstance(found, dict) else {}
    for member, supported in _supported_schemas().items():
        version = found.get(member)
        if isinstance(version, int) and version > supported:
            raise AppError(
                "backup_schema_newer",
                f"{archive.name}: its {member} has schema version {version}, newer than "
                f"this Silene reads ({supported}). Restore it with the version that made it "
                f"({manifest.get('silene_version')}) or a newer one. Nothing was changed.",
                {"member": member, "found": version, "supported": supported},
                status_code=409,
            )


def _uncompressed_bytes(archive: Path) -> int:
    with zipfile.ZipFile(archive) as z:
        return sum(info.file_size for info in z.infolist())


def _has_data(layout: backup.Layout) -> bool:
    return any(path.exists() for _, path in layout.databases()) or layout.config.exists()


def _check_room(
    paths: Paths,
    archive: Path,
    layout: backup.Layout,
    *,
    with_backup: bool,
    free: Callable[[Path], int],
) -> None:
    needed = _uncompressed_bytes(archive) + backup.MARGIN_BYTES
    if with_backup:
        needed += backup.required_bytes(layout)
    available = free(paths.root)
    if available < needed:
        raise AppError(
            "restore_insufficient_space",
            f"Not enough free disk space to prepare the restore of {archive.name}"
            f"{' and the backup taken before it' if with_backup else ''}: "
            f"{needed // (1024 * 1024)} MiB needed, {available // (1024 * 1024)} MiB "
            f"available in {paths.root}. Nothing was changed.",
            {"required_bytes": needed, "available_bytes": available},
            status_code=507,
        )


def _same_device(a: Path, b: Path) -> bool:
    def device(path: Path) -> int:
        probe = path
        while not probe.exists() and probe != probe.parent:
            probe = probe.parent
        return os.stat(probe).st_dev

    return device(a) == device(b)


def _check_devices(paths: Paths, layout: backup.Layout) -> None:
    """Every target must be renamed into place: on the file system of the home."""
    for _, target in layout.databases():
        if not _same_device(target.parent, paths.root):
            raise AppError(
                "restore_cross_device",
                f"{target} is on another file system than {paths.root}: a restore is "
                "switched by renaming files, which cannot cross file systems. Move the "
                "database under SILENE_HOME (storage.sqlite_path, SILENE_STATE_DB_PATH, "
                "SILENE_MIRROR_DB_PATH), then restore. Nothing was changed.",
                {"path": str(target)},
                status_code=409,
            )


def _yaml_mapping(body: bytes, what: str) -> dict[str, Any]:
    try:
        data = yaml.safe_load(body.decode("utf-8")) or {}
    except (UnicodeDecodeError, yaml.YAMLError):
        data = None
    if not isinstance(data, dict):
        raise AppError("backup_invalid", f"{what} is not a YAML mapping")
    return data


def _validate_config(data: dict[str, Any], archive: Path) -> None:
    from pydantic import ValidationError

    from app.config.models import AppConfig
    from app.user_errors import safe_error_text

    try:
        AppConfig.model_validate(data)
    except ValidationError as exc:
        raise AppError(
            "backup_config_invalid",
            f"{archive.name}: its configuration is not valid for this version "
            f"({safe_error_text(exc)}). Nothing was changed.",
            status_code=409,
        ) from None


def _suspended(data: dict[str, Any], archive_name: str) -> dict[str, Any]:
    """``data`` with a serving publication suspended (I-19); others as they are."""
    pub = data.get("publication")
    if isinstance(pub, dict) and pub.get("status", "unpublished") in SERVING:
        pub = dict(pub)
        pub["resume_status"] = pub.get("status")
        pub["status"] = "suspended"
        pub["suspension_reason"] = f"{REASON_PREFIX}: {archive_name}"[:1000]
        data = {**data, "publication": pub}
    return data


def _publication_revision(data: dict[str, Any]) -> int:
    pub = data.get("publication")
    value = pub.get("revision") if isinstance(pub, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def switch_data(
    active: dict[str, Any],
    *,
    archive_name: str,
    publication_revision: int,
    state_target: Path,
    home: Path,
) -> dict[str, Any]:
    """The configuration of the revision the switch writes (I-33)."""
    data = _suspended(dict(active), archive_name)
    pub = data.get("publication")
    pub = dict(pub) if isinstance(pub, dict) else {}
    pub["revision"] = publication_revision
    data["publication"] = pub
    # The restored databases take the place of the present ones: an
    # archive from another home names its own path.
    if backup.state_db_for(home, backup.sqlite_path_of(data)) != state_target:
        storage = data.get("storage")
        storage = dict(storage) if isinstance(storage, dict) else {}
        storage["sqlite_path"] = str(state_target)
        data["storage"] = storage
    return data


def _stage_revisions(
    z: zipfile.ZipFile,
    manifest: dict[str, Any],
    staging: Path,
    archive: Path,
) -> int:
    """Extract the archive's revisions under ``staging/config/revisions``; the active one."""
    from app.config.revisions import RevisionStore

    members: dict[str, str] = manifest["members"]
    for member, digest in members.items():
        if member.startswith(backup.REVISIONS_PREFIX):
            _copy_member(z, member, staging / member, digest)
    store = RevisionStore(staging)
    numbers = store.numbers()
    active = manifest.get("config_revision")
    if not isinstance(active, int) or active not in numbers:
        raise AppError("backup_invalid", f"{archive.name}: its active revision is not in it")
    for number in numbers:
        try:
            store.read(number)  # each file against its manifest
        except AppError as exc:
            raise AppError(
                "backup_invalid", f"{archive.name}: revision {number}: {exc.message}"
            ) from None
    return active


def _stage_single_revision(
    z: zipfile.ZipFile, manifest: dict[str, Any], staging: Path, archive: Path
) -> int:
    """An archive with one configuration file: it becomes a revision.

    A format-1 archive of L6-b names its revision; an older one (a
    configuration file of before the revisions) becomes revision 1.
    """
    from app.config.revisions import (
        CONFIG_FILE,
        MANIFEST_FILE,
        RevisionInfo,
        _write_new_file,
        sha256_bytes,
    )

    number = int(manifest.get("config_revision") or 1)
    body = z.read(backup.CONFIG_MEMBER)
    data = _yaml_mapping(body, f"{archive.name}: its configuration")
    raw_pub = data.get("publication")
    pub: dict[str, Any] = raw_pub if isinstance(raw_pub, dict) else {}
    info = RevisionInfo(
        revision=number,
        created_at=str(manifest.get("created_at") or _now()),
        origin="restore",
        reason=f"restored from {archive.name}",
        key_id=None,
        sha256=sha256_bytes(body),
        publication_revision=pub.get("revision") if isinstance(pub.get("revision"), int) else None,
        publication_status=pub.get("status") if isinstance(pub.get("status"), str) else None,
    )
    directory = staging / "config" / "revisions" / str(number)
    directory.mkdir(parents=True, mode=0o700)
    _write_new_file(directory / CONFIG_FILE, body)
    _write_new_file(directory / MANIFEST_FILE, json.dumps(info.as_dict(), indent=2).encode())
    return number


def _stage_legacy(
    z: zipfile.ZipFile,
    manifest: dict[str, Any],
    staging: Path,
    layout: backup.Layout,
) -> None:
    """The configuration file of an update's own backup, older than the revisions.

    The file on disk, unchanged since the backup (or its ``.imported``
    copy), is kept as is: it may hold a secret written by hand, which the
    archive does not.
    """
    from app.config.revisions import IMPORTED_SUFFIX, RevisionStore, _write_new_file

    store = RevisionStore(layout.home)
    expected = manifest.get("config_sha256")
    body = z.read(backup.CONFIG_MEMBER)
    for candidate in (
        store.legacy_path,
        store.legacy_path.with_name(store.legacy_path.name + IMPORTED_SUFFIX),
    ):
        if expected and candidate.is_file() and backup.sha256_file(candidate) == expected:
            body = candidate.read_bytes()
            break
    target = staging / backup.CONFIG_MEMBER
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    _write_new_file(target, body)


def _clean_leftovers(paths: Paths) -> None:
    """Staging directories no pending restore names (an interrupted preparation)."""
    pending = _read_json(paths.pending)
    keep = pending.get("staged") if pending else None
    with contextlib.suppress(FileNotFoundError):
        for name in os.listdir(paths.root):
            if (
                name.startswith(STAGING_PREFIX)
                or (name.startswith(STAGED_PREFIX) and name != keep)
                or (name.startswith(".") and name.endswith(".tmp"))
            ):
                _remove_path(paths.root / name)


def _staging_error(archive: Path, exc: OSError) -> AppError:
    return AppError(
        "restore_staging_failed",
        f"Staging {archive.name} failed ({type(exc).__name__}: {exc.strerror or exc}): "
        "nothing Silene serves was changed.",
        {"backup": archive.name, "cause": type(exc).__name__},
        status_code=500,
    )


def prepare(
    archive: Path,
    home: Path,
    *,
    rollback: bool = False,
    free: Callable[[Path], int] = backup.free_bytes,
    on_backup: Callable[[Path], None] | None = None,
) -> dict[str, Any]:
    """Check, back up the present, and stage ``archive``; return the pending record.

    Changes nothing Silene serves. ``rollback``: an update's own backup
    (I-19 exemption): no backup before, no suspension, no new revision.
    """
    paths = Paths(home)
    with _locked(paths):
        if paths.journal.exists() or paths.pending.exists():
            raise AppError(
                "restore_pending",
                "A restore is already prepared: cancel it, or restart Silene to apply it, "
                "before preparing another one",
                {"pending": (_read_json(paths.pending) or {}).get("archive")},
                status_code=409,
            )
        _clean_leftovers(paths)
        layout = backup.Layout.of(home)
        manifest = backup.verify(archive)
        _check_schemas(archive, manifest)
        members: dict[str, str] = manifest["members"]
        _check_devices(paths, layout)
        has_revisions = any(m.startswith(backup.REVISIONS_PREFIX) for m in members)
        legacy = backup.CONFIG_MEMBER in members and manifest.get("config_revision") is None
        if not has_revisions and backup.CONFIG_MEMBER not in members and not rollback:
            raise AppError(
                "backup_without_configuration",
                f"{archive.name} holds no configuration: a restore would leave the present "
                "one serving the restored data. Nothing was changed.",
                status_code=409,
            )
        take_backup = not rollback and _has_data(layout)
        _check_room(paths, archive, layout, with_backup=take_backup, free=free)
        identity = backup.installation_id(home)
        # An uploaded archive is another installation's, whatever id its
        # manifest claims: its secret names are never this one's (OPS-01).
        uploaded = backup.is_uploaded(archive)
        pre_restore: Path | None = None
        if take_backup:
            pre_restore = backup.create(
                layout,
                label=None,
                kind="pre-restore",
                free=free,
                extra={"reason": "pre-restore", "restoring": archive.name},
                space_code="restore_insufficient_space",
            )
            backup.prune(layout.backups_dir)
            if on_backup is not None:
                on_backup(pre_restore)
            _checkpoint("backup")
        restore_id = _secrets.token_hex(6)
        staging = paths.root / f"{STAGING_PREFIX}{restore_id}"
        os.mkdir(staging, 0o700)
        try:
            config_kind = "none"
            active: int | None = None
            with zipfile.ZipFile(archive) as z:
                for member in (backup.STATE_MEMBER, backup.MIRROR_MEMBER):
                    if member in members:
                        _copy_member(z, member, staging / "db" / member, members[member])
                _checkpoint("databases")
                if has_revisions:
                    active = _stage_revisions(z, manifest, staging, archive)
                    config_kind = "revisions"
                elif legacy and rollback:
                    # An update's own backup, the version it goes back to
                    # older than the revisions: its file, as it was.
                    _stage_legacy(z, manifest, staging, layout)
                    config_kind = "legacy"
                elif backup.CONFIG_MEMBER in members:
                    active = _stage_single_revision(z, manifest, staging, archive)
                    config_kind = "revisions"
            if active is not None:
                from app.config.revisions import RevisionStore

                data = RevisionStore(staging).load_data(active)
                if not rollback:
                    data = switch_data(
                        data,
                        archive_name=archive.name,
                        publication_revision=_publication_revision(data) + 1,
                        state_target=layout.state_db,
                        home=home,
                    )
                _validate_config(data, archive)
            _write_json(staging / ARCHIVE_MANIFEST, manifest)
            _checkpoint("config")
            staged = paths.root / f"{STAGED_PREFIX}{restore_id}"
            os.rename(staging, staged)
            _fsync_dir(paths.root)
            _checkpoint("staged")
        except BaseException as exc:
            _remove_path(staging)
            if isinstance(exc, OSError):
                raise _staging_error(archive, exc) from exc
            raise
        created = manifest.get("created_at")
        record: dict[str, Any] = {
            "format": JOURNAL_FORMAT,
            "id": restore_id,
            "staged": staged.name,
            "archive": archive.name,
            "archive_sha256": backup.sha256_file(archive),
            "backup_created_at": created if isinstance(created, str) else None,
            "backup_kind": manifest.get("kind"),
            "silene_version": manifest.get("silene_version"),
            "prepared_at": _now(),
            "pre_restore_backup": pre_restore.name if pre_restore is not None else None,
            "rollback": rollback,
            "uploaded": uploaded,
            "same_installation": rollback
            or (not uploaded and manifest.get("installation_id") == identity),
            "config": config_kind,
            "active_revision": active,
            "mirror_included": backup.MIRROR_MEMBER in members,
            "publication": manifest.get("publication"),
            "oai_identity": manifest.get("oai_identity"),
            "secrets_omitted": manifest.get("secrets_omitted") or [],
        }
        try:
            _write_json(paths.pending, record)
        except BaseException as exc:
            _remove_path(staged)
            if isinstance(exc, OSError):
                raise _staging_error(archive, exc) from exc
            raise
        _checkpoint("pending")
        return record


def cancel(home: Path) -> dict[str, Any] | None:
    """Drop a prepared restore (before a start applied it); ``None`` if none.

    The record goes first: a crash leaves a staged directory, which the
    next preparation or start removes, never a restore half cancelled.
    """
    paths = Paths(home)
    with _locked(paths):
        if paths.journal.exists():
            raise AppError(
                "restore_switching",
                "The restore is being switched in: it can no longer be cancelled",
                status_code=409,
            )
        record = _read_json(paths.pending)
        if record is None:
            return None
        staged = paths.staged(str(record.get("staged")))
        os.unlink(paths.pending)
        _fsync_dir(paths.root)
        _remove_path(staged)
        return record


def acknowledge_failure(home: Path) -> dict[str, Any] | None:
    """Clear the incident of an abandoned restore; ``None`` if there was none."""
    paths = Paths(home)
    with _locked(paths):
        record = _read_json(paths.failed)
        if record is not None:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(paths.failed)
        return record


# ---------------------------------------------------------------------------
# The switch
# ---------------------------------------------------------------------------


@dataclass
class Outcome:
    """What a start did with a prepared restore."""

    status: str  # "restored" | "abandoned"
    archive: str
    revision: int | None = None
    publication: str | None = None
    replaced: str | None = None
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "archive": self.archive,
            "revision": self.revision,
            "publication": self.publication,
            "replaced": self.replaced,
            "error": self.error,
        }


def _plan(
    paths: Paths, record: dict[str, Any], layout: backup.Layout, attempt: int
) -> dict[str, Any]:
    """The journal: every move the switch makes, decided before the first one."""
    from app.config.revisions import ACTIVE_FILE, IMPORTED_SUFFIX, RevisionStore

    home = paths.home
    staged = paths.staged(str(record["staged"]))
    if not (staged / ARCHIVE_MANIFEST).is_file():
        raise _store_error(f"{staged} is not a complete staged restore")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    replaced = paths.root / f"{REPLACED_PREFIX}{stamp}-{record['id']}"
    current = RevisionStore(home)
    out: list[list[str]] = []
    into: list[list[str]] = []

    def move_out(path: Path, name: str) -> None:
        if os.path.lexists(path):
            out.append([str(path), str(replaced / name)])

    for member, target in layout.databases():
        move_out(target, f"db/{member}")
        for suffix in _SIDECARS:
            move_out(Path(f"{target}{suffix}"), f"db/{member}{suffix}")
    config_kind = record.get("config")
    if config_kind in {"revisions", "legacy"}:
        move_out(current.revisions_dir, "config/revisions")
        move_out(current.pointer_path, f"config/{ACTIVE_FILE}")
        # The file of before the revisions, if still there: never beside
        # restored revisions, never in place of a restored file.
        move_out(current.legacy_path, "config/silene.yaml")
        imported = current.legacy_path.with_name(current.legacy_path.name + IMPORTED_SUFFIX)
        move_out(imported, f"config/silene.yaml{IMPORTED_SUFFIX}")
    # Secrets the restored revisions cannot use as they are: not cited by
    # them, or cited but written by another installation (a homonym is
    # never someone else's credential, I-10).
    staged_store = RevisionStore(staged)
    cited: set[str] = set()
    if config_kind == "revisions":
        cited = staged_store.cited_secrets(staged_store.numbers())
    elif config_kind == "legacy":
        legacy_data = _yaml_mapping(
            (staged / backup.CONFIG_MEMBER).read_bytes(), "the configuration"
        )
        cited = set(backup.secret_names(legacy_data))
    same = bool(record.get("same_installation"))
    if config_kind in {"revisions", "legacy"}:
        for name in current._managed_secrets():
            if name not in cited or not same:
                move_out(current.secret_path(name), f"secrets/{name}")
    for member, target in layout.databases():
        source = staged / "db" / member
        if source.exists():
            into.append([str(source), str(target)])
    if config_kind == "revisions":
        into.append([str(staged / "config" / "revisions"), str(current.revisions_dir)])
    elif config_kind == "legacy":
        into.append([str(staged / backup.CONFIG_MEMBER), str(current.legacy_path)])

    revision: int | None = None
    pointer: int | None = None
    seed: str | None = None
    with contextlib.suppress(AppError):
        previous_pointer = current.pointer()
        seed = previous_pointer.seed_sha256 if previous_pointer is not None else None
    if config_kind == "revisions":
        archived = int(record["active_revision"])
        if record.get("rollback"):
            pointer = archived
        else:
            numbers = staged_store.numbers() + current.numbers()
            revision = max(numbers) + 1
            pointer = revision
    return {
        "format": JOURNAL_FORMAT,
        "id": record["id"],
        "archive": record["archive"],
        "attempt": attempt,
        "state": "switching",
        "started_at": _now(),
        "staged": str(staged),
        "replaced": str(replaced),
        "out": out,
        "in": into,
        "config": config_kind,
        "revision": revision,
        "pointer": pointer,
        "seed_sha256": seed,
    }


def _replaced_publication_revision(home: Path) -> int:
    """The publication revision the present configuration serves (0 if none)."""
    from app.config.revisions import RevisionStore

    store = RevisionStore(home)
    try:
        active = store.active_number()
        if active is None:
            if not store.legacy_path.is_file():
                return 0
            return _publication_revision(
                _yaml_mapping(store.legacy_path.read_bytes(), str(store.legacy_path))
            )
        info = store.info(active)
    except (AppError, OSError):
        return 0
    return info.publication_revision or 0


def _replaced_backend_url(home: Path) -> object:
    """The ``backend.url`` the present configuration reads (``None`` if unknown)."""
    from app.config.models import AppConfig
    from app.config.revisions import RevisionStore

    store = RevisionStore(home)
    try:
        active = store.active_number()
        if active is None:
            return None
        return AppConfig.model_validate(store.load_data(active)).backend.url
    except (AppError, OSError, ValueError):
        return None


def _credentials_carry(record: dict[str, Any], data: dict[str, Any], home: Path) -> bool:
    """Whether the restored revision may keep its stored-secret references.

    Only for an archive of this installation (not uploaded) that names
    the backend origin the replaced configuration reads: an ``*_env``
    variable holds this installation's credential for that backend, a
    secret file was written by it. Anything else (another installation,
    an upload, another origin, no configuration to compare with) and the
    credentials are to re-enter: never sent where they were not set for
    (audit C4, OPS-01; the revision is written as ``restore``, which the
    binding check of a reload does not repeat).
    """
    from app.config.credential_binding import same_backend_origin
    from app.config.models import AppConfig

    if not record.get("same_installation") or record.get("uploaded"):
        return False
    try:
        restored = AppConfig.model_validate(data).backend.url
    except ValueError:
        return False
    return same_backend_origin(restored, _replaced_backend_url(home))


def _write_switch_revision(
    journal: dict[str, Any], record: dict[str, Any], layout: backup.Layout
) -> None:
    """Revision ``journal["revision"]`` among the staged ones (step 2)."""
    from app.config.credential_binding import unbind_stored_credentials
    from app.config.revisions import (
        CONFIG_FILE,
        MANIFEST_FILE,
        STAGE_PREFIX,
        RevisionInfo,
        RevisionStore,
        _write_new_file,
        sha256_bytes,
    )

    number = int(journal["revision"])
    staged = Path(journal["staged"])
    store = RevisionStore(staged)
    active = int(record["active_revision"])
    data = store.load_data(active)
    publication_revision = (
        max(_publication_revision(data), _replaced_publication_revision(layout.home)) + 1
    )
    data = switch_data(
        data,
        archive_name=str(record["archive"]),
        publication_revision=publication_revision,
        state_target=layout.state_db,
        home=layout.home,
    )
    reason = f"restored from {record['archive']} (revision {active})"
    if not _credentials_carry(record, data, layout.home):
        data, unbound = unbind_stored_credentials(data, number)
        if unbound:
            reason += "; backend credentials to re-enter"
    body = yaml.safe_dump(data, sort_keys=False).encode("utf-8")
    raw_pub = data.get("publication")
    pub: dict[str, Any] = raw_pub if isinstance(raw_pub, dict) else {}
    info = RevisionInfo(
        revision=number,
        created_at=_now(),
        origin="restore",
        reason=reason,
        key_id=None,
        sha256=sha256_bytes(body),
        publication_revision=publication_revision,
        publication_status=str(pub.get("status") or "unpublished"),
    )
    work = store.config_dir / f"{STAGE_PREFIX}{_secrets.token_hex(6)}"
    os.mkdir(work, 0o700)
    _write_new_file(work / CONFIG_FILE, body)
    _write_new_file(work / MANIFEST_FILE, json.dumps(info.as_dict(), indent=2).encode())
    _fsync_dir(work)
    os.rename(work, store.revision_dir(number))
    _fsync_dir(store.revisions_dir)


def _undo(journal: dict[str, Any]) -> None:
    """Put the replaced state back, in reverse order; idempotent."""
    staged = Path(journal["staged"])
    for source, target in reversed(journal["in"]):
        src, dst = Path(source), Path(target)
        if os.path.lexists(dst) and not os.path.lexists(src):
            src.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.replace(dst, src)
    revision = journal.get("revision")
    config_dir = staged / "config"
    if revision is not None:
        _remove_path(config_dir / "revisions" / str(revision))
    with contextlib.suppress(FileNotFoundError):
        for name in os.listdir(config_dir):
            if name.startswith(".stage-"):
                _remove_path(config_dir / name)
    for source, target in reversed(journal["out"]):
        src, dst = Path(source), Path(target)
        if not os.path.lexists(dst):
            continue
        if os.path.lexists(src):
            # Only what the switch wrote can be there (the new pointer).
            if os.path.isdir(src) and not os.path.islink(src):
                os.replace(src, src.with_name(f"{src.name}.switch-{journal['id']}"))
            else:
                os.unlink(src)
        src.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.replace(dst, src)
    for target in {Path(t).parent for _, t in journal["out"]}:
        _fsync_dir(target)
    replaced = Path(journal["replaced"])
    # Empty once everything went back.
    for directory in sorted(
        (p for p in replaced.rglob("*") if p.is_dir()), key=lambda p: -len(p.parts)
    ):
        with contextlib.suppress(OSError):
            directory.rmdir()
    with contextlib.suppress(OSError):
        replaced.rmdir()


def _switch(paths: Paths, record: dict[str, Any], layout: backup.Layout, attempt: int) -> Outcome:
    from app.config.revisions import Pointer, RevisionStore

    journal = _plan(paths, record, layout, attempt)
    _write_json(paths.journal, journal)
    _checkpoint("journal")
    try:
        if journal["revision"] is not None:
            _write_switch_revision(journal, record, layout)
            _checkpoint("revision")
        replaced = Path(journal["replaced"])
        _private_dir(replaced)
        for source, target in journal["out"]:
            dst = Path(target)
            _private_dir(dst.parent)
            os.replace(source, dst)
            _checkpoint("out")
        _fsync_dir(replaced)
        for source, target in journal["in"]:
            dst = Path(target)
            dst.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.replace(source, dst)
            _fsync_dir(dst.parent)
            _checkpoint("in")
        if journal["pointer"] is not None:
            store = RevisionStore(layout.home)
            store._write_pointer(
                Pointer(
                    revision=int(journal["pointer"]),
                    seed_sha256=journal.get("seed_sha256"),
                    activated_at=_now(),
                )
            )
            _checkpoint("pointer")
        _write_json(paths.journal, {**journal, "state": "committed", "committed_at": _now()})
        _checkpoint("committed")
    except BaseException:
        _undo(journal)
        with contextlib.suppress(FileNotFoundError):
            os.unlink(paths.journal)
        raise
    return _finish(paths, {**journal, "state": "committed"})


def _publication_after(home: Path, journal: dict[str, Any]) -> str | None:
    from app.config.revisions import RevisionStore

    store = RevisionStore(home)
    pointer = journal.get("pointer")
    if pointer is None:
        if journal.get("config") != "legacy":
            return None
        with contextlib.suppress(AppError, OSError):
            pub = _yaml_mapping(store.legacy_path.read_bytes(), "the configuration").get(
                "publication"
            )
            status = pub.get("status", "unpublished") if isinstance(pub, dict) else None
            return status if isinstance(status, str) else "unpublished"
        return None
    with contextlib.suppress(AppError):
        return store.info(int(pointer)).publication_status
    return None


def _finish(paths: Paths, journal: dict[str, Any]) -> Outcome:
    """After the commit: clean up (idempotent)."""
    replaced = Path(journal["replaced"])
    outcome = Outcome(
        status="restored",
        archive=str(journal["archive"]),
        revision=journal.get("pointer"),
        publication=_publication_after(paths.home, journal),
        replaced=replaced.name,
    )
    _write_json(paths.last, {**outcome.as_dict(), "restored_at": _now()})
    with contextlib.suppress(FileNotFoundError):
        os.unlink(paths.pending)
    _remove_path(Path(journal["staged"]))
    # The previous replaced states: the last one is kept for a manual
    # undo, beside the pre-restore backup.
    with contextlib.suppress(FileNotFoundError):
        for name in os.listdir(paths.root):
            if name.startswith(REPLACED_PREFIX) and name != replaced.name:
                _remove_path(paths.root / name)
    with contextlib.suppress(FileNotFoundError):
        os.unlink(paths.failed)
    os.unlink(paths.journal)
    _fsync_dir(paths.root)
    _checkpoint("done")
    return outcome


def _abandon(paths: Paths, record: dict[str, Any] | None, error: str, attempts: int) -> Outcome:
    archive = str((record or {}).get("archive") or "unknown")
    _write_json(
        paths.failed,
        {
            "archive": archive,
            "failed_at": _now(),
            "attempts": attempts,
            "error": error[:500],
            "pre_restore_backup": (record or {}).get("pre_restore_backup"),
        },
    )
    if record is not None:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(paths.pending)
        with contextlib.suppress(AppError):
            _remove_path(paths.staged(str(record.get("staged"))))
    _fsync_dir(paths.root)
    return Outcome(status="abandoned", archive=archive, error=error[:500])


def _error_text(exc: BaseException) -> str:
    if isinstance(exc, AppError):
        return f"{exc.code}: {exc.message}"
    return f"{type(exc).__name__}: {exc}"[:500]


def apply_at_start(home: Path) -> Outcome | None:
    """Apply a prepared restore, or finish or undo an interrupted switch.

    ``None`` when there is nothing to do. Never opens a database. The
    caller holds no lock on the data; this takes the serving lock
    exclusively, so no other process of this home serves meanwhile.
    """
    from app.config.revisions import ServingLock

    paths = Paths(home)
    if not (paths.journal.exists() or paths.pending.exists()):
        return None
    serving = ServingLock(home / "config")
    if not serving.acquire(shared=False):
        raise AppError(
            "update_service_running",
            "Silene is serving this data directory: stop it, then start it again to apply "
            "the restore",
            {"home": str(home)},
            status_code=409,
        )
    try:
        with _locked(paths):
            return _apply_locked(paths)
    finally:
        serving.release()


def _apply_locked(paths: Paths) -> Outcome | None:
    attempt = 1
    journal = _read_json(paths.journal)
    record = _read_json(paths.pending)
    if journal is not None:
        if journal.get("state") == "committed":
            return _finish(paths, journal)
        _undo(journal)
        os.unlink(paths.journal)
        _fsync_dir(paths.root)
        previous = int(journal.get("attempt") or 1)
        if previous >= MAX_ATTEMPTS or record is None:
            return _abandon(
                paths,
                record,
                "the switch was interrupted twice; the previous state is kept",
                previous,
            )
        attempt = previous + 1
    if record is None:
        return None
    while True:
        try:
            layout = _layout_for_switch(paths.home)
            return _switch(paths, record, layout, attempt)
        except Exception as exc:  # undone by _switch: try once more, then give up
            if paths.journal.exists():
                # The undo itself failed: the next start undoes it again,
                # from the journal, before anything else.
                raise AppError(
                    "restore_undo_failed",
                    "Restoring failed and putting the previous state back failed too "
                    f"({_error_text(exc)}); the next start tries again.",
                    {"journal": str(paths.journal)},
                    status_code=500,
                ) from exc
            if attempt >= MAX_ATTEMPTS:
                return _abandon(paths, record, _error_text(exc), attempt)
            attempt += 1


def _layout_for_switch(home: Path) -> backup.Layout:
    """The present layout; its database paths by default if its configuration is unreadable."""
    try:
        return backup.Layout.of(home)
    except AppError:
        from app.config.revisions import RevisionStore

        return backup.Layout(
            home=home,
            config=RevisionStore(home).legacy_path,
            state_db=backup.state_db_for(home, None),
            mirror_db=backup.mirror_db_for(home),
        )


# ---------------------------------------------------------------------------
# Service stopped: prepare and switch at once
# ---------------------------------------------------------------------------


def service_stopped_locks(home: Path) -> tuple[Any, Any]:
    """The serving lock (exclusive) and the instance lock, or ``update_service_running``."""
    from app.config.revisions import ServingLock
    from app.store.environment import LOCK_FILE, InstanceLock, StoreUnavailable

    serving = ServingLock(home / "config")
    if not serving.acquire(shared=False):
        raise _running(home)
    instance = InstanceLock(home / LOCK_FILE)
    try:
        instance.acquire()
    except StoreUnavailable:
        serving.release()
        raise _running(home) from None
    return serving, instance


def _running(home: Path) -> AppError:
    return AppError(
        "update_service_running",
        "Silene is running on this data directory: stop the service before restoring "
        "(or prepare the restore from the console, applied at the next start).",
        {"home": str(home)},
        status_code=409,
    )


def is_serving(home: Path) -> bool:
    """Whether a Silene process serves ``home`` now (its serving lock is taken)."""
    from app.config.revisions import ServingLock

    lock = ServingLock(home / "config")
    if lock.acquire(shared=False):
        lock.release()
        return False
    return True


def restore_now(
    archive: Path,
    home: Path,
    *,
    rollback: bool = False,
    locked: bool = False,
    free: Callable[[Path], int] = backup.free_bytes,
) -> Outcome:
    """Prepare and switch at once, the service stopped (CLI, ``update apply``).

    ``locked``: the caller already holds the instance lock (a migration
    restoring its own backup). Raises :class:`AppError` when the archive is
    refused (nothing changed) or the switch was abandoned (the previous
    state is kept).
    """
    serving: Any = None
    instance: Any = None
    if not locked:
        serving, instance = service_stopped_locks(home)
    try:
        prepare(archive, home, rollback=rollback, free=free)
        paths = Paths(home)
        with _locked(paths):
            outcome = _apply_locked(paths)
    finally:
        if instance is not None:
            instance.release()
        if serving is not None:
            serving.release()
    if outcome is None or outcome.status != "restored":
        raise AppError(
            "restore_failed",
            f"Restoring {archive.name} failed twice and was abandoned: the previous state "
            f"is kept. Cause: {outcome.error if outcome else 'unknown'}",
            {"backup": archive.name},
            status_code=500,
        )
    return outcome


def mark_restored(home: Path, *, archive: str) -> dict[str, Any]:
    """Suspend the publication of a state put back by other means (I-19, I-33).

    ``install.sh --rollback`` puts a raw pre-upgrade copy back, then calls
    this (``silene update mark-restored``), the service stopped: a serving
    publication gets a new revision, ``suspended`` with the reason
    ``restored_from_backup: <archive>``; nothing else changes.
    """
    from app.config.revisions import RevisionNote, RevisionStore

    serving, instance = service_stopped_locks(home)
    try:
        store = RevisionStore(home)
        active = store.active_number()
        if active is None:
            legacy = store.legacy_path
            if not legacy.exists():
                return {"status": "marked", "publication": "unchanged", "revision": None}
            data = _yaml_mapping(legacy.read_bytes(), str(legacy))
            changed = _suspended(data, archive)
            if changed == data:
                return {"status": "marked", "publication": "unchanged", "revision": None}
            pub = dict(changed["publication"])
            pub["revision"] = _publication_revision(data) + 1
            changed["publication"] = pub
            from app.runtime_paths import write_private_file

            staged = legacy.with_name(f".{legacy.name}.{_secrets.token_hex(6)}.tmp")
            write_private_file(staged, yaml.safe_dump(changed, sort_keys=False))
            os.replace(staged, legacy)
            return {"status": "marked", "publication": "suspended", "revision": None}
        data = store.load_data(active)
        changed = _suspended(data, archive)
        if changed == data:
            return {"status": "marked", "publication": "unchanged", "revision": active}
        pub = dict(changed["publication"])
        pub["revision"] = _publication_revision(data) + 1
        changed["publication"] = pub
        info = store.commit(
            changed,
            {},
            expected=active,
            note=RevisionNote(reason=f"restored from {archive}", origin="restore"),
        )
        return {"status": "marked", "publication": "suspended", "revision": info.revision}
    finally:
        instance.release()
        serving.release()
