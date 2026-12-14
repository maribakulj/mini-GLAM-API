from __future__ import annotations

import contextlib
import os
import stat
import tempfile
from pathlib import Path
from typing import ClassVar

import yaml
from pydantic import ValidationError

from app.config.models import AppConfig
from app.runtime_paths import get_config_path


class ConfigManager:
    def __init__(self, path: Path | None = None, *, require_existing: bool = False) -> None:
        self.path = path or get_config_path()
        self._config = AppConfig()

        if self.path.exists():
            self.load()
            return

        if require_existing:
            raise FileNotFoundError(
                f"Configuration file does not exist: {self.path}. Run `egg-api init` to create it."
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
        """Persist ``config`` atomically, then make it the live config.

        Written to a sibling temp file created 0600 and ``os.replace``d over
        the target, so a crash or full disk never leaves a truncated YAML,
        and the in-memory config only changes once the file is in place.
        The file may hold sensitive values (backend URL with embedded
        credentials, CORS allowlists revealing partner origins).
        """
        self.path.parent.mkdir(parents=True, exist_ok=True)
        config = self._externalize_backend_secrets(config)
        data = self.redact(config.model_dump(mode="python"), mask=False)
        body = yaml.safe_dump(data, sort_keys=False)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{self.path.name}.", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(body)
            with contextlib.suppress(OSError):
                os.chmod(tmp_name, stat.S_IRUSR | stat.S_IWUSR)
            os.replace(tmp_name, self.path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp_name)
            raise
        self._config = config

    # Sidecar names for inline backend secrets (under EGG_HOME/secrets).
    BACKEND_PASSWORD_FILE: ClassVar[str] = "backend_password"  # noqa: S105 - file name
    BACKEND_TOKEN_FILE: ClassVar[str] = "backend_token"  # noqa: S105 - file name

    def _externalize_backend_secrets(self, config: AppConfig) -> AppConfig:
        """Move inline backend secrets to 0600 sidecars (audit 2026-12, D-5).

        The YAML never holds secrets, so a basic/bearer config entered in
        the wizard used to be unloadable after a restart. The secret now
        lives in ``EGG_HOME/secrets/<name>`` and the YAML references it.
        """
        auth = config.backend.auth
        if not (auth.password or auth.token):
            return config
        from app.runtime_paths import get_secrets_dir, write_private_file

        updated = config.model_copy(deep=True)
        new_auth = updated.backend.auth
        secrets_dir = get_secrets_dir()
        if auth.password and auth.password != self.MASK_SENTINEL:
            write_private_file(secrets_dir / self.BACKEND_PASSWORD_FILE, auth.password)
            new_auth.password_file = self.BACKEND_PASSWORD_FILE
        if auth.token and auth.token != self.MASK_SENTINEL:
            write_private_file(secrets_dir / self.BACKEND_TOKEN_FILE, auth.token)
            new_auth.token_file = self.BACKEND_TOKEN_FILE
        with contextlib.suppress(OSError):
            os.chmod(secrets_dir, stat.S_IRWXU)
        return updated

    def validate_data(self, data: dict[str, object]) -> tuple[bool, str | None]:
        try:
            AppConfig.model_validate(data)
            return True, None
        except ValidationError as exc:
            return False, str(exc)
