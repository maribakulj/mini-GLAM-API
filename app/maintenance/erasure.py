"""Erase this computer's Silene data, from the desktop launcher only (decision I-38).

Lot L6-g (spec V1 INS-09, §13.4). The operating system's uninstaller
removes the program and keeps the data; the « Retirer Silene » page
explains, exports and, in the desktop app alone, erases:

* the request is refused outside the desktop launcher (an in-memory
  flag set by :mod:`app.desktop`, as for decision I-28), without the
  typed confirmation, or on a directory that is not this computer's
  Silene data directory;
* the launcher stops its server first (bases and lock released, the log
  file closed), then calls :func:`erase`, shows the result and exits;
* :func:`erase` deletes :func:`~app.runtime_paths.desktop_home_dir`
  only, when ``SILENE_HOME`` is that directory, when it holds the
  layout of a Silene installation and nothing else, and when nothing in
  it is a symbolic link, a junction, a mount point or a special file:
  the check runs again just before anything is deleted, and every
  deletion re-reads what it removes without following links.

On a server, erasing ``/var/lib/silene``, the unit and the account needs
root: that is ``uninstall.sh --purge``, which the page names instead.
"""

from __future__ import annotations

import contextlib
import logging
import os
import stat
import sys
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from app.errors import AppError

logger = logging.getLogger("silene.erasure")

# What a Silene home holds (runtime_paths, revisions, backups, restore).
KNOWN_ENTRIES: frozenset[str] = frozenset(
    {
        "backups",
        "config",
        "data",
        "logs",
        "restore",
        "secrets",
        "server.log",
        "silene.lock",
        "tmp",
    }
)
# Files an operating system leaves in a folder that was opened.
OS_LEFTOVERS: frozenset[str] = frozenset({".DS_Store", "desktop.ini", "Thumbs.db"})
# The word the operator types to confirm, in each language of the console.
CONFIRMATIONS: dict[str, str] = {"en": "ERASE", "fr": "EFFACER"}
# The file that proves a Silene layout: the state database.
STATE_DB = Path("data") / "silene_state.sqlite3"
_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


@dataclass(frozen=True)
class ErasureReport:
    """What :func:`erase` did."""

    home: str
    erased: bool
    files: int
    directories: int
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _refused(reason: str, message: str, **details: object) -> AppError:
    return AppError(
        "erase_refused",
        f"Nothing was erased: {message}",
        {"reason": reason, **details},
        status_code=409,
    )


def _is_link(info: os.stat_result) -> bool:
    """A symbolic link, or a Windows junction or other reparse point."""
    if stat.S_ISLNK(info.st_mode):
        return True
    return bool(getattr(info, "st_file_attributes", 0) & _REPARSE_POINT)


def _lstat(path: Path) -> os.stat_result:
    try:
        return os.lstat(path)
    except FileNotFoundError:
        raise _refused("missing", f"{path} does not exist", path=str(path)) from None


def _check_tree(home: Path) -> None:
    """Every entry below ``home``: a plain file or a directory on the same disk."""
    device = os.lstat(home).st_dev
    pending = [home]
    while pending:
        directory = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                path = Path(entry.path)
                info = os.lstat(path)
                shown = str(path.relative_to(home))
                if _is_link(info):
                    raise _refused("symlink", f"{shown} is a link", path=shown)
                if stat.S_ISDIR(info.st_mode):
                    if info.st_dev != device or os.path.ismount(path):
                        raise _refused("mount_point", f"{shown} is another disk", path=shown)
                    pending.append(path)
                elif not stat.S_ISREG(info.st_mode):
                    raise _refused("special_file", f"{shown} is not a file", path=shown)


def check_erasable(home: Path, *, expected: Path | None = None) -> Path:
    """``home`` if it may be erased, else :class:`AppError` (``409 erase_refused``).

    ``expected`` is the desktop data directory (default
    :func:`~app.runtime_paths.desktop_home_dir`); a test passes its own.
    """
    from app.runtime_paths import desktop_home_dir

    target = Path(os.path.abspath(expected if expected is not None else desktop_home_dir()))
    if Path(os.path.abspath(home)) != target:
        raise _refused(
            "not_desktop_home",
            f"{home} is not this computer's Silene data directory ({target})",
            home=str(home),
            expected=str(target),
        )
    info = _lstat(target)
    if _is_link(info):
        raise _refused("symlink", f"{target} is a link", path=str(target))
    if not stat.S_ISDIR(info.st_mode):
        raise _refused("not_a_directory", f"{target} is not a directory", path=str(target))
    names = sorted(os.listdir(target))
    foreign = [n for n in names if n not in KNOWN_ENTRIES and n not in OS_LEFTOVERS]
    if foreign:
        raise _refused(
            "foreign_layout",
            f"{target} holds something Silene did not write: {', '.join(foreign[:10])}",
            entries=foreign[:10],
        )
    config = target / "config"
    state = target / STATE_DB
    with contextlib.suppress(FileNotFoundError):
        if stat.S_ISDIR(os.lstat(config).st_mode) and stat.S_ISREG(os.lstat(state).st_mode):
            _check_tree(target)
            return target
    raise _refused(
        "foreign_layout",
        f"{target} does not hold a Silene installation (config/ and {STATE_DB.as_posix()})",
        path=str(target),
    )


