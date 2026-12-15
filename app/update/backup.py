"""Consistent ``.silene-backup`` archives (decisions I-10, I-12, I-33, I-34; OPS-04).

Format 2 (lot L6-c), a zip holding:

* ``manifest.json``: format version, Silene version, date, kind
  (``automatic`` or ``manual``), SHA-256 of each member,
  ``contains_secrets: false``, the schema versions found, the active
  configuration revision, the publication state, the OAI repository
  identity, the names (never the values) of the secrets left out, and the
  installation the archive comes from;
* ``state.sqlite3``: the state database (keys as hashes, sessions as
  hashes, jobs, import sources);
* ``mirror.sqlite3``: the mirror store, included by default
  (``include_mirror=False`` leaves it out);
* ``config/revisions/<n>/silene.yaml`` and ``manifest.json``: every kept
  configuration revision up to the active one (decision I-11), read under
  the revision store's lock;
* ``config/silene.yaml``: only for an installation older than the
  revisions, its configuration file, redacted.

Format 1 (L7-b, before the revisions) is still read: it held the
databases and one redacted ``config/silene.yaml``.

Databases are copied hot with SQLite's ``backup()`` API. Secrets are
never included (source credentials under ``SILENE_HOME/secrets``, the OAI
HMAC key, the CSRF and bootstrap keys under ``SILENE_HOME/data``); admin
and partner keys survive as hashes in the state database. A revision
never holds a secret (:meth:`ConfigManager.save` writes them apart); one
that would is redacted in the archive and marked so.

Backups live in ``SILENE_HOME/backups`` (0700), files 0600:

* ``auto-*``: taken by Silene (before a migration, before revision 1,
  before a restore: ``auto-pre-restore-*``); the last
  :data:`KEEP_AUTOMATIC` are kept;
* ``manual-*``: asked for by the operator; never deleted by Silene
  (decision I-34).

A backup is refused, before anything is written, when the disk lacks the
room for it and for the migration that may follow (the same computation
as I-12).
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import os
import re
import secrets as _secrets
import shutil
import sqlite3
import tempfile
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import yaml

from app import __version__
from app.errors import AppError

# Windows opens a descriptor in text mode unless asked: bytes would be
# rewritten (LF to CRLF), breaking digests and archives.
_O_BINARY = getattr(os, "O_BINARY", 0)

FORMAT_VERSION = 2
READABLE_FORMATS: frozenset[int] = frozenset({1, 2})
SUFFIX = ".silene-backup"
AUTO_PREFIX = "auto-"
MANUAL_PREFIX = "manual-"
PRE_RESTORE_PREFIX = "auto-pre-restore-"
KEEP_AUTOMATIC = 7
STATE_MEMBER = "state.sqlite3"
MIRROR_MEMBER = "mirror.sqlite3"
# The configuration file of an installation older than the revisions.
CONFIG_MEMBER = "config/silene.yaml"
REVISIONS_PREFIX = "config/revisions/"
MANIFEST_MEMBER = "manifest.json"
MARGIN_BYTES = 16 * 1024 * 1024
# The name of an archive Silene lists, downloads, restores or deletes:
# a plain file name in the backups directory, never a path.
NAME_RE = re.compile(r"^(auto|manual)-[A-Za-z0-9][A-Za-z0-9._-]{0,150}\.silene-backup$")
_STAMP_RE = re.compile(r"(\d{8}T\d{6}\d*Z)")
_REVISION_MEMBER_RE = re.compile(
    r"^config/revisions/([1-9][0-9]{0,9})/(silene\.yaml|manifest\.json)$"
)
INSTALLATION_FILE = "installation_id"

BackupKind = Literal["auto", "manual", "pre-restore"]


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

        ``update migrate`` and the restores must work on a configuration
        the current model refuses (a block renamed since, a value a newer
        version tightened): only ``storage.sqlite_path`` is read from the
        raw YAML, and the default stands when it is absent or not a
        string. A file that is not YAML, or not a mapping, is an
        :class:`AppError` (``update_config_unreadable``), never a
        traceback. No database is opened.

        The configuration is the active revision (decision I-31), else the
        ``config/silene.yaml`` of an installation older than the revisions.
        """
        from app.runtime_paths import get_home_dir

        return cls.of(get_home_dir())

    @classmethod
    def of(cls, home: Path) -> Layout:
        """:meth:`current` for ``home`` (default paths anchored there)."""
        from app.config.revisions import RevisionStore, current_config_file

        revision = RevisionStore(home).active_number()
        config = current_config_file(home)
        sqlite_path = raw_sqlite_path(config) if config.exists() else None
        return cls(
            home=home,
            config=config,
            state_db=state_db_for(home, sqlite_path),
            mirror_db=mirror_db_for(home),
            config_revision=revision,
        )

    @property
    def backups_dir(self) -> Path:
        return self.home / "backups"

    def databases(self) -> list[tuple[str, Path]]:
        return [(STATE_MEMBER, self.state_db), (MIRROR_MEMBER, self.mirror_db)]


