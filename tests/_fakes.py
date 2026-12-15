"""Shared test doubles.

Lives outside ``conftest.py`` on purpose: ``conftest.py`` is a pytest
plugin, not a normal importable module, so depending on it from other
tests is fragile (and fails outright when ``tests/`` is not a package,
which is the default pytest layout). Put test helpers the suite needs
to import by name here instead.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.adapters.base import AliasLayout
from app.connectors.contracts import (
    Capabilities,
    Checkpoint,
    HarvestItem,
    HarvestPage,
    HarvestSession,
    SearchPage,
    SyncWindow,
)
from app.errors import AppError
from app.publication.scope import (
    AuthorizedQuery,
    AuthorizedSuggestion,
    PublicationScope,
    compile_scope,
)

# What a search engine offers: every gated capability (CON-06).
FULL_CAPABILITIES = Capabilities(
    text_search=True,
    lookup=True,
    filters=True,
    facets=True,
    sorts=True,
    suggest=True,
    date_range=True,
    enumeration=True,
    exact_totals=True,
    deletions=False,
    max_depth=10_000,
    visibility="predicate",
)


def full_capabilities(*_: Any) -> Capabilities:
    """``capabilities`` for ad hoc test doubles: a full search engine."""
    return FULL_CAPABILITIES


class FakeAdapter:
    """In-memory test double for the ``BackendAdapter`` Protocol.

    Returns deterministic, non-empty fixtures so the public contract
    tests (search / records / facets / suggest) can run without a real
    Elasticsearch backend. Kept intentionally simple — a single hit,
    one facet, one suggestion family.
    """

    def __init__(self) -> None:
        # Index mapping seen by ``field_caps`` (R2.15/R2.16). Tests edit it.
        self.mapped_fields: dict[str, str] = {
            "id": "keyword",
            "type": "keyword",
            "title": "text",
            "title.keyword": "keyword",
            "modified": "date",
        }
        # OAI-PMH harvest store, read by ``next``. Tests replace it.
        self.oai_docs: list[dict[str, Any]] = [
            {"id": "1", "type": "object", "title": "Test title", "modified": "2024-01-01T00:00:00Z"}
        ]
        self.harvest_calls = 0
        # Root version ``detect`` reports: in the tested 8.15 line, so a
        # serving configuration is level B (decision I-2). Tests change it.
        self.version_number = "8.15.3"
        # Indices behind the configured name (``alias_layout``). Tests change it.
        self.layout = AliasLayout(indices=("records",))
        # Every publication scope the fake was asked to enforce, in order.
        self.scopes: list[PublicationScope] = []

    def detect(self) -> dict[str, Any]:
        return {"detected": True, "version": {"number": self.version_number}}

    def health(self) -> dict[str, Any]:
        return {"status": "green"}

    def ready(self) -> bool:
        # Fakes model readiness through ``health`` so one override drives both.
        try:
            return str(self.health().get("status", "")).lower() != "red"
        except AppError:
            return False

    def list_sources(self) -> list[str]:
        return ["records"]

    def scan_fields(self) -> dict[str, Any]:
        return {"records": {"mappings": {"properties": {"title": {"type": "text"}}}}}

    def translate_query(self, authorized: AuthorizedQuery, **_: Any) -> dict[str, Any]:
        return {
            "query": authorized.query.model_dump(mode="python"),
            "scope": compile_scope(authorized.scope),
        }

    def search(self, authorized: AuthorizedQuery) -> SearchPage:
        self.scopes.append(authorized.scope)
        return SearchPage(
            documents=({"id": "1", "type": "object", "title": "Test title", "creator_csv": "A;B"},),
            total=1,
            facets={"type": {"object": 1}} if authorized.query.facets else {},
        )

    def capabilities(self) -> Capabilities:
        return FULL_CAPABILITIES

    def alias_layout(self, identifier_field: str | None) -> AliasLayout:
        # One concrete index unless a test says otherwise (DP-10).
        return self.layout

    def begin(
        self, scope: PublicationScope, window: SyncWindow, *, datestamp_field: str, page_size: int
    ) -> HarvestSession:
        return HarvestSession(
            scope=scope, window=window, datestamp_field=datestamp_field, page_size=page_size
        )

    def next(self, session: HarvestSession, checkpoint: Checkpoint | None) -> HarvestPage:
        """In-memory version of the harvest contract (filter, order, checkpoint).

        Like Elasticsearch, datestamps are compared as instants and the date
        sort value is epoch milliseconds.
        """
        self.harvest_calls += 1
        self.scopes.append(session.scope)

        def instant(raw: Any) -> datetime | None:
            if not isinstance(raw, str):
                return None
            try:
                parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            except ValueError:
                return None
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)

        low = instant(session.window.from_inclusive)
        high = instant(session.window.until_exclusive)
        rows = []
        for doc in self.oai_docs:
            stamp = instant(doc.get(session.datestamp_field))
            if stamp is None or (low and stamp < low) or (high and stamp >= high):
                continue
            if doc.get("id") in (None, ""):  # no tie-breaker value: not harvestable
                continue
            rows.append(((int(stamp.timestamp() * 1000), str(doc.get("id"))), doc))
        rows.sort(key=lambda row: row[0])
        total = len(rows)
        if checkpoint:
            rows = [row for row in rows if row[0] > tuple(checkpoint)]
        items = tuple(
            HarvestItem(document=dict(doc), datestamp=key[0], checkpoint=key)
            for key, doc in rows[: session.page_size]
        )
        return HarvestPage(items=items, total=total)

    def datestamp_stats(self, datestamp_field: str, scope: PublicationScope) -> dict[str, Any]:
        self.scopes.append(scope)
        stamps = []
        for doc in self.oai_docs:
            raw = doc.get(datestamp_field)
            if isinstance(raw, str):
                parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                stamps.append(parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc))
        earliest = min(stamps).timestamp() * 1000 if stamps else None
        return {"earliest": earliest, "missing": len(self.oai_docs) - len(stamps)}

    def field_caps(self, fields: list[str]) -> dict[str, dict[str, Any]]:
        """Capabilities from ``self.mapped_fields`` (``{name: es_type}``)."""
        caps: dict[str, dict[str, Any]] = {}
        for name in fields:
            es_type = self.mapped_fields.get(name)
            if es_type is None:
                continue
            caps[name] = {
                "types": [es_type],
                "searchable": True,
                "aggregatable": es_type != "text",
            }
        return caps

    def get_record(self, record_id: str, scope: PublicationScope) -> dict[str, Any] | None:
        self.scopes.append(scope)
        if record_id == "missing":
            return None
        return {"id": record_id, "type": "object", "title": "By ID"}

    def record_datestamp(self, document: dict[str, Any], datestamp_field: str) -> Any | None:
        return document.get(datestamp_field)

    def get_facets(self, authorized: AuthorizedQuery) -> dict[str, dict[str, int]]:
        self.scopes.append(authorized.scope)
        return {"type": {"object": 1}}

    def suggest(self, suggestion: AuthorizedSuggestion) -> list[dict[str, Any]]:
        # Deterministic candidate documents for the contract tests; the
        # route reads the suggested values through the mapper.
        self.scopes.append(suggestion.scope)
        if not suggestion.prefix:
            return []
        field = suggestion.backend_field
        return [
            {"id": str(i), "type": "object", field: f"{suggestion.prefix} result {i}"}
            for i in range(min(suggestion.limit, 3))
        ]


class PermissiveCapsAdapter(FakeAdapter):
    """Every field exists and can be searched, sorted and aggregated.

    For wizard tests about publication itself, not about the R2.16 check.
    """

    def field_caps(self, fields: list[str]) -> dict[str, dict[str, Any]]:
        return {
            name: {"types": ["keyword"], "searchable": True, "aggregatable": True}
            for name in fields
        }


def harvest_page(
    adapter: Any,
    *,
    datestamp_field: str,
    from_inclusive: str | None,
    until_exclusive: str,
    search_after: list[Any] | None,
    size: int,
    scope: PublicationScope,
) -> HarvestPage:
    """One harvest page through ``begin``/``next``, in one call."""
    session = adapter.begin(
        scope,
        SyncWindow(until_exclusive=until_exclusive, from_inclusive=from_inclusive),
        datestamp_field=datestamp_field,
        page_size=size,
    )
    return adapter.next(session, tuple(search_after) if search_after else None)  # type: ignore[no-any-return]


class ListSink:
    """Collects what a parser would write (the parsers' ``bulk_index`` callable).

    Imports never write to the engine Silene reads (decision D-2); parser
    tests hand them this sink instead.
    """

    def __init__(self) -> None:
        self.docs: list[dict[str, Any]] = []

    def __call__(self, docs: list[dict[str, Any]]) -> tuple[int, int]:
        self.docs.extend(dict(d) for d in docs)
        return len(docs), 0
