"""Versioned configuration: immutable revisions and an atomic pointer.

Spec V1 OPS-01 and TST-17; decisions I-11, I-31 and I-32 (lot L6-b).

Layout, under ``SILENE_HOME``::

    config/active.json              the pointer: {"revision": n, "seed_sha256": ...}
    config/revisions/<n>/silene.yaml    the configuration, no secret in it
    config/revisions/<n>/manifest.json  date, key_id, reason, origin, SHA-256,
                                        publication revision, secrets written
    secrets/backend_password.<n>    a secret written with revision n (0600)

The revision the pointer names *is* the configuration (I-31): nothing
else is read. A revision is never changed once written; a new secret is
written under a name suffixed with the revision that introduced it and is
never overwritten (OPS-01).

Writing revision ``n`` (:meth:`RevisionStore.commit`), under an exclusive
lock on ``config/.lock`` and only if the pointer still names the
revision the change was prepared from (compare-and-swap):

1. each new secret: a temporary file, fsync, renamed to its final name;
2. ``silene.yaml`` and ``manifest.json`` in a staging directory
   ``config/.stage-*``, each fsynced;
3. the staging directory renamed to ``config/revisions/<n>``;
4. the pointer: ``config/.active.json.tmp`` fsynced, then ``os.replace``
   onto ``config/active.json`` (atomic on POSIX and Windows, no symlink).

A crash before step 4 leaves the previous revision active and complete;
what was written for ``n`` is an orphan, removed by :meth:`recover` at the
next start (or the next commit). A crash after it leaves ``n`` active and
complete: every file it needs was in place before the pointer moved.

The last :data:`KEEP_REVISIONS` revisions are kept; a secret Silene wrote
is deleted once no kept revision cites it. Directories are 0700, files
0600, and a symbolic link anywhere under ``config/`` or ``secrets/`` is
refused, never followed. The seed file (``SILENE_CONFIG_SEED``) is not
part of the store: it is read by :mod:`app.config.seed`.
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
import stat
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import IO, Any, Literal

import yaml

from app.errors import AppError

# Windows opens a descriptor in text mode unless asked: bytes would be
# rewritten (LF to CRLF), breaking digests and archives.
_O_BINARY = getattr(os, "O_BINARY", 0)

KEEP_REVISIONS = 20
CONFIG_FILE = "silene.yaml"
MANIFEST_FILE = "manifest.json"
ACTIVE_FILE = "active.json"
REVISIONS_DIR = "revisions"
LOCK_FILE = ".lock"
SERVING_LOCK_FILE = ".serving.lock"
STAGE_PREFIX = ".stage-"
POINTER_FORMAT = 1
# The configuration file of an installation older than L6-b (I-31).
LEGACY_FILE = "silene.yaml"
IMPORTED_SUFFIX = ".imported"

# Secret files Silene writes and may delete: the fixed names of earlier
# versions and the per-revision names. Any other ``*_file`` is the
# operator's and is never deleted.
SECRET_FIELDS: dict[str, str] = {
    "password_file": "backend_password",
    "token_file": "backend_token",
}
MANAGED_SECRET_RE = re.compile(r"^backend_(password|token)(\.[1-9][0-9]{0,9})?$")
_SECRET_TMP_RE = re.compile(r"^\.backend_(password|token)\.[0-9]+\.[0-9a-f]+\.tmp$")
_NUMBER_RE = re.compile(r"^[1-9][0-9]{0,9}$")

Origin = Literal["init", "legacy", "seed", "import", "change", "rollback", "restore"]
# Revisions whose content comes from a file on the server (a revision, the
# seed, a file named on the command line), not from a request: the
# credentials stored with it were set for its own backend.
SERVER_FILE_ORIGINS: frozenset[str] = frozenset(
    {"init", "legacy", "seed", "import", "rollback", "restore"}
)
LOCK_TIMEOUT_SECONDS = 30.0


def _checkpoint(step: str) -> None:
    """Between two write steps of :meth:`RevisionStore.commit`.

    Does nothing. Named so the crash test (TST-17) can stop a real
    process at each step and check what a restart finds.
    """


class RevisionStoreError(AppError):
    """The revision store is not in a state Silene can trust: never guessed."""

    def __init__(self, message: str, details: dict[str, object] | None = None) -> None:
        super().__init__("config_store_invalid", message, details or {}, status_code=500)


def conflict() -> AppError:
    return AppError(
        "conflict",
        "The configuration changed while this change was being prepared; reload it and try again",
        status_code=409,
    )


@dataclass(frozen=True)
class RevisionNote:
    """Why a revision is written, and by whom (its manifest)."""

    reason: str = "configuration change"
    origin: Origin = "change"
    key_id: str | None = None
    # SHA-256 of the file imported (legacy file, seed, named file).
    source_sha256: str | None = None
    # A rollback: the revision whose content this one takes (I-32).
    rollback_of: int | None = None
    # The seed's digest to record as imported (I-31); ``None`` keeps the
    # pointer's.
    seed_sha256: str | None = None

    @property
    def from_server_file(self) -> bool:
        return self.origin in SERVER_FILE_ORIGINS


@dataclass(frozen=True)
class RevisionInfo:
    """A revision's manifest."""

    revision: int
    created_at: str
    origin: str
    reason: str
    key_id: str | None
    sha256: str
    publication_revision: int | None
    publication_status: str | None
    source_sha256: str | None = None
    rollback_of: int | None = None
    secrets: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, object]:
        return {
            "revision": self.revision,
            "created_at": self.created_at,
            "origin": self.origin,
            "reason": self.reason,
            "key_id": self.key_id,
            "sha256": self.sha256,
            "publication_revision": self.publication_revision,
            "publication_status": self.publication_status,
            "source_sha256": self.source_sha256,
            "rollback_of": self.rollback_of,
            "secrets": list(self.secrets),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RevisionInfo:
        def _opt_int(value: object) -> int | None:
            return value if isinstance(value, int) and not isinstance(value, bool) else None

        def _opt_str(value: object) -> str | None:
            return value if isinstance(value, str) else None

        revision = data.get("revision")
        sha = data.get("sha256")
        if not isinstance(revision, int) or not isinstance(sha, str):
            raise ValueError("manifest without revision or sha256")
        secrets = data.get("secrets") or []
        return cls(
            revision=revision,
            created_at=str(data.get("created_at") or ""),
            origin=str(data.get("origin") or "change"),
            reason=str(data.get("reason") or ""),
            key_id=_opt_str(data.get("key_id")),
            sha256=sha,
            publication_revision=_opt_int(data.get("publication_revision")),
            publication_status=_opt_str(data.get("publication_status")),
            source_sha256=_opt_str(data.get("source_sha256")),
            rollback_of=_opt_int(data.get("rollback_of")),
            secrets=tuple(str(s) for s in secrets if isinstance(s, str)),
        )


@dataclass(frozen=True)
class Pointer:
    """``config/active.json``."""

    revision: int
    seed_sha256: str | None = None
    activated_at: str | None = None


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _fsync_dir(path: Path) -> None:
    """Make a rename in ``path`` durable (no directory handle on Windows)."""
    if sys.platform.startswith("win"):
        return
    fd = os.open(path, os.O_RDONLY | _O_BINARY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write_new_file(path: Path, data: bytes) -> None:
    """Create ``path`` (0600, never through a link, never an existing file)."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags | _O_BINARY, 0o600)
    try:
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            view = view[written:]
        os.fsync(fd)
    finally:
        os.close(fd)


def _read_file(path: Path) -> bytes:
    """Read ``path``, refusing a symbolic link."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        raise
    if stat.S_ISLNK(info.st_mode):
        raise RevisionStoreError(
            f"{path} is a symbolic link: Silene does not follow links in its configuration store",
            {"path": str(path)},
        )
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | _O_BINARY)
    with os.fdopen(fd, "rb") as handle:
        return handle.read()


def _private_dir(path: Path) -> None:
    """``path`` as a real 0700 directory: created if needed, never a link."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        path.mkdir(parents=True, exist_ok=True)
        info = os.lstat(path)
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise RevisionStoreError(
            f"{path} is not a directory (a symbolic link?): Silene does not follow links "
            "in its configuration store",
            {"path": str(path)},
        )
    with contextlib.suppress(OSError):
        os.chmod(path, stat.S_IRWXU)


def _refuse_link(path: Path) -> None:
    with contextlib.suppress(FileNotFoundError):
        if stat.S_ISLNK(os.lstat(path).st_mode):
            raise RevisionStoreError(
                f"{path} is a symbolic link: Silene does not follow links in its "
                "configuration store",
                {"path": str(path)},
            )


# ---------------------------------------------------------------------------
# File locks
# ---------------------------------------------------------------------------


def _try_lock(handle: IO[Any], *, shared: bool) -> bool:
    if sys.platform.startswith("win"):
        import msvcrt

        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)  # type: ignore[attr-defined]
        except OSError:
            return False
        return True
    import fcntl

    mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
    try:
        fcntl.flock(handle.fileno(), mode | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _unlock(handle: IO[Any]) -> None:
    if sys.platform.startswith("win"):
        import msvcrt

        handle.seek(0)
        with contextlib.suppress(OSError):
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)  # type: ignore[attr-defined]
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _open_lock(path: Path) -> IO[Any]:
    _refuse_link(path)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | _O_BINARY, 0o600)
    return os.fdopen(fd, "r+b")


class ServingLock:
    """Held by every serving process of a home: the CLI writes only without one.

    A server holds it shared for its life (several workers may); ``silene
    config rollback|import`` takes it exclusively and is refused while
    any server runs (on Windows, where locks are exclusive, one server).
    """

    def __init__(self, config_dir: Path) -> None:
        self.path = config_dir / SERVING_LOCK_FILE
        self._handle: IO[Any] | None = None

    @property
    def held(self) -> bool:
        return self._handle is not None

    def acquire(self, *, shared: bool) -> bool:
        if self._handle is not None:
            return True
        _private_dir(self.path.parent)
        handle = _open_lock(self.path)
        if not _try_lock(handle, shared=shared):
            handle.close()
            return False
        self._handle = handle
        return True

    def release(self) -> None:
        handle, self._handle = self._handle, None
        if handle is not None:
            try:
                _unlock(handle)
            finally:
                handle.close()


# ---------------------------------------------------------------------------
# The store
# ---------------------------------------------------------------------------


class RevisionStore:
    """Revisions of one ``SILENE_HOME`` (see the module docstring)."""

    def __init__(self, home: Path, *, keep: int = KEEP_REVISIONS) -> None:
        self.home = home
        self.config_dir = home / "config"
        self.revisions_dir = self.config_dir / REVISIONS_DIR
        self.secrets_dir = home / "secrets"
        self.keep = keep

    # -- paths -----------------------------------------------------------
    @property
    def pointer_path(self) -> Path:
        return self.config_dir / ACTIVE_FILE

    @property
    def legacy_path(self) -> Path:
        return self.config_dir / LEGACY_FILE

    def revision_dir(self, number: int) -> Path:
        return self.revisions_dir / str(number)

    def config_path(self, number: int) -> Path:
        return self.revision_dir(number) / CONFIG_FILE

    # -- lock ------------------------------------------------------------
    @contextlib.contextmanager
    def locked(self, timeout: float = LOCK_TIMEOUT_SECONDS) -> Iterator[None]:
        """The writers' lock (``config/.lock``), across processes."""
        _private_dir(self.config_dir)
        handle = _open_lock(self.config_dir / LOCK_FILE)
        try:
            deadline = time.monotonic() + timeout
            while not _try_lock(handle, shared=False):
                if time.monotonic() > deadline:
                    raise AppError(
                        "config_locked",
                        "Another process is writing the configuration; try again",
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

    # -- reading ---------------------------------------------------------
    def pointer(self) -> Pointer | None:
        """The active revision, or ``None`` when there is none yet.

        A pointer that cannot be read, or that names a revision that is
        not there, is an error: never a silent start on defaults.
        """
        _refuse_link(self.config_dir)
        try:
            raw = _read_file(self.pointer_path)
        except FileNotFoundError:
            if self.numbers():
                raise RevisionStoreError(
                    f"{self.pointer_path} is missing although revisions exist: restore "
                    "it (or a backup) rather than let Silene guess the active one",
                    {"path": str(self.pointer_path)},
                ) from None
            return None
        try:
            data = json.loads(raw)
            number = data["revision"]
            # 0: the first revision was being written (see :meth:`commit`).
            if not isinstance(number, int) or isinstance(number, bool) or number < 0:
                raise ValueError(number)
        except (ValueError, KeyError, TypeError):
            raise RevisionStoreError(
                f"{self.pointer_path} cannot be read", {"path": str(self.pointer_path)}
            ) from None
        seed = data.get("seed_sha256")
        activated = data.get("activated_at")
        return Pointer(
            revision=number,
            seed_sha256=seed if isinstance(seed, str) else None,
            activated_at=activated if isinstance(activated, str) else None,
        )

    def active_number(self) -> int | None:
        pointer = self.pointer()
        return pointer.revision if pointer is not None and pointer.revision > 0 else None

    def numbers(self) -> list[int]:
        """Revision numbers on disk (complete or not), ascending."""
        _refuse_link(self.revisions_dir)
        try:
            names = os.listdir(self.revisions_dir)
        except FileNotFoundError:
            return []
        return sorted(int(n) for n in names if _NUMBER_RE.match(n))

    def read(self, number: int) -> tuple[bytes, RevisionInfo]:
        """The configuration file and manifest of ``number``, checked."""
        directory = self.revision_dir(number)
        _refuse_link(self.revisions_dir)
        _refuse_link(directory)
        try:
            body = _read_file(directory / CONFIG_FILE)
            info = RevisionInfo.from_dict(json.loads(_read_file(directory / MANIFEST_FILE)))
        except FileNotFoundError:
            raise AppError(
                "not_found",
                f"No configuration revision {number}",
                {"revision": number},
                status_code=404,
            ) from None
        except (ValueError, TypeError):
            raise RevisionStoreError(
                f"The manifest of revision {number} cannot be read", {"revision": number}
            ) from None
        if info.revision != number or sha256_bytes(body) != info.sha256:
            raise RevisionStoreError(
                f"Revision {number} does not match its manifest (altered on disk?)",
                {"revision": number},
            )
        return body, info

    def load_data(self, number: int) -> dict[str, Any]:
        body, _ = self.read(number)
        data = yaml.safe_load(body.decode("utf-8")) or {}
        if not isinstance(data, dict):
            raise RevisionStoreError(f"Revision {number} is not a YAML mapping")
        return data

    def info(self, number: int) -> RevisionInfo:
        return self.read(number)[1]

    def history(self) -> list[RevisionInfo]:
        """Kept revisions up to the active one, newest first."""
        active = self.active_number()
        if active is None:
            return []
        out: list[RevisionInfo] = []
        for number in reversed(self.numbers()):
            if number > active:
                continue  # an orphan of an interrupted write
            out.append(self.info(number))
        return out

    def secret_path(self, name: str) -> Path:
        return self.secrets_dir / name

    # -- writing ---------------------------------------------------------
    def commit(
        self,
        data: dict[str, Any],
        new_secrets: dict[str, str],
        *,
        expected: int | None,
        note: RevisionNote,
    ) -> RevisionInfo:
        """Write ``data`` as the next revision and make it active.

        ``new_secrets`` maps an auth field (``password_file``,
        ``token_file``) to a secret to write with this revision; its file
        name is set in ``data``. Refused with ``409 conflict`` when the
        active revision is no longer ``expected``.
        """
        with self.locked():
            pointer = self.pointer()
            active = pointer.revision if pointer is not None and pointer.revision > 0 else None
            if active != expected:
                raise conflict()
            if pointer is None:
                # Revision 0 says "none yet" before anything of revision 1 is
                # written: a crash leaves an orphan, never revisions without
                # a pointer (which :meth:`pointer` refuses as a lost one).
                _private_dir(self.config_dir)
                self._write_pointer(Pointer(revision=0))
                pointer = Pointer(revision=0)
            self._remove_orphans(active)
            try:
                return self._commit_next(data, new_secrets, active, pointer, note)
            except BaseException:
                # A failure changes nothing: what this write left is removed
                # against the pointer on disk (the new revision if the pointer
                # was already replaced, the previous one otherwise).
                with contextlib.suppress(Exception):
                    self._remove_orphans(self.active_number())
                raise

    def _commit_next(
        self,
        data: dict[str, Any],
        new_secrets: dict[str, str],
        active: int | None,
        pointer: Pointer,
        note: RevisionNote,
    ) -> RevisionInfo:
        number = (active or 0) + 1
        data = copy.deepcopy(data)  # a private copy
        written: list[str] = []
        if new_secrets:
            _private_dir(self.secrets_dir)
            auth = data.setdefault("backend", {}).setdefault("auth", {})
            for field_name, value in sorted(new_secrets.items()):
                name = f"{SECRET_FIELDS[field_name]}.{number}"
                self._write_secret(name, value)
                auth[field_name] = name
                written.append(name)
            _fsync_dir(self.secrets_dir)
            _checkpoint("secrets")
        body = yaml.safe_dump(data, sort_keys=False).encode("utf-8")
        publication = data.get("publication")
        pub = publication if isinstance(publication, dict) else {}
        revision = pub.get("revision")
        status = pub.get("status")
        info = RevisionInfo(
            revision=number,
            created_at=_now(),
            origin=note.origin,
            reason=note.reason[:500],
            key_id=note.key_id,
            sha256=sha256_bytes(body),
            publication_revision=revision if isinstance(revision, int) else None,
            publication_status=status if isinstance(status, str) else None,
            source_sha256=note.source_sha256,
            rollback_of=note.rollback_of,
            secrets=tuple(written),
        )
        _private_dir(self.revisions_dir)
        stage = self.config_dir / f"{STAGE_PREFIX}{_secrets.token_hex(6)}"
        os.mkdir(stage, 0o700)
        _write_new_file(stage / CONFIG_FILE, body)
        _checkpoint("config")
        _write_new_file(stage / MANIFEST_FILE, json.dumps(info.as_dict(), indent=2).encode())
        _fsync_dir(stage)
        _checkpoint("manifest")
        os.rename(stage, self.revision_dir(number))
        _fsync_dir(self.revisions_dir)
        _checkpoint("revision")
        seed = note.seed_sha256 or (pointer.seed_sha256 if pointer is not None else None)
        self._write_pointer(Pointer(revision=number, seed_sha256=seed, activated_at=_now()))
        _checkpoint("pointer")
        self._prune(number)
        return info

    def _write_secret(self, name: str, value: str) -> None:
        final = self.secret_path(name)
        if os.path.lexists(final):
            # Only an orphan of an interrupted write of this same number
            # can be there (every cited secret is of a revision <= active).
            os.unlink(final)
        staged = self.secrets_dir / f".{name}.{_secrets.token_hex(6)}.tmp"
        _write_new_file(staged, value.encode("utf-8"))
        os.replace(staged, final)

    def _write_pointer(self, pointer: Pointer) -> None:
        payload = {
            "format": POINTER_FORMAT,
            "revision": pointer.revision,
            "seed_sha256": pointer.seed_sha256,
            "activated_at": pointer.activated_at,
        }
        staged = self.config_dir / f".{ACTIVE_FILE}.{_secrets.token_hex(6)}.tmp"
        _write_new_file(staged, json.dumps(payload, indent=2).encode())
        _refuse_link(self.pointer_path)
        os.replace(staged, self.pointer_path)
        _fsync_dir(self.config_dir)

    # -- cleaning --------------------------------------------------------
    def recover(self) -> list[str]:
        """Remove what an interrupted write left (at start); return the names."""
        if not self.config_dir.exists():
            return []
        with self.locked():
            active = self.active_number()
            removed = self._remove_orphans(active)
            if active is not None:
                removed += self._remove_uncited_secrets(self._kept(active))
            return removed

    def _remove_orphans(self, active: int | None) -> list[str]:
        removed: list[str] = []
        with contextlib.suppress(FileNotFoundError):
            for name in os.listdir(self.config_dir):
                path = self.config_dir / name
                if name.startswith(STAGE_PREFIX) or (
                    name.startswith(f".{ACTIVE_FILE}.") and name.endswith(".tmp")
                ):
                    _remove_path(path)
                    removed.append(f"config/{name}")
        for number in self.numbers():
            if active is None or number > active:
                self._discard(self.revision_dir(number))
                removed.append(f"config/{REVISIONS_DIR}/{number}")
        with contextlib.suppress(FileNotFoundError):
            for name in os.listdir(self.secrets_dir):
                if _SECRET_TMP_RE.match(name):
                    _remove_path(self.secrets_dir / name)
                    removed.append(f"secrets/{name}")
        if active is None:
            removed += self._remove_uncited_secrets([], only_numbered=True)
        else:
            # Secrets of a revision above the active one were never cited.
            for name in self._managed_secrets():
                suffix = name.rpartition(".")[2]
                if suffix.isdigit() and int(suffix) > active:
                    _remove_path(self.secret_path(name))
                    removed.append(f"secrets/{name}")
        return removed

    def _managed_secrets(self) -> list[str]:
        try:
            names = os.listdir(self.secrets_dir)
        except FileNotFoundError:
            return []
        return sorted(n for n in names if MANAGED_SECRET_RE.match(n))

    def _kept(self, active: int) -> list[int]:
        numbers = [n for n in self.numbers() if n <= active]
        return numbers[-self.keep :] if self.keep > 0 else numbers

    def cited_secrets(self, numbers: list[int]) -> set[str]:
        cited: set[str] = set()
        for number in numbers:
            try:
                data = self.load_data(number)
            except AppError:
                # Unreadable: keep every secret rather than delete one it needs.
                return set(self._managed_secrets())
            backend = data.get("backend")
            auth = backend.get("auth") if isinstance(backend, dict) else None
            if isinstance(auth, dict):
                for field_name in SECRET_FIELDS:
                    value = auth.get(field_name)
                    if isinstance(value, str):
                        cited.add(value)
        return cited

    def _remove_uncited_secrets(self, kept: list[int], *, only_numbered: bool = False) -> list[str]:
        cited = self.cited_secrets(kept)
        removed: list[str] = []
        for name in self._managed_secrets():
            if name in cited or (only_numbered and "." not in name):
                continue
            _remove_path(self.secret_path(name))
            removed.append(f"secrets/{name}")
        return removed

    def _prune(self, active: int) -> None:
        """Keep the last revisions; delete the secrets none of them cites."""
        kept = self._kept(active)
        for number in self.numbers():
            if number not in kept and number <= active:
                self._discard(self.revision_dir(number))
        self._remove_uncited_secrets(kept)

    def _discard(self, path: Path) -> None:
        """Remove a revision directory: renamed away first, in one step.

        A deletion cut short then leaves a staging directory, which the
        next start removes, never a half-deleted revision in the history.
        """
        trash = self.config_dir / f"{STAGE_PREFIX}discard-{_secrets.token_hex(6)}"
        try:
            os.rename(path, trash)
        except FileNotFoundError:
            return
        _remove_path(trash)

    # -- legacy file -----------------------------------------------------
    def retire_legacy(self, sha256: str) -> Path | None:
        """Rename ``config/silene.yaml`` once imported (I-31); ``None`` if absent."""
        path = self.legacy_path
        if not path.exists():
            return None
        if sha256_bytes(_read_file(path)) != sha256:
            return None
        target = path.with_name(LEGACY_FILE + IMPORTED_SUFFIX)
        os.replace(path, target)
        with contextlib.suppress(OSError):
            _fsync_dir(self.config_dir)
        return target


def current_config_file(home: Path) -> Path:
    """The active revision's file, else the legacy file (which may not exist)."""
    store = RevisionStore(home)
    number = store.active_number()
    return store.config_path(number) if number is not None else store.legacy_path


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
