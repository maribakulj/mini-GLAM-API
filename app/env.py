"""Environment variables of Silene, with the pre-rename names as aliases.

The project was called EGG-API: its variables were ``EGG_*``. They are
now ``SILENE_*``. For one release, an ``EGG_*`` variable is still read
when its ``SILENE_*`` counterpart is unset, and a deprecation warning is
logged once per name. When both are set, ``SILENE_*`` wins.

Every module reads its settings through :func:`env` with the name
*without* prefix (``env("HOME")`` for ``SILENE_HOME``), so the alias
rule lives in one place.
"""

from __future__ import annotations

import logging
import os
import threading

PREFIX = "SILENE_"
LEGACY_PREFIX = "EGG_"

_logger = logging.getLogger("silene.env")
_warned: set[str] = set()
_warned_lock = threading.Lock()


def var_name(name: str) -> str:
    """Full variable name for ``name`` (``"HOME"`` → ``"SILENE_HOME"``)."""
    return PREFIX + name


def _warn_legacy(name: str) -> None:
    with _warned_lock:
        if name in _warned:
            return
        _warned.add(name)
    _logger.warning(
        "%s%s is deprecated and will be ignored in a future release: rename it to %s%s",
        LEGACY_PREFIX,
        name,
        PREFIX,
        name,
    )


def env(name: str, default: str | None = None) -> str | None:
    """Value of ``SILENE_<name>``, else of the deprecated ``EGG_<name>``."""
    value = os.environ.get(PREFIX + name)
    if value is not None:
        return value
    legacy = os.environ.get(LEGACY_PREFIX + name)
    if legacy is not None:
        _warn_legacy(name)
        return legacy
    return default


def env_str(name: str, default: str = "") -> str:
    """:func:`env` that never returns ``None``."""
    value = env(name)
    return default if value is None else value


def env_is_set(name: str) -> bool:
    """True when ``SILENE_<name>`` or ``EGG_<name>`` is set (even empty)."""
    return PREFIX + name in os.environ or LEGACY_PREFIX + name in os.environ


def env_flag(name: str) -> bool:
    """``1``/``true``/``yes`` (any case) → True."""
    return env_str(name).strip().lower() in {"1", "true", "yes"}
