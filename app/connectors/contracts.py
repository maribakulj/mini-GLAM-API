"""Typed connector contracts (spec V1 §3.2-§3.3, lot L2).

Three separate interfaces, so that what a connector can do is visible in
its type:

- :class:`ReadAdapter` answers public reads (search, record, facets,
  suggestions) within a :class:`~app.publication.scope.PublicationScope`.
- :class:`HarvestAdapter` enumerates records page by page, in a stable
  order, from a checkpoint (OAI-PMH provider today, mirror sync in L3).
- :class:`OwnedIndexWriter` writes generations of the index Silene owns
  (lot L3). A direct connector never implements it: Silene does not
  write to a source it reads.

Results are plain typed values. Nothing outside ``app.adapters`` reads an
engine's native response shape (``hits.hits``, ``_source``,
``aggregations``): adapters return :class:`SearchPage`,
:class:`HarvestPage` and backend documents. A *backend document* is the
record as the source holds it, before mapping; it may carry ``_id``, the
source's own identifier, which the mapper falls back to.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

from app.publication.scope import AuthorizedQuery, AuthorizedSuggestion, PublicationScope

Document = dict[str, Any]
FacetCounts = dict[str, dict[str, int]]
# Opaque position in a harvest: the sort values of the last record read.
Checkpoint = tuple[Any, ...]
# Longest text a checkpoint value may hold: what a signed OAI-PMH
# resumption token (``app.oai_provider``, 2048 characters) still carries
# with every other field at its widest. An adapter whose position would be
# longer fails explicitly instead of issuing a token it would refuse.
MAX_CHECKPOINT_TEXT = 1200

VisibilityMechanism = Literal["predicate", "public_surface", "none"]


@dataclass(frozen=True)
class SearchPage:
    """One page of results, within the scope of the query that produced it."""

    documents: tuple[Document, ...]
    # Matching records in scope. ``total_exact`` False: ``total`` is a
    # lower bound (an engine that stops counting).
    total: int
    total_exact: bool = True
    facets: Mapping[str, Mapping[str, int]] = field(default_factory=dict)


@dataclass(frozen=True)
class SyncWindow:
    """Records whose datestamp is in ``[from_inclusive, until_exclusive)``."""

    until_exclusive: str
    from_inclusive: str | None = None


@dataclass(frozen=True)
class HarvestSession:
    """An enumeration in progress; built by :meth:`HarvestAdapter.begin`."""

    scope: PublicationScope
    window: SyncWindow
    datestamp_field: str
    page_size: int


@dataclass(frozen=True)
class HarvestItem:
    document: Document
    # The datestamp as the source sorts and filters on it (epoch ms for an
    # Elasticsearch date): what OAI-PMH announces.
    datestamp: Any
    # Resume *after* this record.
    checkpoint: Checkpoint


@dataclass(frozen=True)
class HarvestPage:
    items: tuple[HarvestItem, ...]
    # Records of the whole window, in scope (exact).
    total: int


@dataclass(frozen=True)
class Capabilities:
    """What a connector can effectively do on the configured collection.

    Measured on the source, not assumed from the product (spec V1 §3.2,
    CON-06). A use the configuration approves but the source cannot serve
    is refused before publication; a missing capability disappears from
    ``/v1/schema`` and the instance's OpenAPI.
    """

    text_search: bool
    lookup: bool
    filters: bool
    facets: bool
    sorts: bool
    suggest: bool
    date_range: bool
    # Every record in scope can be listed in a stable order (harvest).
    enumeration: bool
    # Exact totals; False means lower bounds only.
    exact_totals: bool
    # The source reports deletions (direct engines do not: a deleted
    # document is simply gone).
    deletions: bool
    # Deepest result offset the source serves (``from + size``).
    max_depth: int | None
    visibility: VisibilityMechanism
    # Short, non-sensitive facts behind the verdict.
    evidence: tuple[str, ...] = ()


@runtime_checkable
class ReadAdapter(Protocol):
    """Public reads, always within a publication scope."""

    def search(self, query: AuthorizedQuery) -> SearchPage:
        """Documents of the requested page, the total and the facets."""
        ...

    def get_record(self, record_id: str, scope: PublicationScope) -> Document | None:
        """The record published under ``record_id`` in ``scope``, else ``None``.

        Out of scope and missing are the same ``None`` (SEC-03).
        """
        ...

    def get_facets(self, query: AuthorizedQuery) -> FacetCounts:
        """Facet counts only."""
        ...

    def suggest(self, suggestion: AuthorizedSuggestion) -> list[Document]:
        """Documents completing the prefix on the suggestion field.

        A source without a completion surface raises
        ``ConnectorError("unsupported")``: never an empty success (CON-06).
        """
        ...

    def capabilities(self) -> Capabilities:
        """What this connector can do on the configured collection."""
        ...


@runtime_checkable
class HarvestAdapter(Protocol):
    """Stable, resumable enumeration of the records in scope."""

    def begin(
        self, scope: PublicationScope, window: SyncWindow, *, datestamp_field: str, page_size: int
    ) -> HarvestSession: ...

    def next(self, session: HarvestSession, checkpoint: Checkpoint | None) -> HarvestPage:
        """The page after ``checkpoint`` (``None``: the first page)."""
        ...

    def datestamp_stats(self, datestamp_field: str, scope: PublicationScope) -> dict[str, Any]:
        """``{"earliest": source value | None, "missing": int}`` in scope."""
        ...

    def record_datestamp(self, document: Document, datestamp_field: str) -> Any | None:
        """The datestamp of ``document`` as the lists announce it."""
        ...


@dataclass(frozen=True)
class Generation:
    """One complete build of the index Silene owns (lot L3)."""

    source: str
    number: int


@dataclass(frozen=True)
class ChangeBatch:
    upserts: tuple[Document, ...] = ()
    deletions: tuple[str, ...] = ()


@dataclass(frozen=True)
class ApplyResult:
    accepted: int
    rejected: int
    deleted: int


@runtime_checkable
class OwnedIndexWriter(Protocol):
    """Writes to the index Silene owns; never part of a direct connector."""

    def apply(self, generation: Generation, changes: ChangeBatch) -> ApplyResult: ...

    def activate(self, generation: Generation) -> None:
        """Make ``generation`` the one readers see, atomically."""
        ...
