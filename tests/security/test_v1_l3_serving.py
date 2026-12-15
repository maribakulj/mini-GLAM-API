"""Lot L3-e: the public surfaces serve Silene's own store (D-1, I-6, I-7).

* a stored record is read back with only the fields the live publication
  still displays (withdrawing a field takes effect at once, D-1);
"""

from __future__ import annotations

from app.adapters.mirror.records import MirrorRecordView
from tests._publication import published

STORED = {
    "id": "rec-1",
    "type": "book",
    "title": "Les Misérables",
    "description": "Roman",
    "creators": ["Hugo"],
    "links": {"iiif_manifest": "https://iiif.example.org/m.json", "source": "https://x.org/1"},
}


def test_a_withdrawn_field_is_never_read_back() -> None:
    cfg = published()
    view = MirrorRecordView(cfg.publication)
    assert view.map_record(STORED).description == "Roman"
    del cfg.publication.fields["description"]
    record = view.map_record(STORED).model_dump(exclude_none=True)
    assert "description" not in record
    assert record["title"] == "Les Misérables"


def test_a_dotted_approval_keeps_only_its_part_of_a_block() -> None:
    cfg = published(
        {
            "mapping": {
                "id": {"source": "id"},
                "type": {"source": "type"},
                "links.iiif_manifest": {"source": "manifest"},
            }
        },
        fields={
            "id": {"display": True},
            "type": {"display": True},
            "links.iiif_manifest": {"display": True},
        },
    )
    record = MirrorRecordView(cfg.publication).map_record(STORED).model_dump(exclude_none=True)
    assert record["links"] == {"iiif_manifest": "https://iiif.example.org/m.json"}
    assert "title" not in record


def test_suggestion_values_come_from_displayed_fields_only() -> None:
    cfg = published()
    view = MirrorRecordView(cfg.publication)
    assert view.field_values("title", {"title": " Les Misérables "}) == ["Les Misérables"]
    assert view.field_values("rights", {"rights": "secret"}) == []
