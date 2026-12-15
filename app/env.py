"""Environment variables of Silene.

Every setting comes from a ``SILENE_*`` variable. Modules read it through
:func:`env` with the name *without* prefix (``env("HOME")`` for
``SILENE_HOME``), so the prefix lives in one place.
"""

from __future__ import annotations

import os

PREFIX = "SILENE_"


def var_name(name: str) -> str:
    """Full variable name for ``name`` (``"HOME"`` → ``"SILENE_HOME"``)."""
    return PREFIX + name


def env(name: str, default: str | None = None) -> str | None:
    """Value of ``SILENE_<name>``, or ``default`` when it is unset."""
    return os.environ.get(PREFIX + name, default)


def env_str(name: str, default: str = "") -> str:
    """:func:`env` that never returns ``None``."""
    value = env(name)
    return default if value is None else value


def env_is_set(name: str) -> bool:
    """True when ``SILENE_<name>`` is set (even empty)."""
    return PREFIX + name in os.environ


def env_flag(name: str) -> bool:
    """``1``/``true``/``yes`` (any case) → True."""
    return env_str(name).strip().lower() in {"1", "true", "yes"}


def silene_environment() -> dict[str, str]:
    """Every ``SILENE_*`` variable set, to hand on to a child process."""
    return {k: v for k, v in os.environ.items() if k.startswith(PREFIX)}
