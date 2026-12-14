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

from app.errors import AppError
from app.schemas.query import NormalizedQuery


class FakeAdapter:
    """In-memory test double for the ``BackendAdapter`` Protocol.

    Returns deterministic, non-empty fixtures so the public contract
    tests (search / records / facets / suggest) can run without a real
    Elasticsearch backend. Kept intentionally simple — a single hit,
    one facet, one suggestion family.

    ``bulk_index`` appends incoming documents to :attr:`stored` so
    Sprint 22 importer tests can assert what the importer sent.
    """

    def __init__(self) -> None:
        self.stored: list[dict[str, Any]] = []
        # Index mapping seen by ``field_caps`` (R2.15/R2.16). Tests edit it.
        self.mapped_fields: dict[str, str] = {
            "id": "keyword",
            "type": "keyword",
            "title": "text",
            "title.keyword": "keyword",
            "modified": "date",
        }
        # OAI-PMH harvest store, read by ``harvest_page``. Tests replace it.
        self.oai_docs: list[dict[str, Any]] = [
            {"id": "1", "type": "object", "title": "Test title", "modified": "2024-01-01T00:00:00Z"}
        ]
        self.harvest_calls = 0

    def detect(self) -> dict[str, Any]:
        return {"detected": True, "version": {"number": "8.0.0"}}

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

    def translate_query(self, query: NormalizedQuery, **_: Any) -> dict[str, Any]:
        return {"query": query.model_dump(mode="python")}

    def search(self, query: NormalizedQuery) -> dict[str, Any]:
        return {
            "hits": {
                "total": {"value": 1},
                "hits": [
                    {
                        "_source": {
                            "id": "1",
                            "type": "object",
                            "title": "Test title",
                            "creator_csv": "A;B",
                        }
                    }
                ],
            },
            "aggregations": {"type": {"buckets": [{"key": "object", "doc_count": 1}]}},
        }

    def harvest_page(
        self,
        *,
        datestamp_field: str,
        from_inclusive: str | None,
        until_exclusive: str,
        search_after: list[Any] | None,
        size: int,
    ) -> dict[str, Any]:
        """In-memory version of the harvest contract (filter, order, look-ahead).

        Like Elasticsearch, datestamps are compared as instants and the date
        sort value is epoch milliseconds.
        """
        self.harvest_calls += 1

        def instant(raw: Any) -> datetime | None:
            if not isinstance(raw, str):
                return None
            try:
                parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            except ValueError:
                return None
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)

        low = instant(from_inclusive)
        high = instant(until_exclusive)
        rows = []
        for doc in self.oai_docs:
            stamp = instant(doc.get(datestamp_field))
            if stamp is None or (low and stamp < low) or (high and stamp >= high):
                continue
            if doc.get("id") in (None, ""):  # no tie-breaker value: not harvestable
                continue
            rows.append(([int(stamp.timestamp() * 1000), str(doc.get("id"))], doc))
        rows.sort(key=lambda row: row[0])
        total = len(rows)
        if search_after:
            rows = [row for row in rows if row[0] > list(search_after)]
        hits = [{"_source": dict(doc), "sort": key} for key, doc in rows[:size]]
        return {"hits": {"total": {"value": total}, "hits": hits}}

    def datestamp_stats(self, datestamp_field: str) -> dict[str, Any]:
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

    def get_record(self, record_id: str) -> dict[str, Any] | None:
        if record_id == "missing":
            return None
        return {"id": record_id, "type": "object", "title": "By ID"}

    def record_datestamp(self, document: dict[str, Any], datestamp_field: str) -> Any | None:
        return document.get(datestamp_field)

    def get_facets(self, query: NormalizedQuery) -> dict[str, dict[str, int]]:
        return {"type": {"object": 1}}

    def suggest(self, prefix: str, limit: int = 10) -> list[str]:
        # Deterministic suggestions for the contract tests; real adapters
        # hit the backend's completion surface.
        if not prefix:
            return []
        return [f"{prefix} result {i}" for i in range(min(limit, 3))]

    def bulk_index(self, docs: list[dict[str, Any]]) -> tuple[int, int]:
        self.stored.extend(dict(d) for d in docs)
        return len(docs), 0

    @staticmethod
    def extract_facets(payload: dict[str, Any]) -> dict[str, dict[str, int]]:
        aggs = payload.get("aggregations", {}) or {}
        result: dict[str, dict[str, int]] = {}
        for facet, values in aggs.items():
            buckets = values.get("buckets", []) if isinstance(values, dict) else []
            result[facet] = {b["key"]: b["doc_count"] for b in buckets}
        return result


class PermissiveCapsAdapter(FakeAdapter):
    """Every field exists and can be searched, sorted and aggregated.

    For wizard tests about publication itself, not about the R2.16 check.
    """

    def field_caps(self, fields: list[str]) -> dict[str, dict[str, Any]]:
        return {
            name: {"types": ["keyword"], "searchable": True, "aggregatable": True}
            for name in fields
        }
