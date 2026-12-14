"""Search-engine adapter Protocol (direct mode).

A direct search engine (Elasticsearch, OpenSearch, Solr) plugs into
Silene as a :class:`BackendAdapter`: the typed read and harvest contracts
of :mod:`app.connectors.contracts`, plus the probes the administration
uses (detection, health, field scan, query translation for debugging).

Adding an engine:
    1. Implement the methods below. Every failure is a
       :class:`~app.connectors.errors.ConnectorError` of a known kind.
    2. Register it in :mod:`app.adapters.factory`.
    3. Test it behind ``httpx.MockTransport`` (``isinstance(a,
       BackendAdapter)``) and in ``tests/real_backend`` against the real
       engine.

``bulk_index`` is the write path of the legacy importers into the engine
they read; it leaves with lot L3, when the importers write to the index
Silene owns (decision D-2).
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from app.connectors.contracts import HarvestAdapter, ReadAdapter
from app.publication.scope import AuthorizedQuery


@runtime_checkable
class BackendAdapter(ReadAdapter, HarvestAdapter, Protocol):
    """A direct search engine: reads, harvest, administration probes."""

    # Identification / liveness -------------------------------------------
    def detect(self) -> dict[str, Any]:
        """The engine's version metadata; refuses the wrong product or version."""
        ...

    def health(self) -> dict[str, Any]:
        """Cluster health detail, for administrators only."""
        ...

    def ready(self) -> bool:
        """Whether the configured index can answer a search now (``/v1/readyz``)."""
        ...

    def list_sources(self) -> list[str]:
        """Indexes/collections the engine holds (administration)."""
        ...

    def scan_fields(self) -> dict[str, Any]:
        """The engine's field mapping (setup wizard)."""
        ...

    def field_caps(self, fields: list[str]) -> dict[str, dict[str, Any]]:
        """``{field: {"types", "searchable", "aggregatable"}}`` for ``fields``."""
        ...

    def translate_query(self, query: AuthorizedQuery) -> dict[str, Any]:
        """The native request for ``query``, scope included (admin debugging only)."""
        ...

    # Legacy write path (removed in L3) -----------------------------------
    def bulk_index(self, docs: list[dict[str, Any]]) -> tuple[int, int]:
        """Index a batch of documents; ``(ingested, failed)``."""
        ...
