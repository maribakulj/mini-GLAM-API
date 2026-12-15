"""File sources for the mirror (decision I-8).

Required formats: CSV (UTF-8) and Dublin Core XML; kept: MARCXML, MARC
(ISO 2709), LIDO and EAD. Each yields ``(source_record_id, raw document)``
pairs, streamed: the sync task writes them page by page.

The record key in a file is its ``id`` (SYN-03). The mode is chosen at
each import (SYN-06): *replace* builds a new generation, and only there
does an absence mean a deletion; *upsert* writes in place and never
deletes. No copy of the file is kept once the job ends (SEC-04).
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Generator, Iterator
from pathlib import Path
from typing import Any, Literal

from defusedxml.ElementTree import fromstring as _safe_fromstring, parse as _safe_parse

from app.errors import AppError
from app.importers.csv_importer import csv_encoding_for, parse_csv_bytes, parse_csv_stream
from app.importers.ead import iter_ead_docs, parse_ead_bytes
from app.importers.lido import iter_lido_elements, lido_element_to_doc, parse_lido_bytes
from app.importers.marc import (
    iter_iso2709_records,
    iter_iso2709_stream,
    iter_marcxml_records,
    iter_marcxml_root,
    marc_record_to_doc,
)

FileKind = Literal["csv", "dc_xml", "marcxml", "marc", "lido", "ead"]
FILE_KINDS: tuple[str, ...] = ("csv", "dc_xml", "marcxml", "marc", "lido", "ead")
MAX_UPLOAD_BYTES = 200 * 1024 * 1024

_DC = "http://purl.org/dc/elements/1.1/"
_OAI_DC = "http://www.openarchives.org/OAI/2.0/oai_dc/"

# Dublin Core element -> raw field, as the OAI importer names them.
_DC_FIELDS = {
    "title": "title",
    "creator": "creators",
    "contributor": "contributors",
    "subject": "subject",
    "description": "description",
    "date": "date",
    "type": "type",
    "language": "languages",
    "publisher": "publisher",
    "format": "format",
    "rights": "rights",
    "source": "source",
    "coverage": "coverage",
    "relation": "relation",
    "identifier": "identifiers",
}
_SINGLE = {"title", "description", "date", "type", "publisher", "format", "rights", "source"}


def _dc_record(element: ET.Element) -> dict[str, Any] | None:
    values: dict[str, list[str]] = {}
    for child in element:
        if not child.tag.startswith("{" + _DC + "}"):
            continue
        name = child.tag.split("}", 1)[1]
        text = (child.text or "").strip()
        if name in _DC_FIELDS and text:
            values.setdefault(name, []).append(text)
    identifiers = values.get("identifier", [])
    if not identifiers:
        return None
    doc: dict[str, Any] = {"id": identifiers[0]}
    for name, items in values.items():
        field = _DC_FIELDS[name]
        if name == "description":
            doc[field] = "\n\n".join(items)
        elif name in _SINGLE:
            doc[field] = items[0]
        else:
            doc[field] = items
    doc.setdefault("type", "record")
    return doc


def parse_dc_xml(data: bytes) -> Iterator[dict[str, Any]]:
    """Each ``oai_dc:dc`` element (or a bare ``record`` of ``dc:*``) is a record.

    The first ``dc:identifier`` is its key; a record without one is skipped
    by the parser and counted invalid by the caller.
    """
    try:
        # defusedxml: no entity expansion, no external entity (billion laughs).
        root = _safe_fromstring(data)
    except ET.ParseError as exc:
        raise AppError(
            "invalid_file", f"Not well-formed XML: {exc}", {"format": "dc_xml"}, status_code=400
        ) from exc
    yield from _dc_docs(root)


def _dc_docs(root: ET.Element) -> Iterator[dict[str, Any]]:
    containers = list(root.iter("{" + _OAI_DC + "}dc"))
    if not containers:
        containers = [
            el
            for el in root.iter()
            if el is not root and any(c.tag.startswith("{" + _DC + "}") for c in el)
        ]
        if not containers and any(c.tag.startswith("{" + _DC + "}") for c in root):
            containers = [root]
    for element in containers:
        doc = _dc_record(element)
        if doc is not None:
            yield doc


# The XML formats: how a file that is not well-formed is refused, as the
# bytes parsers of each importer refuse it (the codes stay literal, so the
# error catalogue check finds them).
_XML_MESSAGES = {
    "lido": "LIDO file is not valid XML",
    "ead": "EAD file is not valid XML",
    "marcxml": "MARCXML file is not valid XML",
}
_XML_SCOPES = {"lido": "lido", "ead": "ead", "marcxml": "marc"}


def _xml_root(kind: str, path: Path) -> ET.Element:
    """The root of the XML file at ``path``, parsed as it is read (defusedxml)."""
    try:
        root: ET.Element = _safe_parse(str(path)).getroot()
    except (ET.ParseError, ValueError) as exc:
        if kind == "dc_xml":
            raise AppError(
                "invalid_file",
                f"Not well-formed XML: {exc}",
                {"format": "dc_xml"},
                status_code=400,
            ) from exc
        raise AppError(
            "backend_unavailable",
            f"{_XML_MESSAGES[kind]}: {exc}",
            {"scope": _XML_SCOPES[kind]},
            status_code=502,
        ) from exc
    return root


def iter_path(
    kind: str, path: Path, *, marc_flavor: str = "marc21", csv_encoding: str | None = None
) -> Generator[tuple[str, dict[str, Any]], None, None]:
    """As :func:`iter_file`, reading the file at ``path`` instead of bytes in memory.

    An upload (up to 200 MiB) is never held whole: CSV and MARC (ISO 2709)
    are read a record at a time; an XML file is parsed as it is read (its
    tree, not its bytes, is what the record extraction needs).
    """
    docs: Iterator[dict[str, Any]]
    if kind in {"csv", "marc"}:
        with path.open("rb") as handle:
            if kind == "csv":
                docs = parse_csv_stream(handle, encoding=csv_encoding_for(csv_encoding))
            else:
                docs = _marc_docs(iter_iso2709_stream(handle), marc_flavor)
            yield from _keyed(docs)
        return
    if kind != "dc_xml" and kind not in _XML_MESSAGES:
        raise _unknown(kind)
    root = _xml_root(kind, path)
    if kind == "dc_xml":
        docs = _dc_docs(root)
    elif kind == "lido":
        docs = (
            doc
            for doc in (lido_element_to_doc(el) for el in iter_lido_elements(root))
            if doc is not None
        )
    elif kind == "ead":
        docs = iter_ead_docs(root)
    else:
        docs = _marc_docs(iter_marcxml_root(root), marc_flavor)
    yield from _keyed(docs)


def _marc_docs(records: Iterator[Any], marc_flavor: str) -> Iterator[dict[str, Any]]:
    return (doc for doc in (marc_record_to_doc(r, marc_flavor) for r in records) if doc is not None)


def _unknown(kind: str) -> AppError:
    return AppError(
        "invalid_parameter",
        f"Unknown file format: {kind}",
        {"formats": list(FILE_KINDS)},
        status_code=400,
    )


def _keyed(docs: Iterator[dict[str, Any]]) -> Iterator[tuple[str, dict[str, Any]]]:
    for doc in docs:
        key = doc.get("id")
        if isinstance(key, str) and key.strip():
            yield key.strip(), doc


def iter_file(
    kind: str, data: bytes, *, marc_flavor: str = "marc21", csv_encoding: str | None = None
) -> Iterator[tuple[str, dict[str, Any]]]:
    """``(source_record_id, raw document)`` for each record of the file."""
    docs: Iterator[dict[str, Any]]
    if kind == "csv":
        docs = parse_csv_bytes(data, encoding=csv_encoding_for(csv_encoding))
    elif kind == "dc_xml":
        docs = parse_dc_xml(data)
    elif kind == "lido":
        docs = parse_lido_bytes(data)
    elif kind == "ead":
        docs = parse_ead_bytes(data)
    elif kind in {"marc", "marcxml"}:
        records = iter_iso2709_records(data) if kind == "marc" else iter_marcxml_records(data)
        docs = _marc_docs(records, marc_flavor)
    else:
        raise _unknown(kind)
    yield from _keyed(docs)