def state_db_for(home: Path, sqlite_path: str | None) -> Path:
    """Where the state database of ``home`` is, as :func:`get_state_db_path` says."""
    from app.env import env
    from app.runtime_paths import DEFAULT_STATE_DB_RELATIVE

    override = env("STATE_DB_PATH")
    if override:
        return Path(override).expanduser()
    if sqlite_path:
        path = Path(sqlite_path).expanduser()
        if path.is_absolute():
            return path
        if path != DEFAULT_STATE_DB_RELATIVE:
            return home / path
    return home / DEFAULT_STATE_DB_RELATIVE


def mirror_db_for(home: Path) -> Path:
    """Where the mirror store of ``home`` is, as :func:`get_mirror_db_path` says."""
    from app.env import env
    from app.runtime_paths import DEFAULT_MIRROR_DB_RELATIVE

    override = env("MIRROR_DB_PATH")
    if override:
        return Path(override).expanduser()
    return home / DEFAULT_MIRROR_DB_RELATIVE


def raw_sqlite_path(config: Path) -> str | None:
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
    return sqlite_path_of(data)


def sqlite_path_of(data: dict[str, Any]) -> str | None:
    storage = data.get("storage")
    value = storage.get("sqlite_path") if isinstance(storage, dict) else None
    return value if isinstance(value, str) and value.strip() else None


def sha256_file(path: Path) -> str:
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
    """Room for the backup (copy, then zip) and for migrating in place (I-12)."""
    sizes = [_size(path) for _, path in layout.databases()]
    config = _size(layout.config)
    return 2 * (sum(sizes) + config) + max(sizes, default=0) + MARGIN_BYTES


def free_bytes(path: Path) -> int:
    """Free space where ``path`` is (its nearest existing parent)."""
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    return shutil.disk_usage(probe).free


def check_space(
    layout: Layout,
    free: Callable[[Path], int] = free_bytes,
    *,
    code: str = "update_insufficient_space",
) -> None:
    """Refuse, before anything is written, when the disk lacks room (I-12, I-34)."""
    layout.backups_dir.mkdir(parents=True, exist_ok=True)
    needed = required_bytes(layout)
    available = free(layout.backups_dir)
    if available < needed:
        what = (
            "the backup taken before migrating"
            if code == "update_insufficient_space"
            else "a backup (and the migration that may follow it)"
        )
        raise AppError(
            code,
            f"Not enough free disk space for {what}: "
            f"{needed // (1024 * 1024)} MiB needed, {available // (1024 * 1024)} MiB "
            f"available in {layout.backups_dir}. Nothing was changed.",
            {"required_bytes": needed, "available_bytes": available},
            status_code=507,
        )


def schema_version(conn: sqlite3.Connection) -> int:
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
            version = schema_version(dst)
        finally:
            dst.close()
    finally:
        src.close()
    return version


