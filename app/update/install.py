"""Upgrade of a server install with health check and rollback (I-12, D-6).

The server archive installs each version in ``<root>/<version>`` and
points ``<root>/current`` at the one the service runs; the data lives in
``SILENE_HOME`` (``/var/lib/silene``). ``install.sh --upgrade`` extracts
the new version beside the others, then runs, as root, the new version's
``silene update apply``:

1. stop the service;
2. as the service user, ``silene update migrate`` (backup, migrations,
   restore on failure). It prints the backup's path before migrating.
   On a failure whose code guarantees the data is as before
   (:data:`DATA_UNCHANGED_CODES`): start the service again, still on the
   previous version, and stop there. On any other failure (a signal, no
   JSON, an unknown code): restore the announced backup and do the same,
   or, without one, leave the service stopped for a human;
3. install the new version's systemd unit (``--unit-file``), point
   ``current`` at the new version (atomic symlink swap), start the
   service and wait for ``/v1/livez``;
4. if it does not answer in time: stop the service, restore the backup
   (as the service user), put the previous unit back, point ``current``
   back at the previous version, start the service and check that it
   answers.

Nothing is downloaded: the operator brings the archive (no signed update
channel in V1, I-12).
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import httpx

from app.env import silene_environment
from app.errors import AppError

# Windows opens a descriptor in text mode unless asked: bytes would be
# rewritten (LF to CRLF), breaking digests and archives.
_O_BINARY = getattr(os, "O_BINARY", 0)

# Exit codes of ``silene update apply`` (the contract with install.sh).
EXIT_UPDATED = 0
EXIT_MIGRATION_FAILED = 1  # data restored, previous version serving
EXIT_ROLLED_BACK = 2  # new version unhealthy, previous version restored
EXIT_ROLLBACK_FAILED = 3  # manual intervention needed
EXIT_REFUSED = 4  # nothing changed (bad arguments, same version...)
# An unexpected error (systemctl failing...) may leave the service
# stopped: it is reported as needing a human, like EXIT_ROLLBACK_FAILED.

# ``update migrate`` error codes after which the data is as it was before
# the update: the migration restored its own backup, or it refused before
# changing anything (``app/update/migrate.py``, ``app/update/backup.py``).
# Any other outcome is unknown and never restarts the previous version on
# its own word.
DATA_UNCHANGED_CODES = frozenset(
    {
        "update_migration_failed",  # restored from the backup it took
        "update_schema_newer",  # refused before the backup
        "update_insufficient_space",  # refused before the backup
        "update_service_running",  # the instance lock was not taken
        "update_config_unreadable",  # the paths could not be resolved
        "configuration_error",  # the configuration could not be backed up
    }
)
MIGRATE_DONE = frozenset({"up_to_date", "migrated"})
# The line ``update migrate --json`` prints once its backup exists,
# before the first migration step.
BACKUP_TAKEN = "backup_taken"


class Runner(Protocol):
    def service(self, action: str) -> None: ...

    def silene(self, args: Sequence[str]) -> subprocess.CompletedProcess[str]: ...

    def healthy(self, url: str, timeout: float) -> bool: ...

    def read_unit(self) -> bytes | None: ...

    def write_unit(self, data: bytes) -> None: ...


def _is_loopback_url(url: str) -> bool:
    from urllib.parse import urlsplit

    from app.network.address import LOOPBACK_HOSTS, is_loopback_peer

    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    return host in LOOPBACK_HOSTS or is_loopback_peer(host)


def health_host_header(config: Path) -> str | None:
    """The ``Host`` the health check sends to a non-loopback listener.

    Once a public address is declared, Silene answers its host (and
    ``network.allowed_hosts``) and, beside them, a loopback name from the
    loopback only (I-17). A service listening on another address is
    reached from this machine by that address, which is neither: the
    check then names the declared public host (``host[:port]``), or the
    first plain name of ``allowed_hosts`` without a public address. Read
    from the raw YAML, never a full validation: a configuration the new
    version would refuse must not hide a healthy service. ``None`` when
    nothing is declared (any ``Host`` is answered) or nothing is readable.
    """
    from urllib.parse import urlsplit

    import yaml

    from app.network.address import parse_public_base_url

    try:
        data = yaml.safe_load(config.read_text(encoding="utf-8"))
    except (OSError, ValueError, yaml.YAMLError):
        return None
    network = data.get("network") if isinstance(data, dict) else None
    if not isinstance(network, dict):
        return None
    base = network.get("public_base_url")
    if isinstance(base, str) and base.strip():
        try:
            return urlsplit(parse_public_base_url(base)).netloc
        except ValueError:
            return None
    hosts = network.get("allowed_hosts")
    for host in hosts if isinstance(hosts, list) else []:
        if isinstance(host, str) and host.strip() and "*" not in host:
            name = host.strip().lower()
            return f"[{name}]" if ":" in name and not name.startswith("[") else name
    return None


@dataclass
class SystemRunner:
    """systemd, and the new version's CLI run as the service user."""

    unit: str
    home: Path
    user: str | None = None
    group: str | None = None
    # Where systemd reads the unit (``--unit-path``); the health check's
    # ``Host`` for a listener off the loopback (:func:`health_host_header`).
    unit_path: Path | None = None
    health_host: str | None = None
    sleep: Callable[[float], None] = time.sleep

    def _systemctl(self, *args: str) -> None:
        systemctl = shutil.which("systemctl") or "/usr/bin/systemctl"
        subprocess.run(  # noqa: S603 - fixed argv, the unit is the operator's
            [systemctl, *args], check=True, timeout=120
        )

    def service(self, action: str) -> None:
        self._systemctl(action, self.unit)

    def read_unit(self) -> bytes | None:
        if self.unit_path is None:
            return None
        try:
            return self.unit_path.read_bytes()
        except FileNotFoundError:
            return None

    def write_unit(self, data: bytes) -> None:
        """Replace the unit file in one rename (0644, root), then reload systemd."""
        if self.unit_path is None:
            return
        staging = self.unit_path.with_name(f".{self.unit_path.name}.new")
        with contextlib.suppress(FileNotFoundError):
            staging.unlink()
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(staging, flags | _O_BINARY, 0o644)
        with os.fdopen(fd, "wb") as handle:
            os.fchmod(handle.fileno(), 0o644)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(staging, self.unit_path)
        self._systemctl("daemon-reload")

    def silene(self, args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        # The interpreter and code running ``update apply``: the new version.
        env = {**silene_environment(), "SILENE_HOME": str(self.home), "PATH": os.defpath}
        return subprocess.run(  # noqa: S603 - this interpreter, fixed sub-commands
            # -I: no PYTHON* variables, user site or current directory on
            # the path; -B: no bytecode written into the install tree.
            [sys.executable, "-I", "-B", "-m", "app.cli", *args],
            env=env,
            user=self.user,
            group=self.group,
            cwd=str(self.home),
            capture_output=True,
            text=True,
            timeout=3600,
            check=False,
        )

    def healthy(self, url: str, timeout: float) -> bool:
        """``url`` answers 200 within ``timeout``; never raises.

        Over the loopback, the request goes as is: the loopback exception
        (I-17) admits it. To another listen address, it names
        :attr:`health_host`, which the ``Host`` check admits.
        """
        headers = {}
        if self.health_host and not _is_loopback_url(url):
            headers["Host"] = self.health_host
        deadline = time.monotonic() + timeout
        while True:
            try:
                with httpx.Client(timeout=2.0, trust_env=False) as client:
                    if client.get(url, headers=headers).status_code == 200:
                        return True
            except Exception:  # noqa: S110 - any failure is "not healthy yet"
                pass
            if time.monotonic() >= deadline:
                return False
            self.sleep(1.0)


@dataclass
class Installation:
    root: Path

    @property
    def current(self) -> Path:
        return self.root / "current"

    def target(self) -> Path:
        if not self.current.is_symlink():
            raise AppError(
                "update_refused",
                f"{self.current} is not a symbolic link: not a server-archive install",
                status_code=409,
            )
        return (self.root / os.readlink(self.current)).resolve()

    def version_dir(self, value: str) -> Path:
        candidate = Path(value)
        candidate = candidate if candidate.is_absolute() else self.root / candidate
        resolved = candidate.resolve()
        if (
            resolved.parent != self.root.resolve()
            or not resolved.is_dir()
            or candidate.is_symlink()
            or resolved.name == "current"
        ):
            raise AppError(
                "update_refused",
                f"{value} is not a version directory directly under {self.root}",
                status_code=409,
            )
        return resolved

    def switch(self, version_dir: Path) -> None:
        """Point ``current`` at ``version_dir`` with one atomic rename."""
        staging = self.root / f".current-{os.getpid()}"
        if staging.is_symlink() or staging.exists():
            staging.unlink()
        os.symlink(version_dir.name, staging)
        os.replace(staging, self.current)


@dataclass
class Report:
    status: str
    exit_code: int
    previous: str
    new: str
    serving: str | None = None
    backup: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "previous": self.previous,
            "new": self.new,
            "serving": self.serving,
            "backup": self.backup,
            "detail": self.detail,
        }


