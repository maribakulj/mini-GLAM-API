"""All-or-nothing replacement of a small set of files (phase 2, R2.12).

The config YAML and the backend secret sidecars it references must change
together: a YAML that names ``password_file: backend_password`` is only
correct with the matching secret next to it. Writing the secrets first
and the YAML second (the former behaviour) meant a failed YAML write left
the *old* config pointing at the *new* password.

Usage::

    with FileTransaction() as tx:
        tx.write(secret_path, "s3cret")   # staged, 0600
        tx.delete(stale_secret_path)      # staged
        tx.write(yaml_path, body)
        tx.commit()                       # applied in order, or rolled back

Every staged file is written to a temporary sibling first (same
directory, so ``os.replace`` is atomic). ``commit`` moves each current
file aside to a backup, puts the new one in place, and only drops the
backups once every step succeeded; on any failure the steps already done
are undone in reverse order. A hard crash in the middle of ``commit``
can leave ``.bak`` siblings behind, but never a half-written file.
"""

from __future__ import annotations

import contextlib
import os
import secrets as _secrets
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType


@dataclass
class _Step:
    target: Path
    staged: Path | None  # None: delete the target
    backup: Path | None = None
    placed: bool = False


class FileTransaction:
    def __init__(self) -> None:
        self._steps: list[_Step] = []
        self._committed = False

    def write(self, target: Path, content: str) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        staged = target.with_name(f".{target.name}.{_secrets.token_hex(6)}.tmp")
        fd = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(staged)
            raise
        self._steps.append(_Step(target=target, staged=staged))

    def delete(self, target: Path) -> None:
        if target.exists():
            self._steps.append(_Step(target=target, staged=None))

    def commit(self) -> None:
        try:
            for step in self._steps:
                if step.target.exists():
                    backup = step.target.with_name(
                        f".{step.target.name}.{_secrets.token_hex(6)}.bak"
                    )
                    os.replace(step.target, backup)
                    step.backup = backup
                if step.staged is not None:
                    os.replace(step.staged, step.target)
                    step.placed = True
        except BaseException:
            self._rollback()
            raise
        self._committed = True
        for step in self._steps:
            if step.backup is not None:
                with contextlib.suppress(OSError):
                    os.unlink(step.backup)

    def _rollback(self) -> None:
        for step in reversed(self._steps):
            if step.placed:
                with contextlib.suppress(OSError):
                    os.unlink(step.target)
            if step.backup is not None:
                with contextlib.suppress(OSError):
                    os.replace(step.backup, step.target)

    def __enter__(self) -> FileTransaction:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        # Staged files that were never placed (no commit, or a rollback).
        for step in self._steps:
            if step.staged is not None and not step.placed:
                with contextlib.suppress(OSError):
                    os.unlink(step.staged)