def _remove_file(path: str) -> None:
    info = os.lstat(path)
    if _is_link(info) or not stat.S_ISREG(info.st_mode):
        raise OSError(f"{path} changed into something that is not a file")
    try:
        os.unlink(path)
    except PermissionError:
        if os.name != "nt":
            raise
        # A read-only file on Windows: make it writable, then remove it.
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        os.unlink(path)


def _remove_directory(path: str) -> None:
    info = os.lstat(path)
    if _is_link(info) or not stat.S_ISDIR(info.st_mode):
        raise OSError(f"{path} changed into something that is not a directory")
    os.rmdir(path)


def _erase_tree(directory: str, counts: list[int]) -> None:
    """Delete what ``directory`` holds, bottom-up, deciding on ``lstat`` alone.

    Not :func:`os.walk`: whether it descends into a Windows junction
    depends on the Python version. Here only an entry that ``lstat``
    shows as a plain directory (no link, no reparse point) is entered;
    anything else that is not a plain file stops the erasure.
    """
    with os.scandir(directory) as entries:
        paths = [entry.path for entry in entries]
    for path in paths:
        info = os.lstat(path)
        if _is_link(info):
            raise OSError(f"{path} became a link: not a file nor a directory to erase")
        if stat.S_ISDIR(info.st_mode):
            _erase_tree(path, counts)
            _remove_directory(path)
            counts[1] += 1
        else:
            _remove_file(path)
            counts[0] += 1


def erase(home: Path, *, expected: Path | None = None) -> ErasureReport:
    """Delete ``home`` and everything in it, after :func:`check_erasable`.

    Bottom-up, without following any link; a check failure deletes
    nothing (:class:`AppError`); an error midway stops and is reported.
    """
    target = check_erasable(home, expected=expected)
    counts = [0, 0]  # files, directories
    try:
        _erase_tree(str(target), counts)
        _remove_directory(str(target))
        counts[1] += 1
    except OSError as exc:
        logger.error("erase_failed home=%s error=%s", target, exc)
        return ErasureReport(
            str(target), False, counts[0], counts[1], f"{type(exc).__name__}: {exc}"
        )
    return ErasureReport(str(target), True, counts[0], counts[1])


class ErasureControl:
    """The erasure asked from the console, for the launcher to carry out (I-38)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._requested: Path | None = None
        self.last_report: ErasureReport | None = None

    @property
    def requested(self) -> bool:
        return self._requested is not None

    def request(self, home: Path) -> None:
        with self._lock:
            self._requested = home

    def consume(self) -> Path | None:
        """The directory to erase, once (the server has stopped)."""
        with self._lock:
            home, self._requested = self._requested, None
            return home


control = ErasureControl()


def available() -> bool:
    """Whether this process may erase its data: the desktop launcher's alone."""
    from app.dependencies import container
    from app.maintenance.restart import control as restart_control

    return (
        container.desktop_loopback_bind is not None
        and restart_control.desktop_stopper() is not None
    )


def state() -> dict[str, Any]:
    """What the page and the API say about erasing (no deletion)."""
    from app.runtime_paths import get_home_dir

    if not available():
        return {"available": False, "reason": "not_desktop"}
    try:
        check_erasable(get_home_dir())
    except AppError as exc:
        return {"available": False, "reason": exc.details.get("reason"), "message": exc.message}
    return {"available": True, "reason": None, "confirmations": sorted(CONFIRMATIONS.values())}


def request(confirmation: str) -> Callable[[], None]:
    """Ask the launcher to stop, then erase; return what stops the server.

    ``409 erase_unavailable`` outside the desktop launcher, ``400
    erase_not_confirmed`` without the typed word, ``409 erase_refused``
    when the directory may not be erased. Call the returned stopper once
    the answer has been sent.
    """
    from app.maintenance.restart import control as restart_control
    from app.runtime_paths import get_home_dir

    if not available():
        raise AppError(
            "erase_unavailable",
            "Only the desktop app erases its data. On a server: `silene backup create`, "
            "then `uninstall.sh --purge`; elsewhere, stop Silene and delete its data directory",
            status_code=409,
        )
    if confirmation.strip() not in CONFIRMATIONS.values():
        raise AppError(
            "erase_not_confirmed",
            "Type the confirmation word to erase: " + " or ".join(sorted(CONFIRMATIONS.values())),
            status_code=400,
        )
    home = check_erasable(get_home_dir())
    stopper = restart_control.desktop_stopper()
    if stopper is None:  # the launcher unregistered meanwhile
        raise AppError("erase_unavailable", "The desktop app is stopping", status_code=409)
    control.request(home)
    logger.warning("erase_requested home=%s", home)
    return stopper


def detach_logs(home: Path) -> None:
    """Close the launcher's log file under ``home`` before it is deleted.

    ``sys.stdout``/``sys.stderr`` and the root logger go back to the
    original streams (or nowhere, for a windowed build without any).
    """
    root = logging.getLogger()
    prefix = os.path.join(os.path.abspath(home), "")
    for handler in list(root.handlers):
        stream = getattr(handler, "stream", None)
        name = getattr(stream, "name", None)
        if isinstance(name, str) and os.path.abspath(name).startswith(prefix):
            root.removeHandler(handler)
    for attribute, original in (("stdout", sys.__stdout__), ("stderr", sys.__stderr__)):
        stream = getattr(sys, attribute)
        name = getattr(stream, "name", None)
        if isinstance(name, str) and os.path.abspath(name).startswith(prefix):
            with contextlib.suppress(Exception):
                stream.close()
            setattr(sys, attribute, original if original is not None else open(os.devnull, "w"))  # noqa: SIM115
