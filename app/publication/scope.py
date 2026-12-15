"""Authorized query types (spec V1 §3.3).

Adapters only accept these: an :class:`AuthorizedQuery` carries the
:class:`PublicationScope` every backend request must enforce, and only
:class:`~app.publication.policy.PublicationPolicy` can make one. A raw
:class:`~app.schemas.query.NormalizedQuery` cannot reach the backend.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.schemas.query import NormalizedQuery

# Proof of origin: only the policy module holds this object.
_ISSUER = object()


class UnauthorizedScopeError(TypeError):
    """Raised when scope types are built outside the publication policy."""


def _check_issuer(token: object) -> None:
    if token is not _ISSUER:
        raise UnauthorizedScopeError("publication scope types are issued by PublicationPolicy only")


@dataclass(frozen=True)
class Clause:
    """``field`` holds one of ``values``."""

    field: str
    values: tuple[Any, ...]


@dataclass(frozen=True)
class PublicationScope:
    """Records the public surfaces may see at one publication revision.

    A record is in scope when it matches every clause of ``required``
    (visibility) and, if ``any_of`` is not empty, at least one of its
    clause groups (collections). An empty group means "the whole index
    or alias".
    """

    revision: int
    required: tuple[Clause, ...]
    any_of: tuple[tuple[Clause, ...], ...]
    # The published collections in scope, by id: what Silene's own store
    # filters on (``@collection``), its records being projected already.
    collections: tuple[str, ...]
    _token: object = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        _check_issuer(self._token)

    @property
    def unrestricted_collection(self) -> bool:
        return not self.any_of or any(not group for group in self.any_of)


@dataclass(frozen=True)
class AuthorizedQuery:
    query: NormalizedQuery
    scope: PublicationScope
    _token: object = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        _check_issuer(self._token)


@dataclass(frozen=True)
class AuthorizedSuggestion:
    prefix: str
    limit: int
    # Backend field read for completion: the source of the approved field.
    backend_field: str
    scope: PublicationScope
    # The approved public field itself (what Silene's own store indexes).
    public_field: str
    _token: object = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        _check_issuer(self._token)


def compile_scope(scope: PublicationScope) -> list[dict[str, Any]]:
    """Elasticsearch/OpenSearch ``filter`` clauses enforcing ``scope``.

    Shared by every adapter request (SEC-04): the restriction runs in the
    backend, before pagination, aggregation and scoring.
    """
    clauses: list[dict[str, Any]] = [{"terms": {c.field: list(c.values)}} for c in scope.required]
    if not scope.unrestricted_collection:
        clauses.append(
            {
                "bool": {
                    "should": [
                        {"bool": {"filter": [{"terms": {c.field: list(c.values)}} for c in g]}}
                        for g in scope.any_of
                    ],
                    "minimum_should_match": 1,
                }
            }
        )
    return clauses
