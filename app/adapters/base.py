"""Backend adapter Protocol.

Every backend (Elasticsearch, OpenSearch, future Solr…) plugs into Silene
through the :class:`BackendAdapter` shape. The Protocol is runtime-checkable
so tests can assert conformance; static checkers see it as structural
typing (no inheritance required). Keeping the contract here in
``app.adapters`` — not in the concrete adapter module — lets new
implementations live in their own file without creating an import cycle
with the factory.

Adding a new backend:
    1. Implement the methods below (raising :class:`~app.errors.AppError`
       for typed failures; transient HTTP errors flow through the retry
       loop).
    2. Register it in :mod:`app.adapters.factory` under a new
       ``BackendType`` literal.
    3. Add a test module that instantiates the adapter behind
       ``httpx.MockTransport`` and asserts ``isinstance(a, BackendAdapter)``.
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from app.publication.scope import AuthorizedQuery, AuthorizedSuggestion, PublicationScope


def hit_document(hit: dict[str, Any]) -> dict[str, Any]:
    """The document a backend hit carries, with its ``_id`` (R2.15).

    Callers outside the adapters never read ``_source`` themselves: an index
    whose identifier exists only in ``_id`` still maps (the mapper falls
    back to ``_id`` when the ``id`` rule finds nothing).
    """
    source = hit.get("_source") if isinstance(hit, dict) else None
    document = dict(source) if isinstance(source, dict) else {}
    hit_id = hit.get("_id") if isinstance(hit, dict) else None
    if hit_id is not None:
        document.setdefault("_id", hit_id)
    return document


@runtime_checkable
class BackendAdapter(Protocol):
    """Read-only search backend the public API talks to."""

    # Identification / liveness -------------------------------------------
    def detect(self) -> dict[str, Any]:
        """Return the backend's version/capability metadata.

        Used by ``/admin/v1/setup/detect`` at bootstrap and by the adapter
        factory for sanity checks. Implementations should reject versions
        below the supported floor with
        ``AppError('unsupported_backend_version', ..., 503)``.
        """

    def health(self) -> dict[str, Any]:
        """Return the backend's cluster/readiness payload.

        Detail is shown only to administrators; the anonymous ``/v1/readyz``
        reduces it to ready / not ready.
        """

    def ready(self) -> bool:
        """Whether the configured index can answer a search now (``/v1/readyz``)."""

    def list_sources(self) -> list[str]:
        """Enumerate the indexes/collections exposed to the public API."""

    def scan_fields(self) -> dict[str, Any]:
        """Return the backend field mapping used by ``/admin/v1/setup/scan-fields``."""

    # Query translation ---------------------------------------------------
    def translate_query(self, query: AuthorizedQuery) -> dict[str, Any]:
        """Translate an ``AuthorizedQuery`` into the backend's DSL, scope included.

        Concrete adapters MAY expose additional keyword-only tuning knobs
        (e.g. ``size_override``, ``max_buckets_per_facet``) on top of this
        minimum signature; callers on the Protocol path must not rely on
        them.
        """

    # Read operations -----------------------------------------------------
    def search(self, query: AuthorizedQuery) -> dict[str, Any]:
        """Run a full-text search within the query's scope; raw backend response."""

    def harvest_page(
        self,
        *,
        datestamp_field: str,
        from_inclusive: str | None,
        until_exclusive: str,
        search_after: list[Any] | None,
        size: int,
        scope: PublicationScope,
    ) -> dict[str, Any]:
        """OAI-PMH page ordered by (datestamp, tie-breaker), within ``scope``."""

    def datestamp_stats(self, datestamp_field: str, scope: PublicationScope) -> dict[str, Any]:
        """``{"earliest": epoch ms | None, "missing": int}`` for OAI Identify."""

    def field_caps(self, fields: list[str]) -> dict[str, dict[str, Any]]:
        """``{field: {"types", "searchable", "aggregatable"}}`` for mapped fields."""

    def get_record(self, record_id: str, scope: PublicationScope) -> dict[str, Any] | None:
        """The record (``_source`` plus ``_id``) if it exists within ``scope``, else ``None``."""

    def record_datestamp(self, document: dict[str, Any], datestamp_field: str) -> Any | None:
        """The backend's sort value of ``datestamp_field`` for ``document``.

        The same value OAI-PMH lists are ordered and filtered on (epoch
        milliseconds for an Elasticsearch date), so GetRecord announces the
        datestamp the lists do. ``None`` when the record has none.
        """

    def get_facets(self, query: AuthorizedQuery) -> dict[str, dict[str, int]]:
        """Aggregations-only search used by the ``/v1/facets`` endpoint."""

    def suggest(self, suggestion: AuthorizedSuggestion) -> list[dict[str, Any]]:
        """Documents completing ``suggestion.prefix`` on its field, within its scope.

        The caller reads the public value through the mapper. A backend
        without a completion surface returns an empty list.
        """

    # Write operations (Sprint 22 importers) -----------------------------
    def bulk_index(self, docs: list[dict[str, Any]]) -> tuple[int, int]:
        """Index a batch of documents and return ``(ingested, failed)``.

        Each ``doc`` is the raw backend shape (not a mapped public
        ``Record``): the importer produces the same dict the backend
        would have stored itself, including an ``id`` field. Adapters
        choose the right upstream mechanism (ES ``_bulk``, future
        MeiliSearch ``POST /indexes/<idx>/documents``, SQLite FTS
        INSERT OR REPLACE, …). Implementations must:

        - never raise on a per-document failure; tally it in ``failed``
          and keep going;
        - raise ``AppError("backend_unavailable", ..., 503)`` when the
          backend itself is unreachable for the whole batch.
        """

    # Response post-processing -------------------------------------------
    @staticmethod
    def extract_facets(payload: dict[str, Any]) -> dict[str, dict[str, int]]:
        """Extract the facet payload from a raw search response.

        Kept as a staticmethod so the public ``/v1/search`` handler can
        reuse it against any backend without instantiating an adapter.
        """
