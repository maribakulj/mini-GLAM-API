"""Server-managed publication revision (lot L1, TST-08)."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - type-only
    from app.config.models import AppConfig


def with_revision(previous: AppConfig, candidate: AppConfig) -> AppConfig:
    """``candidate`` with the revision the server assigns.

    A submitted revision is ignored: the same publication keeps the live
    revision, a different one gets the next (TST-08: ETags and OAI
    resumption tokens carry it, so both change with the policy).
    """
    live = previous.publication
    same = publication_body(previous) == publication_body(candidate)
    revision = live.revision if same else live.revision + 1
    if candidate.publication.revision == revision:
        return candidate
    publication = candidate.publication.model_copy(update={"revision": revision})
    return candidate.model_copy(update={"publication": publication})


def publication_body(config: AppConfig) -> dict[str, object]:
    return config.publication.model_dump(mode="json", exclude={"revision"})
