"""A published configuration for tests (lot L1).

A fresh :class:`AppConfig` publishes nothing (INS-05). Tests that
exercise the public surfaces start from this block: an open publication
whose source is declared public as a whole, with the default field uses.
"""

from __future__ import annotations

from typing import Any

from app.config.models import AppConfig

PUBLIC_SURFACE: dict[str, Any] = {
    "status": "public",
    "scope": {
        "visibility": {
            "strategy": "verified_public_surface",
            "evidence": "synthetic test index holding public records only",
        }
    },
}


def published(payload: dict[str, Any] | None = None, **publication: Any) -> AppConfig:
    """``AppConfig`` from ``payload`` with a published ``publication`` block.

    Keyword arguments override keys of the publication block (``fields``,
    ``anonymous_capabilities``, ``status``…).
    """
    data = dict(payload or {})
    block = {**PUBLIC_SURFACE, **dict(data.get("publication") or {}), **publication}
    data["publication"] = block
    return AppConfig.model_validate(data)


def authorized(query: Any, config: AppConfig | None = None) -> Any:
    """``query`` bound to the publication scope of ``config`` (published default)."""
    from app.publication.policy import PublicationPolicy

    return PublicationPolicy(config or published()).authorize(query)


def open_scope(config: AppConfig | None = None) -> Any:
    """The publication scope of ``config`` (published default)."""
    from app.publication.policy import PublicationPolicy

    return PublicationPolicy(config or published()).scope()


def suggestion(prefix: str, limit: int = 10, config: AppConfig | None = None) -> Any:
    """An authorized suggestion request for ``config`` (published default)."""
    from app.publication.policy import PublicationPolicy

    return PublicationPolicy(config or published()).authorize_suggestion(prefix, limit)


def approve(config: AppConfig, *names: str, **uses: bool) -> AppConfig:
    """Approve ``names`` for display (and ``uses``) in ``config``, in place."""
    from app.publication.models import FieldUsage

    for name in names:
        config.publication.fields[name] = FieldUsage(**{"display": True, **uses})
    return config


def showing(*names: str) -> dict[str, Any]:
    """A published ``publication`` block displaying ``names`` only."""
    return {**PUBLIC_SURFACE, "fields": {name: {"display": True} for name in names}}


VISIBLE_SOURCE: dict[str, Any] = {
    "strategy": "verified_public_surface",
    "evidence": "synthetic test index holding public records only",
}