def _redacted(data: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    from app.config.manager import ConfigManager

    original = copy.deepcopy(data)
    ConfigManager.redact(data, mask=False)
    return data, data != original


def _redacted_config(path: Path) -> tuple[str, bool]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise AppError("configuration_error", f"{path} is not a YAML mapping")
    data, changed = _redacted(data)
    return yaml.safe_dump(data, sort_keys=False), changed


def _private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(path, 0o700)


def installation_id(home: Path, *, create: bool = True) -> str | None:
    """The identity of this installation's secrets (``data/installation_id``).

    An archive records it: restored on another installation, the secret
    file names its revisions cite are not this one's (decision I-10:
    credentials are asked again, never taken from a homonym).
    """
    from app.runtime_paths import write_private_file

    path = home / "data" / INSTALLATION_FILE
    with contextlib.suppress(OSError, UnicodeDecodeError):
        value = path.read_text(encoding="utf-8").strip()
        if re.fullmatch(r"[0-9a-f]{32}", value):
            return value
    if not create:
        return None
    value = _secrets.token_hex(16)
    write_private_file(path, value)
    return value


# Beside an archive brought from elsewhere (``POST /admin/v1/backups/upload``,
# the Maintenance page): its manifest, installation id included, is the
# uploader's word, never proof that it was made here (OPS-01, I-10).
UPLOADED_SUFFIX = ".uploaded"


def provenance_path(archive: Path) -> Path:
    """The mark that ``archive`` was uploaded (a hidden file beside it)."""
    return archive.with_name(f".{archive.name}{UPLOADED_SUFFIX}")


def mark_uploaded(archive: Path, *, uploaded_at: str) -> None:
    """Record that ``archive`` came from an upload, before it is kept."""
    from app.runtime_paths import write_private_file

    write_private_file(
        provenance_path(archive),
        json.dumps({"provenance": "uploaded", "uploaded_at": uploaded_at}),
    )


def is_uploaded(archive: Path) -> bool:
    """Whether ``archive`` was uploaded: any mark beside it counts (fail safe)."""
    return os.path.lexists(provenance_path(archive))


def stamp_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def archive_name(kind: BackupKind, label: str | None, stamp: str) -> str:
    safe = "".join(c if c.isalnum() or c in "-._" else "-" for c in (label or ""))[:60]
    safe = safe.strip(".-")
    tail = f"-{safe}" if safe else ""
    if kind == "manual":
        return f"{MANUAL_PREFIX}{stamp}{tail}{SUFFIX}"
    if kind == "pre-restore":
        return f"{PRE_RESTORE_PREFIX}{stamp}{tail}{SUFFIX}"
    return f"{AUTO_PREFIX}{stamp}{tail}{SUFFIX}"


def _publication_summary(data: dict[str, Any]) -> dict[str, Any]:
    pub = data.get("publication")
    pub = pub if isinstance(pub, dict) else {}
    oai = data.get("oai")
    oai = oai if isinstance(oai, dict) else {}
    return {
        "publication": {
            "status": pub.get("status") if isinstance(pub.get("status"), str) else None,
            "revision": pub.get("revision") if isinstance(pub.get("revision"), int) else None,
        },
        "oai_identity": {
            "enabled": bool(oai.get("enabled")),
            "repository_name": oai.get("repository_name"),
            "repository_identifier": oai.get("repository_identifier"),
            "admin_email": oai.get("admin_email"),
        },
    }


def secret_names(data: dict[str, Any]) -> list[str]:
    from app.config.revisions import SECRET_FIELDS

    backend = data.get("backend")
    auth = backend.get("auth") if isinstance(backend, dict) else None
    if not isinstance(auth, dict):
        return []
    names = [auth.get(f) for f in SECRET_FIELDS]
    return [n for n in names if isinstance(n, str)]


def _add_revisions(
    layout: Layout, work: Path, members: dict[str, str], manifest: dict[str, Any]
) -> None:
    """Copy every kept revision up to the active one, under the store's lock."""
    from app.config.revisions import CONFIG_FILE, MANIFEST_FILE, RevisionInfo, RevisionStore

    store = RevisionStore(layout.home)
    with store.locked():
        active = store.active_number()
        if active is None:
            return
        pointer = store.pointer()
        numbers = [n for n in store.numbers() if n <= active]
        kept: list[int] = []
        skipped: list[int] = []
        omitted: set[str] = set()
        redacted_any = False
        for number in numbers:
            try:
                body, info = store.read(number)
                data = yaml.safe_load(body.decode("utf-8")) or {}
                if not isinstance(data, dict):
                    raise ValueError(number)
            except (AppError, ValueError, UnicodeDecodeError, yaml.YAMLError):
                if number == active:
                    raise
                skipped.append(number)
                continue
            data, redacted = _redacted(data)
            if redacted:
                # A revision with an inline secret (written by hand): the
                # archive holds it redacted, its manifest's digest adjusted.
                body = yaml.safe_dump(data, sort_keys=False).encode("utf-8")
                info = RevisionInfo.from_dict(
                    {**info.as_dict(), "sha256": hashlib.sha256(body).hexdigest()}
                )
                redacted_any = True
            directory = work / "config" / "revisions" / str(number)
            directory.mkdir(parents=True)
            (directory / CONFIG_FILE).write_bytes(body)
            (directory / MANIFEST_FILE).write_text(json.dumps(info.as_dict(), indent=2))
            for name in (CONFIG_FILE, MANIFEST_FILE):
                member = f"{REVISIONS_PREFIX}{number}/{name}"
                members[member] = sha256_file(directory / name)
            omitted.update(secret_names(data))
            kept.append(number)
            if number == active:
                manifest.update(_publication_summary(data))
                manifest["config_sha256"] = hashlib.sha256(body).hexdigest()
        manifest["config_revision"] = active
        manifest["config_revisions"] = kept
        manifest["config_revisions_skipped"] = skipped
        manifest["config_redacted"] = redacted_any
        manifest["seed_sha256"] = pointer.seed_sha256 if pointer is not None else None
        manifest["secrets_omitted"] = sorted(omitted)


def create(
    layout: Layout,
    *,
    label: str | None,
    kind: BackupKind = "auto",
    include_mirror: bool = True,
    free: Callable[[Path], int] = free_bytes,
    extra: dict[str, Any] | None = None,
    space_code: str = "update_insufficient_space",
) -> Path:
    """Write a backup of ``layout`` and return its path."""
    _private_dir(layout.backups_dir)
    check_space(layout, free, code=space_code)
    stamp = stamp_now()
    target = layout.backups_dir / archive_name(kind, label, stamp)
    members: dict[str, str] = {}
    manifest: dict[str, Any] = {
        "format_version": FORMAT_VERSION,
        "silene_version": __version__,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "contains_secrets": False,
        "kind": "manual" if kind == "manual" else "automatic",
        "label": label,
        "installation_id": installation_id(layout.home),
        "schema_versions": {},
        "mirror_included": False,
        "config_revision": None,
        "config_revisions": [],
        "config_sha256": None,
        "config_redacted": False,
        "secrets_omitted": [],
        **(extra or {}),
    }
    with tempfile.TemporaryDirectory(dir=layout.backups_dir, prefix=".tmp-") as tmp:
        work = Path(tmp)
        for member, source in layout.databases():
            if member == MIRROR_MEMBER and not include_mirror:
                continue
            if source.exists():
                copied = work / member
                manifest["schema_versions"][member] = _copy_database(source, copied)
                members[member] = sha256_file(copied)
        manifest["mirror_included"] = MIRROR_MEMBER in members
        if layout.config_revision is not None:
            _add_revisions(layout, work, members, manifest)
        elif layout.config.exists():
            text, redacted = _redacted_config(layout.config)
            (work / "config").mkdir()
            (work / CONFIG_MEMBER).write_text(text, encoding="utf-8")
            members[CONFIG_MEMBER] = sha256_file(work / CONFIG_MEMBER)
            data = yaml.safe_load(text) or {}
            manifest.update(_publication_summary(data if isinstance(data, dict) else {}))
            # Of the file as it is on disk: an unchanged file is kept as is.
            manifest["config_sha256"] = sha256_file(layout.config)
            manifest["config_redacted"] = redacted
            manifest["secrets_omitted"] = secret_names(data if isinstance(data, dict) else {})
        manifest["members"] = members
        archive = work / "archive.zip"
        fd = os.open(archive, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, 0o600)
        with os.fdopen(fd, "wb") as handle, zipfile.ZipFile(handle, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(MANIFEST_MEMBER, json.dumps(manifest, indent=2))
            for member in members:
                z.write(work / member, member)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(archive, target)
    return target


def _invalid(path: Path, why: str) -> AppError:
    return AppError(
        "backup_invalid", f"{path.name} cannot be restored: {why}", {"backup": path.name}
    )


def _safe_member(name: str) -> bool:
    if name in {STATE_MEMBER, MIRROR_MEMBER, CONFIG_MEMBER}:
        return True
    return _REVISION_MEMBER_RE.match(name) is not None


def read_manifest(path: Path) -> dict[str, Any]:
    """The manifest alone, checked for shape (members not read)."""
    try:
        with zipfile.ZipFile(path) as z:
            manifest = json.loads(z.read(MANIFEST_MEMBER))
    except (OSError, KeyError, ValueError, zipfile.BadZipFile) as exc:
        raise _invalid(path, f"unreadable archive ({type(exc).__name__})") from None
    return _check_manifest(path, manifest)


def _check_manifest(path: Path, manifest: object) -> dict[str, Any]:
    if not isinstance(manifest, dict):
        raise _invalid(path, "the manifest is not an object")
    version = manifest.get("format_version")
    if not isinstance(version, int) or isinstance(version, bool) or version > FORMAT_VERSION:
        raise _invalid(path, f"format {version!r} is newer than this Silene reads")
    if version not in READABLE_FORMATS:
        raise _invalid(path, f"format {version!r} is not one this Silene reads")
    members = manifest.get("members")
    if not isinstance(members, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in members.items()
    ):
        raise _invalid(path, "the manifest lists no members")
    if manifest.get("contains_secrets") is not False:
        raise _invalid(path, "it does not declare itself free of secrets")
    unsafe = [m for m in members if not _safe_member(m)]
    if unsafe:
        raise _invalid(path, f"unexpected member {unsafe[0][:80]!r}")
    return manifest


def verify(path: Path) -> dict[str, Any]:
    """Check the archive's integrity (every member against its SHA-256); return its manifest."""
    try:
        with zipfile.ZipFile(path) as z:
            manifest = _check_manifest(path, json.loads(z.read(MANIFEST_MEMBER)))
            names = set(z.namelist())
            extra = names - set(manifest["members"]) - {MANIFEST_MEMBER}
            if extra:
                raise _invalid(path, f"member {sorted(extra)[0][:80]!r} is not in the manifest")
            for member, expected in manifest["members"].items():
                digest = hashlib.sha256()
                with z.open(member) as handle:
                    while chunk := handle.read(1 << 20):
                        digest.update(chunk)
                if digest.hexdigest() != expected:
                    raise _invalid(path, f"{member} does not match its checksum")
    except AppError:
        raise
    except (OSError, KeyError, ValueError, zipfile.BadZipFile) as exc:
        raise _invalid(path, f"unreadable archive ({type(exc).__name__})") from None
    return manifest


def stamp_of(name: str) -> str:
    """The UTC stamp in an archive's name (sorting key), or ``""``."""
    found = _STAMP_RE.search(name)
    return found.group(1) if found else ""


def prune(directory: Path, keep: int = KEEP_AUTOMATIC) -> list[Path]:
    """Delete the automatic backups beyond the ``keep`` most recent.

    Manual backups (``manual-*``) are never touched (decision I-34).
    """
    automatic = sorted(
        directory.glob(f"{AUTO_PREFIX}*{SUFFIX}"), key=lambda p: (stamp_of(p.name), p.name)
    )
    removed = automatic[:-keep] if keep > 0 else automatic
    for old in removed:
        with contextlib.suppress(FileNotFoundError):
            old.unlink()
    return removed
