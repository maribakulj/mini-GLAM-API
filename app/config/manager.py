"""The configuration of this installation: its active revision (I-31).

:class:`ConfigManager` reads the revision that ``config/active.json``
names and writes each change as a new revision
(:mod:`app.config.revisions`). Before revision 1 exists, it holds what
the first start will import (:class:`PendingImport`): the legacy
``config/silene.yaml``, else the seed (``SILENE_CONFIG_SEED``).
"""

from __future__ import annotations

import contextlib
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, Literal

from pydantic import ValidationError

from app.config.models import AppConfig
from app.config.revisions import (
    SECRET_FIELDS,
    RevisionInfo,
    RevisionNote,
    RevisionStore,
    _read_file,
)
from app.config.seed import ConfigFile, read_seed, refuse_renamed_variable
from app.runtime_paths import get_home_dir
from app.user_errors import safe_error_text


@dataclass(frozen=True)
class PendingImport:
    """What the first start imports as revision 1 (I-31)."""

    origin: Literal["legacy", "seed"]
    file: ConfigFile
    config: AppConfig

    @property
    def sha256(self) -> str:
        return self.file.sha256


class ConfigManager:
    def __init__(self, home: Path | None = None, *, require_existing: bool = False) -> None:
        refuse_renamed_variable()
        self.home = home if home is not None else get_home_dir()
        self.store = RevisionStore(self.home)
        self._config = AppConfig()
        # The active revision this manager's configuration is (``None``:
        # none yet); a change is written only on top of it.
        self.revision: int | None = None
        self.pending: PendingImport | None = None
        if self.store.active_number() is not None:
            self.load()
            return
        self.pending = self._pending_import()
        if self.pending is not None:
            self._config = _before_import(self.pending)
            return
        if require_existing:
            raise FileNotFoundError(
                f"No configuration in {self.store.config_dir}. Run `silene init` to create it."
            )

    def _pending_import(self) -> PendingImport | None:
        legacy = self.store.legacy_path
        if os.path.lexists(legacy):
            file = ConfigFile(origin="legacy", path=legacy, body=_read_file(legacy))
            return PendingImport(origin="legacy", file=file, config=file.config())
        seed = read_seed()
        if seed is not None:
            return PendingImport(origin="seed", file=seed, config=seed.config())
        return None

    @property
    def path(self) -> Path:
        """The file the configuration was read from (for display)."""
        if self.revision is not None:
            return self.store.config_path(self.revision)
        if self.pending is not None:
            return self.pending.file.path
        return self.store.config_dir

    @property
    def config(self) -> AppConfig:
        return self._config

    def load(self) -> AppConfig:
        number = self.store.active_number()
        if number is None:
            raise FileNotFoundError(f"No configuration revision in {self.store.config_dir}")
        self._config = AppConfig.model_validate(self.store.load_data(number))
        self.revision = number
        self.pending = None
        return self._config

    # Config keys that must never leave the process in cleartext. Operators
    # pin secrets via ``*_env`` sidecar references; inline values are
    # accepted in memory (for config round-trips) but get stripped or
    # masked on every externalization path.
    _REDACTED_KEYS: ClassVar[tuple[tuple[str, ...], ...]] = (
        ("auth", "bootstrap_admin_key"),
        ("backend", "auth", "password"),
        ("backend", "auth", "token"),
    )

    # Sentinel used by the ``mask=True`` branch. Chosen for readability in
    # admin UIs; never parsed back into AppConfig (the disk form uses
    # ``mask=False`` which removes the key entirely).
    MASK_SENTINEL: ClassVar[str] = "***"

    @classmethod
    def redact(cls, data: dict[str, object], *, mask: bool = True) -> dict[str, object]:
        """Apply secret-redaction to a raw config dict.

        Two modes share one secret-key registry:

        - ``mask=True`` replaces non-empty secrets with :attr:`MASK_SENTINEL`.
          Use for **live introspection** (``GET /admin/v1/config``): admins
          see *which* secrets are configured without seeing their values.
        - ``mask=False`` removes the keys entirely. Use for **persisted
          outputs** (YAML on disk, exported config): secrets never touch
          the filesystem even at rest.

        Mutates ``data`` in place and returns it for chaining.
        """
        for path in cls._REDACTED_KEYS:
            cursor: object = data
            for part in path[:-1]:
                if not isinstance(cursor, dict) or part not in cursor:
                    cursor = None
                    break
                cursor = cursor[part]
            if not isinstance(cursor, dict):
                continue
            leaf = path[-1]
            if leaf not in cursor:
                continue
            if mask:
                if cursor[leaf]:
                    cursor[leaf] = cls.MASK_SENTINEL
            else:
                cursor.pop(leaf, None)
        return data

    def save(self, config: AppConfig, *, note: RevisionNote | None = None) -> RevisionInfo:
        """Write ``config`` as a new revision and make it active (OPS-01).

        An inline backend secret that differs from the one its ``*_file``
        holds is written under a new name, ``backend_password.<n>``; the
        file of an unchanged one is cited again, never rewritten. The
        revision is written on top of :attr:`revision` only (``409
        conflict`` otherwise). On any failure nothing changes, in memory
        or on disk; the in-memory configuration keeps its inline secrets.
        """
        data = self.redact(config.model_dump(mode="json"), mask=False)
        new_secrets = self._new_secrets(config)
        info = self.store.commit(
            data, new_secrets, expected=self.revision, note=note or RevisionNote()
        )
        saved = config
        if info.secrets:
            saved = config.model_copy(deep=True)
            auth = saved.backend.auth
            for field_name, base in SECRET_FIELDS.items():
                if field_name in new_secrets:
                    setattr(auth, field_name, f"{base}.{info.revision}")
        self._secure_secrets_dir()
        self._config = saved
        self.revision = info.revision
        self.pending = None
        return info

    def _new_secrets(self, config: AppConfig) -> dict[str, str]:
        """Inline secrets to write with the next revision (none unchanged)."""
        auth = config.backend.auth
        out: dict[str, str] = {}
        for field_name, inline in (("password_file", auth.password), ("token_file", auth.token)):
            if not inline or inline == self.MASK_SENTINEL:
                continue
            current = getattr(auth, field_name)
            if current and self._secret_value(current) == inline:
                continue
            out[field_name] = inline
        return out

    def _secret_value(self, name: str) -> str | None:
        try:
            return _read_file(self.store.secret_path(name)).decode("utf-8").strip()
        except (OSError, UnicodeDecodeError):
            return None

    def _secure_secrets_dir(self) -> None:
        secrets_dir = self.store.secrets_dir
        if secrets_dir.is_dir():
            with contextlib.suppress(OSError):
                os.chmod(secrets_dir, stat.S_IRWXU)

    def validate_data(self, data: dict[str, object]) -> tuple[bool, str | None]:
        try:
            AppConfig.model_validate(data)
            return True, None
        except ValidationError as exc:
            # Never echo submitted values, secrets included (review, finding 11).
            return False, safe_error_text(exc)


def _before_import(pending: PendingImport) -> AppConfig:
    """What the process holds until the first start imports ``pending``.

    The legacy file is the configuration the installation already served:
    held as is, its import changes nothing. A seed is imported through the
    publication checks (I-31): until then, it publishes nothing.
    """
    config = pending.config
    if pending.origin == "legacy" or config.publication.status in {"unpublished"}:
        return config
    publication = config.publication.model_copy(
        update={"status": "unpublished", "resume_status": None, "suspension_reason": None}
    )
    return config.model_copy(update={"publication": publication})
