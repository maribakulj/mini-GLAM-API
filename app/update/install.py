"""Upgrade of a server install with health check and rollback (I-12, D-6).

The server archive installs each version in ``<root>/<version>`` and
points ``<root>/current`` at the one the service runs; the data lives in
``SILENE_HOME`` (``/var/lib/silene``). ``install.sh --upgrade`` extracts
the new version beside the others, then runs, as root, the new version's
``silene update apply``:

1. stop the service;
2. as the service user, ``silene update migrate`` (backup, migrations,
   restore on failure). On failure: start the service again, still on
   the previous version, and stop there;
3. point ``current`` at the new version (atomic symlink swap), start the
   service and wait for ``/v1/livez``;
4. if it does not answer in time: stop the service, restore the backup
   (as the service user), point ``current`` back at the previous
   version, start the service and check that it answers.

Nothing is downloaded: the operator brings the archive (no signed update
channel in V1, I-12).
"""

from __future__ import annotations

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

# Exit codes of ``silene update apply`` (the contract with install.sh).
EXIT_UPDATED = 0
EXIT_MIGRATION_FAILED = 1  # data restored, previous version serving
EXIT_ROLLED_BACK = 2  # new version unhealthy, previous version restored
EXIT_ROLLBACK_FAILED = 3  # manual intervention needed
EXIT_REFUSED = 4  # nothing changed (bad arguments, same version...)
# An unexpected error (systemctl failing...) may leave the service
# stopped: it is reported as needing a human, like EXIT_ROLLBACK_FAILED.


class Runner(Protocol):
    def service(self, action: str) -> None: ...

    def silene(self, args: Sequence[str]) -> subprocess.CompletedProcess[str]: ...

    def healthy(self, url: str, timeout: float) -> bool: ...


@dataclass
class SystemRunner:
    """systemd, and the new version's CLI run as the service user."""

    unit: str
    home: Path
    user: str | None = None
    group: str | None = None
    sleep: Callable[[float], None] = time.sleep

    def service(self, action: str) -> None:
        systemctl = shutil.which("systemctl") or "/usr/bin/systemctl"
        subprocess.run(  # noqa: S603 - fixed argv, the unit is the operator's
            [systemctl, action, self.unit], check=True, timeout=120
        )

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
        deadline = time.monotonic() + timeout
        while True:
            try:
                with httpx.Client(timeout=2.0, trust_env=False) as client:
                    if client.get(url).status_code == 200:
                        return True
            except httpx.HTTPError:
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


def _json(result: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    for line in reversed((result.stdout or "").strip().splitlines()):
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict):
            return data
    return {"stderr": (result.stderr or "")[-2000:]}


def upgrade(
    installation: Installation,
    new: str,
    runner: Runner,
    *,
    health_url: str,
    health_timeout: float = 60.0,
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
    if migrated.returncode != 0:
        report.detail = outcome
        if outcome.get("code") == "update_restore_failed":
            # Do not start the previous version on data it cannot read.
            report.status, report.exit_code = "rollback_failed", EXIT_ROLLBACK_FAILED
            return report
        # The new version restored the data itself (or changed nothing).
        runner.service("start")
        report.status, report.exit_code = "migration_failed", EXIT_MIGRATION_FAILED
        if runner.healthy(health_url, health_timeout):
            report.serving = previous.name
        else:
            report.exit_code = EXIT_ROLLBACK_FAILED
        return report
    report.backup = outcome.get("backup")

    installation.switch(new_dir)
    runner.service("start")
    if runner.healthy(health_url, health_timeout):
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
    installation.switch(previous)
    runner.service("start")
    report.status, report.exit_code = "rolled_back", EXIT_ROLLED_BACK
    report.detail = {"reason": "health_check_failed", "url": health_url}
    if runner.healthy(health_url, health_timeout):
        report.serving = previous.name
    else:
        report.status, report.exit_code = "rollback_failed", EXIT_ROLLBACK_FAILED
    return report
