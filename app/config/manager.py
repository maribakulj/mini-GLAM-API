from __future__ import annotations

import contextlib
import os
import stat
from pathlib import Path
from typing import ClassVar

import yaml
from pydantic import ValidationError

from app.config.file_transaction import FileTransaction
from app.config.models import AppConfig
from app.runtime_paths import get_config_path
from app.user_errors import safe_error_text


class ConfigManager:
    def __init__(self, path: Path | None = None, *, require_existing: bool = False) -> None:
        self.path = path or get_config_path()
        self._config = AppConfig()

        if self.path.exists():
            self.load()
            return

        if require_existing:
            raise FileNotFoundError(
                f"Configuration file does not exist: {self.path}. Run `silene init` to create it."
            )

    @property
    def config(self) -> AppConfig:
        return self._config

    def load(self) -> AppConfig:
        if not self.path.exists():
            raise FileNotFoundError(f"Configuration file does not exist: {self.path}")

        data = yaml.safe_load(self.path.read_text()) or {}
        self._config = AppConfig.model_validate(data)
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

    def save(self, config: AppConfig) -> None:
        """Persist ``config`` and its secret sidecars atomically, then go live.

        The YAML and the backend secret files it references are written as
        one :class:`FileTransaction` (phase 2, R2.12): staged as 0600 temp
        files, then swapped in; if any step fails, every file is restored
        and the in-memory config is unchanged. The YAML itself never holds
        a secret, but may hold sensitive values (backend URL, partner
        origins), hence 0600 too.
        """
        self.path.parent.mkdir(parents=True, exist_ok=True)
        config, secret_files = self._plan_backend_secrets(config)
        data = self.redact(config.model_dump(mode="python"), mask=False)
        body = yaml.safe_dump(data, sort_keys=False)
        with FileTransaction() as tx:
            for path, content in secret_files.items():
                tx.write(path, content)
            for path in self._orphaned_secret_files(config):
                tx.delete(path)
            tx.write(self.path, body)
            tx.commit()
        self._secure_secrets_dir()
        self._config = config

    # Sidecar names for inline backend secrets (under SILENE_HOME/secrets).
    BACKEND_PASSWORD_FILE: ClassVar[str] = "backend_password"  # noqa: S105 - file name
    BACKEND_TOKEN_FILE: ClassVar[str] = "backend_token"  # noqa: S105 - file name

    def _plan_backend_secrets(self, config: AppConfig) -> tuple[AppConfig, dict[Path, str]]:
        """Move inline backend secrets to 0600 sidecars (audit 2026-12, D-5).

        Returns the config to persist (inline secrets replaced by
        ``*_file`` references) and the sidecar files to write with it.
        Nothing touches the disk here: :meth:`save` commits both together.
        """
        auth = config.backend.auth
        if not (auth.password or auth.token):
            return config, {}
        from app.runtime_paths import get_secrets_dir

        updated = config.model_copy(deep=True)
        new_auth = updated.backend.auth
        secrets_dir = get_secrets_dir()
        files: dict[Path, str] = {}
        if auth.password and auth.password != self.MASK_SENTINEL:
            files[secrets_dir / self.BACKEND_PASSWORD_FILE] = auth.password
            new_auth.password_file = self.BACKEND_PASSWORD_FILE
        if auth.token and auth.token != self.MASK_SENTINEL:
            files[secrets_dir / self.BACKEND_TOKEN_FILE] = auth.token
            new_auth.token_file = self.BACKEND_TOKEN_FILE
        return updated, files

    def _orphaned_secret_files(self, config: AppConfig) -> list[Path]:
        """Sidecars Silene wrote that the new config no longer references (R2.13).

        Switching from basic to bearer auth (or to none) must not leave
        the old password on disk. Only Silene's own sidecar names are
        managed; operator-provided ``*_file`` secrets are never deleted.
        """
        from app.runtime_paths import get_secrets_dir

        auth = config.backend.auth
        referenced = {auth.password_file, auth.token_file}
        return [
            get_secrets_dir() / name
            for name in (self.BACKEND_PASSWORD_FILE, self.BACKEND_TOKEN_FILE)
            if name not in referenced
        ]

    @staticmethod
    def _secure_secrets_dir() -> None:
        from app.runtime_paths import get_secrets_dir

        secrets_dir = get_secrets_dir()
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
