"""The seed file and the legacy configuration file (decision I-31, lot L6-b).

The active revision is the configuration (:mod:`app.config.revisions`).
Two files may feed revision 1, at the first start without one, in this
order:

1. ``SILENE_HOME/config/silene.yaml``, the configuration of an
   installation older than L6-b (``legacy``), renamed
   ``silene.yaml.imported`` once imported;
2. the seed, ``SILENE_CONFIG_SEED`` (``seed``): read by its content, never
   written; it may live outside ``SILENE_HOME`` and be a symbolic link (a
   Kubernetes ConfigMap is one).

A seed changed afterwards is reported, never applied on its own: an
operator imports it (``silene config import``, ``POST
/admin/v1/config/import``, the History page).

``SILENE_CONFIG_PATH``, the variable that named the configuration file
before, refuses the start: its meaning changed.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import ValidationError

from app.config.models import AppConfig
from app.config.revisions import sha256_bytes
from app.env import env, env_is_set, var_name
from app.errors import AppError
from app.user_errors import safe_error_text

RENAMED_VARIABLE = "CONFIG_PATH"
SEED_VARIABLE = "CONFIG_SEED"


def refuse_renamed_variable() -> None:
    """``SILENE_CONFIG_PATH`` set: refuse, naming the new variable (I-31)."""
    if env_is_set(RENAMED_VARIABLE):
        raise AppError(
            "config_path_renamed",
            f"{var_name(RENAMED_VARIABLE)} is no longer read (decision I-31): the "
            "configuration is the active revision under SILENE_HOME/config, written by "
            "the admin console, the API and the CLI. To give a file for the first start, "
            f"set {var_name(SEED_VARIABLE)} to it instead: it is imported once, as "
            "revision 1; a later change to it is reported and applied only by "
            "`silene config import`. Remove "
            f"{var_name(RENAMED_VARIABLE)} to start.",
            {"variable": var_name(RENAMED_VARIABLE), "replacement": var_name(SEED_VARIABLE)},
            status_code=500,
        )


def seed_path() -> Path | None:
    value = env(SEED_VARIABLE)
    if value is None or not value.strip():
        return None
    return Path(value.strip()).expanduser()


@dataclass(frozen=True)
class ConfigFile:
    """A configuration file read once: its bytes and digest."""

    origin: Literal["legacy", "seed", "import"]
    path: Path
    body: bytes

    @property
    def sha256(self) -> str:
        return sha256_bytes(self.body)

    def data(self) -> dict[str, Any]:
        try:
            data = yaml.safe_load(self.body.decode("utf-8"))
        except (UnicodeDecodeError, yaml.YAMLError) as exc:
            raise AppError(
                "config_file_invalid",
                f"{self.path} cannot be read as YAML ({type(exc).__name__})",
                {"path": str(self.path), "origin": self.origin},
                status_code=400,
            ) from None
        if data is None:
            return {}
        if not isinstance(data, dict):
            raise AppError(
                "config_file_invalid",
                f"{self.path} is not a YAML mapping",
                {"path": str(self.path), "origin": self.origin},
                status_code=400,
            )
        return data

    def config(self) -> AppConfig:
        """The file as an :class:`AppConfig` (the load's validations)."""
        try:
            return AppConfig.model_validate(self.data())
        except ValidationError as exc:
            raise AppError(
                "config_file_invalid",
                f"{self.path} is not a valid configuration: {safe_error_text(exc)}",
                {"path": str(self.path), "origin": self.origin},
                status_code=400,
            ) from None


def read_file(path: Path, origin: Literal["legacy", "seed", "import"]) -> ConfigFile:
    try:
        body = path.read_bytes()  # follows a link: a seed may be one (ConfigMap)
    except OSError as exc:
        raise AppError(
            "config_file_unreadable",
            f"{path} cannot be read ({type(exc).__name__})",
            {"path": str(path), "origin": origin},
            status_code=409,
        ) from None
    return ConfigFile(origin=origin, path=path, body=body)


def read_seed() -> ConfigFile | None:
    path = seed_path()
    return read_file(path, "seed") if path is not None else None


@dataclass(frozen=True)
class SeedState:
    """Whether the declared seed is the one last imported (I-31)."""

    declared: bool
    path: str | None = None
    sha256: str | None = None
    imported_sha256: str | None = None
    error: str | None = None

    @property
    def changed(self) -> bool:
        """A seed that is not the one imported last: reported, not applied."""
        return self.declared and self.error is None and self.sha256 != self.imported_sha256

    def as_dict(self) -> dict[str, object]:
        return {
            "declared": self.declared,
            "path": self.path,
            "sha256": self.sha256,
            "imported_sha256": self.imported_sha256,
            "changed": self.changed,
            "error": self.error,
        }


def seed_state(imported_sha256: str | None) -> SeedState:
    path = seed_path()
    if path is None:
        return SeedState(declared=False, imported_sha256=imported_sha256)
    try:
        seed = read_file(path, "seed")
    except AppError as exc:
        return SeedState(
            declared=True, path=str(path), imported_sha256=imported_sha256, error=exc.code
        )
    return SeedState(
        declared=True, path=str(path), sha256=seed.sha256, imported_sha256=imported_sha256
    )
