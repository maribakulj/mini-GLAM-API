"""What a Solr schema says a field can do (CON-06, wizard field scan).

Solr describes fields by a field type whose Java class decides how the
field is searched, sorted and faceted. Silene's capability checks speak
the Elasticsearch vocabulary (``keyword``, ``text``, ``date``...): the
class is translated here, so the checks stay engine-neutral.
"""

from __future__ import annotations

from typing import Any

# Java class (last segment) -> type name used by the capability checks.
_CLASS_TYPES: dict[str, str] = {
    "StrField": "keyword",
    "UUIDField": "keyword",
    "EnumFieldType": "keyword",
    "EnumField": "keyword",
    "TextField": "text",
    "SortableTextField": "text",
    "BoolField": "boolean",
    "DatePointField": "date",
    "TrieDateField": "date",
    # A range per value: neither sortable nor a single datestamp.
    "DateRangeField": "date_range",
    "IntPointField": "integer",
    "TrieIntField": "integer",
    "LongPointField": "long",
    "TrieLongField": "long",
    "FloatPointField": "float",
    "TrieFloatField": "float",
    "DoublePointField": "double",
    "TrieDoubleField": "double",
}
# Tokenized text: searchable, never a sort or facet key.
_TOKENIZED = frozenset({"TextField"})
# Analysed when searched: a term filter never matches the whole value
# (a SortableTextField sorts and facets on its docValues copy only).
_ANALYSED = frozenset({"TextField", "SortableTextField"})


def class_name(raw: Any) -> str:
    """``solr.StrField`` / ``org.apache.solr.schema.StrField`` -> ``StrField``."""
    return str(raw or "").rsplit(".", 1)[-1]


def type_name(java_class: str) -> str:
    """The capability-check type of a Solr field type class."""
    return _CLASS_TYPES.get(java_class, java_class.lower() or "unknown")


def field_types(payload: Any) -> dict[str, str]:
    """``{field type name: class}`` from a ``/schema/fieldtypes`` answer."""
    entries = payload.get("fieldTypes") if isinstance(payload, dict) else None
    out: dict[str, str] = {}
    for entry in entries or []:
        if isinstance(entry, dict) and isinstance(entry.get("name"), str):
            out[entry["name"]] = class_name(entry.get("class"))
    return out


def field_capability(entry: dict[str, Any], classes: dict[str, str]) -> dict[str, Any]:
    """``{"types", "searchable", "aggregatable", "exact", "multi_valued"}`` of one field.

    ``entry`` is a ``/schema/fields?showDefaults=true`` item: its
    properties are already resolved against its field type. A field sorts
    and facets on doc values, or on an uninverted index; tokenized text
    does neither. ``exact``: a ``term`` filter matches its whole value
    (searchable and not analysed). Solr sorts on a single-valued field
    only: ``multi_valued`` says which.
    """
    java_class = classes.get(str(entry.get("type")), "")
    tokenized = java_class in _TOKENIZED
    indexed = bool(entry.get("indexed"))
    doc_values = bool(entry.get("docValues"))
    uninvertible = bool(entry.get("uninvertible", True))
    searchable = indexed or (doc_values and not tokenized)
    return {
        "types": [type_name(java_class)],
        "searchable": searchable,
        "aggregatable": not tokenized and (doc_values or (indexed and uninvertible)),
        "exact": searchable and java_class not in _ANALYSED,
        "multi_valued": bool(entry.get("multiValued")),
    }


def schema_fields(payload: Any) -> list[dict[str, Any]]:
    """The field entries of a ``/schema/fields`` answer."""
    entries = payload.get("fields") if isinstance(payload, dict) else None
    return [e for e in entries or [] if isinstance(e, dict) and isinstance(e.get("name"), str)]
