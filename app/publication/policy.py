"""The publication boundary (spec V1 §8, lot L1).

:class:`PublicationPolicy` is the only producer of the scope types in
:mod:`app.publication.scope`. Every public surface goes through it twice:

1. :meth:`PublicationPolicy.gate` decides, before any backend call,
   whether this caller may use this surface at all (status, key,
   capability);
2. :meth:`PublicationPolicy.authorize` turns a validated query into an
   :class:`AuthorizedQuery` carrying the scope the backend must enforce.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Protocol

from app.errors import AppError
from app.publication.scope import (
    _ISSUER,
    AuthorizedQuery,
    AuthorizedSuggestion,
    Clause,
    PublicationScope,
)
from app.schemas.query import NormalizedQuery

if TYPE_CHECKING:  # pragma: no cover - type-only
    from app.config.models import AppConfig


class CallerIdentity(Protocol):
    key_id: str
    capabilities: tuple[str, ...]


class PublicationPolicy:
    def __init__(self, config: AppConfig) -> None:
        self.config = config

    # -- Who may ask -------------------------------------------------------
    def gate(self, identity: CallerIdentity | None, capability: str | None) -> None:
        """Refuse the request before it reaches the backend, or return.

        ``identity`` is a resolved, active, non-admin key, or ``None`` for
        an anonymous caller. ``capability`` ``None`` checks the status and
        the caller only (``/v1/auth/whoami``).
        """
        pub = self.config.publication
        if pub.status == "unpublished":
            raise AppError(
                "unpublished",
                "Nothing is published yet",
                {"hint": "an administrator publishes from the setup wizard"},
                status_code=503,
            )
        if pub.status == "suspended":
            raise AppError("publication_suspended", "Publication is suspended", status_code=503)
        if pub.status in {"private", "partners"} and identity is None:
            raise AppError("invalid_api_key", "An API key is required", status_code=401)
        if identity is not None:
            capabilities = set(identity.capabilities)
            if pub.status == "private" and "preview" not in capabilities:
                raise AppError(
                    "forbidden",
                    "The publication is private: this key has no preview access",
                    status_code=403,
                )
        else:
            capabilities = set(pub.anonymous_capabilities)
        if capability is not None and capability not in capabilities:
            raise AppError(
                "forbidden",
                f"This caller may not use {capability}",
                {"capability": capability},
                status_code=403,
            )

    # -- What may be seen --------------------------------------------------
    def scope(self, collection_ids: Iterable[str] | None = None) -> PublicationScope:
        """The scope at the current revision, narrowed to ``collection_ids`` if given."""
        pub = self.config.publication
        required: list[Clause] = []
        visibility = pub.scope.visibility.predicate()
        if visibility is not None:
            required.append(Clause(visibility.field, tuple(visibility.values)))
        wanted = list(collection_ids or [])
        published = pub.published_collections()
        if not published:
            # Never an empty group, which would mean "the whole index" (I-37).
            raise AppError("unpublished", "No collection is published", status_code=503)
        collections = [c for c in published if not wanted or c.id in wanted]
        if wanted and len(collections) != len(set(wanted)):
            raise AppError("invalid_parameter", "Unknown collection", status_code=400)
        any_of = tuple(
            (Clause(c.predicate.field, tuple(c.predicate.values)),) if c.predicate else ()
            for c in collections
        )
        return PublicationScope(
            revision=pub.revision,
            required=tuple(required),
            any_of=any_of,
            collections=tuple(c.id for c in collections),
            _token=_ISSUER,
        )

    def authorize(self, query: NormalizedQuery) -> AuthorizedQuery:
        """Bind a validated query to the publication scope.

        The ``collection`` filter names collections of the scope (D-3): it
        narrows the scope instead of reaching the backend as a field.
        """
        if query.q and not self.config.effective_search_fields():
            # Full-text search is a use like any other: refused when no
            # field is approved for it, before the backend is asked.
            raise AppError(
                "forbidden",
                "Full-text search is not enabled",
                {"hint": "no field is approved for search (publication.fields)"},
                status_code=400,
            )
        filters = dict(query.filters)
        collection_ids = filters.pop("collection", None)
        bound = query.model_copy(update={"filters": filters})
        return AuthorizedQuery(query=bound, scope=self.scope(collection_ids), _token=_ISSUER)

    def authorize_suggestion(self, prefix: str, limit: int) -> AuthorizedSuggestion:
        source = self.config.suggest_source()
        if source is None:
            raise AppError("not_found", "Suggestions are not enabled", status_code=404)
        return AuthorizedSuggestion(
            prefix=prefix,
            limit=limit,
            backend_field=source[1],
            scope=self.scope(),
            public_field=source[0],
            _token=_ISSUER,
        )
