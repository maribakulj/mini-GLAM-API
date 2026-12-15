"""Stored records, read back as published now (decision D-1, spec V1 §8.2).

The mirror holds the projection made at synchronisation time. Display
approval may have been withdrawn since: every read keeps only the fields
the live publication still displays, so withdrawing a field takes effect
at once, without a new synchronisation. The view has the two methods
the public routes call on :class:`~app.mappers.schema_mapper.SchemaMapper`.
"""

from __future__ import annotations

from typing import Any

from app.publication.models import PublicationConfig
from app.schemas.record import Record


class MirrorRecordView:
    """``map_record`` / ``field_values`` over stored records."""

    def __init__(self, publication: PublicationConfig) -> None:
        self.publication = publication

    def _displayed(self, doc: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key, value in doc.items():
            if self.publication.displays(key):
                if isinstance(value, dict):
                    # A dotted rule may approve less than the whole block.
                    value = {
                        k: v for k, v in value.items() if self.publication.displays(f"{key}.{k}")
                    }
                out[key] = value
                continue
            if isinstance(value, dict):
                kept = {k: v for k, v in value.items() if self.publication.displays(f"{key}.{k}")}
                if kept:
                    out[key] = kept
        return out

    def map_record(self, doc: dict[str, Any]) -> Record:
        return Record.model_validate(self._displayed(doc))

    def field_values(self, public_field: str, doc: dict[str, Any]) -> list[str]:
        if not self.publication.displays(public_field):
            return []
        node: Any = doc.get(public_field)  # a suggestion document is flat
        if node is None:
            node = doc
            for part in public_field.split("."):
                node = node.get(part) if isinstance(node, dict) else None
        items = node if isinstance(node, list) else [node]
        out: list[str] = []
        for item in items:
            if isinstance(item, str) and item.strip():
                out.append(item.strip())
            elif isinstance(item, (int, float)) and not isinstance(item, bool):
                out.append(str(item))
        return out
