"""CSV flat-file importer (Sprint 25).

The lowest common denominator for every SIGB/DAMS the admin wizard
cannot talk to directly: export the catalogue to a spreadsheet,
save as CSV, upload it to a ``csv_file`` source; :mod:`app.sync.files`
reads it with :func:`parse_csv_bytes` into Silene's own store.

Header-driven by design — the first row names each column, and
those names become keys on the backend document. The mapping
wizard then routes those keys onto the public ``Record`` shape, so
CSV integrates with the Sprint 23 ``library`` / ``museum`` /
``archive`` profiles without any per-importer config.

Multi-valued columns (authors, subjects, classifications) can use
a ``|`` separator inside the cell; the importer splits on it and
trims each value. An empty cell becomes ``""`` (the mapper drops it
later in ``first_non_empty`` / ``url_passthrough`` modes).

We use the stdlib ``csv`` module with dialect sniffing so a
semicolon-separated export from French Excel ingests the same way
as a comma-separated one from LibreOffice.
"""

from __future__ import annotations

import codecs
import csv
import io
from collections.abc import Iterable, Iterator
from typing import IO, Any

from app.errors import AppError

DEFAULT_LIST_SEPARATOR = "|"


# Columns that should always be split on the list separator, regardless
# of whether the operator knows about the ``|`` convention. Matches the
# plural field names across the library / museum / archive profiles.
_ALWAYS_LIST = frozenset({"creators", "subject", "subjects", "authors", "identifiers", "languages"})


def _detect_dialect(sample: str) -> csv.Dialect | type[csv.Dialect]:
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        return csv.excel


def _split_cell(column: str, raw: str, list_separator: str) -> Any:
    raw = raw.strip()
    if not raw:
        return ""
    if column in _ALWAYS_LIST or list_separator in raw:
        parts = [p.strip() for p in raw.split(list_separator) if p.strip()]
        if column in _ALWAYS_LIST:
            return parts
        # Single value with no separator → keep as scalar.
        return parts[0] if len(parts) == 1 else parts
    return raw


# Encodings an operator can pick for a CSV source (audit 2026-12, P3.10).
# Spreadsheet exports on Windows are typically cp1252; everything else
# should be UTF-8. Decoding is strict: mojibake is never ingested.
SUPPORTED_CSV_ENCODINGS: frozenset[str] = frozenset(
    {"utf-8", "utf-8-sig", "cp1252", "latin-1", "iso-8859-15", "mac-roman"}
)
DEFAULT_CSV_ENCODING = "utf-8"


def csv_encoding_for(raw: str | None) -> str:
    """Encoding declared on a source (stored in ``metadata_prefix``)."""
    value = (raw or "").strip().lower()
    return value if value in SUPPORTED_CSV_ENCODINGS else DEFAULT_CSV_ENCODING


def _decode(data: bytes, encoding: str) -> str:
    codec = "utf-8-sig" if encoding in {"utf-8", "utf-8-sig"} else encoding
    try:
        return data.decode(codec)
    except UnicodeDecodeError as exc:
        raise AppError(
            "invalid_parameter",
            f"CSV file is not valid {encoding} (byte {exc.start}). Re-save it as UTF-8, "
            "or declare its encoding on the source (e.g. cp1252 for Excel on Windows).",
            {"scope": "csv", "encoding": encoding, "offset": exc.start},
            status_code=400,
        ) from exc


def parse_csv_bytes(
    data: bytes,
    *,
    list_separator: str = DEFAULT_LIST_SEPARATOR,
    encoding: str = DEFAULT_CSV_ENCODING,
) -> Iterator[dict[str, Any]]:
    """Yield one backend document per non-empty CSV row.

    The first row is treated as the header. Column names become keys
    on the emitted doc. Rows missing an ``id`` column are skipped —
    nothing downstream can reference them. Quoted cells may span
    several lines (the reader sees the raw stream, not split lines).
    """

    text = _decode(data, encoding)
    if not text.strip():
        return
    yield from _docs(io.StringIO(text, newline=""), text[:4096], list_separator)


_SAMPLE_CHARS = 4096
_STREAM_CHUNK = 1024 * 1024


def _first_invalid_byte(handle: IO[bytes], codec: str) -> int:
    """Where ``handle`` stops being ``codec``: the byte offset, read again from the start."""
    handle.seek(0)
    decoder = codecs.getincrementaldecoder(codec)("strict")
    position = 0
    while chunk := handle.read(_STREAM_CHUNK):
        try:
            decoder.decode(chunk)
        except UnicodeDecodeError as exc:
            pending = len(exc.object) - len(chunk)
            return position - pending + exc.start
        position += len(chunk)
    return position


def parse_csv_stream(
    handle: IO[bytes],
    *,
    list_separator: str = DEFAULT_LIST_SEPARATOR,
    encoding: str = DEFAULT_CSV_ENCODING,
) -> Iterator[dict[str, Any]]:
    """As :func:`parse_csv_bytes`, from a seekable binary file read as a stream.

    The file is decoded as it is read (strict, as the bytes version), so
    a large upload is never held whole in memory (lot L6 review).
    """
    codec = "utf-8-sig" if encoding in {"utf-8", "utf-8-sig"} else encoding
    text = io.TextIOWrapper(handle, encoding=codec, errors="strict", newline="")
    try:
        sample = text.read(_SAMPLE_CHARS)
        while sample and not sample.strip():
            more = text.read(_STREAM_CHUNK)
            if not more:
                return
            sample = more[:_SAMPLE_CHARS]
        if not sample:
            return
        text.seek(0)
        yield from _docs(text, sample, list_separator)
    except UnicodeDecodeError:
        offset = _first_invalid_byte(handle, codec)
        raise AppError(
            "invalid_parameter",
            f"CSV file is not valid {encoding} (byte {offset}). Re-save it as UTF-8, "
            "or declare its encoding on the source (e.g. cp1252 for Excel on Windows).",
            {"scope": "csv", "encoding": encoding, "offset": offset},
            status_code=400,
        ) from None
    finally:
        text.detach()


def _docs(lines: Iterable[str], sample: str, list_separator: str) -> Iterator[dict[str, Any]]:
    """The documents of the CSV ``lines`` (the first is the header)."""
    dialect = _detect_dialect(sample)
    reader = csv.reader(lines, dialect=dialect)
    try:
        header = next(reader)
    except StopIteration:
        return
    header = [h.strip() for h in header]
    if not any(h.lower() == "id" for h in header):
        raise AppError(
            "invalid_parameter",
            "CSV file must have a column named 'id' (any case).",
            {"scope": "csv", "columns": header},
            status_code=400,
        )
    id_index = next(i for i, h in enumerate(header) if h.lower() == "id")
    for row in reader:
        if not row or all(not cell.strip() for cell in row):
            continue
        if len(row) < len(header):
            row = list(row) + [""] * (len(header) - len(row))
        row_id = row[id_index].strip()
        if not row_id:
            continue
        doc: dict[str, Any] = {}
        for column, cell in zip(header, row, strict=False):
            if not column:
                continue
            if column.lower() == "id":
                doc["id"] = row_id
                continue
            value = _split_cell(column, cell, list_separator)
            if value == "":
                continue
            doc[column] = value
        if "type" not in doc:
            doc["type"] = "record"
        yield doc