def _json_lines(result: subprocess.CompletedProcess[str]) -> list[dict[str, Any]]:
    lines = []
    for line in (result.stdout or "").strip().splitlines():
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict):
            lines.append(data)
    return lines


def _json(result: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    lines = _json_lines(result)
    return lines[-1] if lines else {"stderr": (result.stderr or "")[-2000:]}


def _announced_backup(result: subprocess.CompletedProcess[str]) -> str | None:
    for line in _json_lines(result):
        backup = line.get("backup")
        if line.get("status") == BACKUP_TAKEN and isinstance(backup, str) and backup:
            return backup
    return None


def _restart_previous(
    report: Report, previous: Path, runner: Runner, health_url: str, health_timeout: float
) -> Report:
    """The data is as before: the previous version serves again."""
    runner.service("start")
    report.status, report.exit_code = "migration_failed", EXIT_MIGRATION_FAILED
    if runner.healthy(health_url, health_timeout):
        report.serving = previous.name
    else:
        report.exit_code = EXIT_ROLLBACK_FAILED
    return report


def upgrade(
    installation: Installation,
    new: str,
    runner: Runner,
    *,
    health_url: str,
    health_timeout: float = 60.0,
    unit_file: Path | None = None,
) -> Report:
    previous = installation.target()
    new_dir = installation.version_dir(new)
    if new_dir == previous:
        raise AppError(
            "update_refused", f"{new_dir.name} is already the current version", status_code=409
        )
    report = Report("updated", EXIT_UPDATED, previous.name, new_dir.name)

    runner.service("stop")
    migrated = runner.silene(["update", "migrate", "--json", "--label", f"from-{previous.name}"])
    outcome = _json(migrated)
    if migrated.returncode != 0 or outcome.get("status") not in MIGRATE_DONE:
        report.detail = {**outcome, "returncode": migrated.returncode}
        code = outcome.get("code")
        if code == "update_restore_failed":
            # Do not start the previous version on data it cannot read.
            report.status, report.exit_code = "rollback_failed", EXIT_ROLLBACK_FAILED
            return report
        if migrated.returncode != 0 and code in DATA_UNCHANGED_CODES:
            # The new version restored the data itself, or changed nothing.
            return _restart_previous(report, previous, runner, health_url, health_timeout)
        announced = _announced_backup(migrated)
        if announced is None:
            # Killed, crashed or answered something unknown before its
            # backup was announced: the state of the data is not known.
            report.status, report.exit_code = "rollback_failed", EXIT_ROLLBACK_FAILED
            report.detail["reason"] = "migrate_outcome_unknown"
            return report
        # Died after its backup: put it back ourselves (its own backup,
        # minutes old, service stopped: no suspension, decision I-19).
        report.backup = announced
        restored = runner.silene(
            ["update", "restore", "--backup", announced, "--rollback", "--json"]
        )
        if restored.returncode != 0:
            report.status, report.exit_code = "rollback_failed", EXIT_ROLLBACK_FAILED
            report.detail["restore"] = _json(restored)
            return report
        report.detail["restored_by"] = "update apply"
        return _restart_previous(report, previous, runner, health_url, health_timeout)
    report.backup = outcome.get("backup")

    # The new unit only now that the data suits the new version; the old
    # one is put back before the previous version starts again.
    old_unit = runner.read_unit() if unit_file is not None else None
    unit_error: str | None = None
    if unit_file is not None:
        try:
            runner.write_unit(unit_file.read_bytes())
        except Exception as exc:
            unit_error = type(exc).__name__
    start_error: str | None = None
    if unit_error is None:
        installation.switch(new_dir)
        try:
            # Type=exec: systemctl fails when the new version cannot even
            # be executed. That is a failed start, rolled back like an
            # unhealthy one, never an unknown state.
            runner.service("start")
        except Exception as exc:
            start_error = type(exc).__name__
        if start_error is None and runner.healthy(health_url, health_timeout):
            report.serving = new_dir.name
            return report
        runner.service("stop")

    if report.backup:
        # Its own backup, minutes old, service stopped: no suspension (I-19).
        restored = runner.silene(
            ["update", "restore", "--backup", report.backup, "--rollback", "--json"]
        )
        if restored.returncode != 0:
            # Do not start the previous version on data it cannot read.
            report.status, report.exit_code = "rollback_failed", EXIT_ROLLBACK_FAILED
            report.detail = _json(restored)
            return report
    if old_unit is not None:
        runner.write_unit(old_unit)
    installation.switch(previous)
    runner.service("start")
    report.status, report.exit_code = "rolled_back", EXIT_ROLLED_BACK
    if unit_error:
        report.detail = {"reason": "unit_install_failed", "error": unit_error}
    elif start_error:
        report.detail = {"reason": "start_failed", "error": start_error}
    else:
        report.detail = {"reason": "health_check_failed", "url": health_url}
    if runner.healthy(health_url, health_timeout):
        report.serving = previous.name
    else:
        report.status, report.exit_code = "rollback_failed", EXIT_ROLLBACK_FAILED
    return report
