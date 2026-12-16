"""Reading an SRU 1.1 / 1.2 server into the mirror (lot L5-a, decision I-40).

SRU is read in mirror mode only, one source per database (the database is
the path of the source address, and the collection). What Silene reads is
what the server answers anonymously: SRU knows neither public nor private,
so the operator acknowledges that surface (``verified_public_surface``),
and the acknowledgement names the index servers that serve records their
catalogue hides (decision I-40).

The client:

* reads ``explain`` first (version, database, indexes, record schemas,
  ``maximumRecords``), asking for 1.2 and accepting the 1.1 a server
  answers; 1.1 ≤ v < 1.3 only, an SRU 2.0 answer is outside the range;
* lists a database with ``cql.allRecords = 1`` and ``startRecord``, by
  pages no larger than the explain allows, within page, time and
  ``Retry-After`` bounds. A server that refuses ``cql.allRecords`` is
  level D: no other "everything" query is invented
  (``409 enumeration_refused``);
* asks for the record schema the explain announces under the standard
  identifier of the format chosen (Dublin Core or MARCXML), never a
  guessed name, and checks the schema and the namespace of every record
  it gets: a server may answer MARCXML to a Dublin Core request without
  any diagnostic (``502 record_schema_mismatch``);
* turns SRU diagnostics into :class:`~app.connectors.errors.ConnectorError`
  kinds, surrogate (per record) diagnostics included: none is skipped;
* builds and escapes every CQL query itself: none comes from a caller.

A synchronisation is always full (SRU has no usable datestamp). The count
read must equal ``numberOfRecords``, which must not move between pages,
and no record may come twice; otherwise ``409 source_changed`` and
nothing is withdrawn. A published record the run did not read is
withdrawn by difference, after it is asked for again by identifier when
the operator chose the exact identifier index the explain announces
(:func:`still_present`): that index must first find a record the run
read, and only it (``409 id_index_unusable`` otherwise).

Transport rules are those of the other connectors: anonymous, no
redirect followed, a bounded answer, an address without credentials,
query string or fragment. Nothing is ever written to the server.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import unquote, urlsplit

import httpx
from defusedxml.ElementTree import fromstring as _safe_fromstring

from app.connectors.errors import ConnectorError
from app.errors import AppError
from app.importers.marc import marcxml_record_to_doc
from app.importers.oaipmh import dc_fields
from app.sync.harvest import fetch

RecordFormat = Literal["dc", "marc21", "unimarc"]
RECORD_FORMATS: tuple[RecordFormat, ...] = ("dc", "marc21", "unimarc")
SUPPORTED_VERSIONS = ("1.2", "1.1")

SRW_NS = "http://www.loc.gov/zing/srw/"
SRU2_NS = "http://docs.oasis-open.org/ns/search-ws/sruResponse"
DIAG_NS = "http://www.loc.gov/zing/srw/diagnostic/"
ZEEREX_NS = "http://explain.z3950.org/dtd/2.0/"
MARC_NS = "http://www.loc.gov/MARC21/slim"
DC_ROOTS = frozenset(
    {
        "{info:srw/schema/1/dc-schema}dc",
        "{http://www.openarchives.org/OAI/2.0/oai_dc/}dc",
    }
)
DIAGNOSTIC_SCHEMA = "info:srw/schema/1/diagnostics-v1.1"
DIAGNOSTIC_PREFIX = "info:srw/diagnostic/1/"
# The standard identifier of the schema each format is read in.
SCHEMA_IDENTIFIERS: dict[str, str] = {
    "dc": "info:srw/schema/1/dc-v1.1",
    "marc21": "info:srw/schema/1/marcxml-v1.1",
    "unimarc": "info:srw/schema/1/marcxml-v1.1",
}
ALL_RECORDS = "cql.allRecords = 1"

PAGE_SIZE = 100
MAX_PAGES = 10_000
MAX_SECONDS = 6 * 3600.0
# Identifiers asked for in one request, records checked before a withdrawal.
ID_BATCH = 20
MAX_CHECKED = 100_000
CHECK_SECONDS = 3600.0

_INDEX_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}(\.[A-Za-z][A-Za-z0-9_-]{0,63})?$")
_CQL_SPECIAL = re.compile(r'([\\"*?^])')
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _tag(ns: str, name: str) -> str:
    return f"{{{ns}}}{name}"


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def database_url(raw: str) -> str:
    """The SRU address of one database, as the operator typed it.

    No credentials, query string or fragment (``400 invalid_parameter``);
    the path names the database. Nothing is fetched.
    """
    from app.connectors.detection import normalize_target

    try:
        return normalize_target(raw).url
    except ConnectorError as exc:
        raise AppError(
            "invalid_parameter", exc.message, {"field": "url"}, status_code=400
        ) from None


def database_name(url: str) -> str | None:
    """The database an address reads: the last segment of its path."""
    segments = [s for s in urlsplit(url).path.split("/") if s]
    return unquote(segments[-1]) if segments else None


def check_record_format(value: str | None) -> RecordFormat:
    """``dc``, ``marc21`` or ``unimarc``; ``ValueError`` otherwise (explicit)."""
    text = (value or "").strip().lower()
    for fmt in RECORD_FORMATS:
        if text == fmt:
            return fmt
    raise ValueError(
        "an SRU source names the record format it reads: dc, marc21 or unimarc (metadata_prefix)"
    )


def check_index(value: str | None) -> str | None:
    """An identifier index name (``rec.id``), or ``None``; ``ValueError`` otherwise."""
    text = (value or "").strip()
    if not text:
        return None
    if not _INDEX_RE.match(text):
        raise ValueError(
            "the identifier index of an SRU source is a CQL index name such as rec.id (set_spec)"
        )
    return text


def cql_term(value: str) -> str:
    """``value`` as a quoted CQL term: quotes, backslashes and masks escaped."""
    if _CONTROL.search(value):
        raise ConnectorError(
            "invalid_data",
            "An SRU record identifier holds a control character: it cannot be asked for again",
            {"scope": "sru"},
        )
    return '"' + _CQL_SPECIAL.sub(r"\\\1", value) + '"'


def id_query(index: str, ids: Iterable[str], version: str) -> str:
    """The CQL of an exact identifier lookup (``==`` in 1.2, ``exact`` in 1.1)."""
    if not _INDEX_RE.match(index):
        raise ConnectorError(
            "invalid_configuration", "Not a CQL index name", {"scope": "sru", "index": index}
        )
    relation = "==" if version == "1.2" else "exact"
    return " or ".join(f"{index} {relation} {cql_term(i)}" for i in ids)


# ---------------------------------------------------------------------------
# Transport and diagnostics
# ---------------------------------------------------------------------------


def _details(**extra: object) -> dict[str, object]:
    return {"scope": "sru", **extra}


def _get_xml(
    client: httpx.Client,
    url: str,
    params: dict[str, str],
    *,
    sleep: Callable[[float], None],
    deadline: float | None,
    clock: Callable[[], float],
) -> ET.Element:
    try:
        body = fetch(client, url, params, sleep=sleep, what="SRU", deadline=deadline, clock=clock)
    except AppError as exc:
        cause = exc.__cause__
        status = cause.response.status_code if isinstance(cause, httpx.HTTPStatusError) else None
        if status in {401, 403}:
            raise ConnectorError(
                "access_denied",
                "The SRU server refuses anonymous access",
                _details(status_code=status),
            ) from exc
        if status == 404:
            raise ConnectorError(
                "invalid_configuration",
                "The SRU server does not know this address or database (404)",
                _details(status_code=status),
                code="backend_rejected_request",
            ) from exc
        if status == 429:
            raise ConnectorError(
                "quota", "The SRU server asks Silene to slow down", _details(status_code=status)
            ) from exc
        raise
    try:
        root: ET.Element = _safe_fromstring(body)
    except (ET.ParseError, ValueError) as exc:
        raise ConnectorError(
            "invalid_data", "The SRU server did not answer XML", _details()
        ) from exc
    return root


@dataclass(frozen=True)
class Diagnostic:
    uri: str
    message: str
    details: str

    @property
    def number(self) -> int | None:
        if not self.uri.startswith(DIAGNOSTIC_PREFIX):
            return None
        tail = self.uri[len(DIAGNOSTIC_PREFIX) :]
        return int(tail) if tail.isdigit() else None


def _diagnostic(element: ET.Element) -> Diagnostic:
    return Diagnostic(
        uri=(element.findtext(_tag(DIAG_NS, "uri")) or "").strip(),
        message=(element.findtext(_tag(DIAG_NS, "message")) or "").strip(),
        details=(element.findtext(_tag(DIAG_NS, "details")) or "").strip(),
    )


def _diagnostics(root: ET.Element) -> list[Diagnostic]:
    return [
        _diagnostic(d)
        for d in root.findall(f"{_tag(SRW_NS, 'diagnostics')}/{_tag(DIAG_NS, 'diagnostic')}")
    ]


def diagnostic_error(diag: Diagnostic, what: str) -> ConnectorError:
    """An SRU diagnostic as a typed connector error (spec V1 §3.3).

    1-2 unavailable, 3 access refused, 4 unsupported operation, 5
    unsupported version; parameters (6-9), queries (10-50), schemas and
    packing (66-72), sorting (80-96) and an unknown database (235) are a
    request the server rejects; anything else is an answer Silene cannot
    use. The server's own words are kept short, in the details.
    """
    number = diag.number
    details = _details(
        diagnostic=diag.uri[:200],
        diagnostic_number=number,
        server_message=diag.message[:200],
        server_details=diag.details[:200],
    )
    shown = diag.message[:200] or "no message"
    message = f"The SRU server answered diagnostic {diag.uri[:200]} ({shown}) to {what}"
    if number in {1, 2}:
        return ConnectorError("unavailable", message, details)
    if number == 3:
        return ConnectorError("access_denied", message, details)
    if number == 4:
        return ConnectorError("unsupported", message, details, code="unsupported_operation")
    if number == 5:
        return ConnectorError("unsupported", message, details, code="unsupported_backend_version")
    if number is not None and (
        6 <= number <= 50 or 66 <= number <= 72 or 80 <= number <= 96 or number == 235
    ):
        return ConnectorError(
            "invalid_configuration", message, details, code="backend_rejected_request"
        )
    return ConnectorError("invalid_data", message, details)


def _record_element(record: ET.Element) -> ET.Element | None:
    """The element a ``<record>`` carries, packed as XML or as a string."""
    data = record.find(_tag(SRW_NS, "recordData"))
    if data is None:
        return None
    for child in data:
        return child
    text = (data.text or "").strip()
    if not text.startswith("<"):
        return None
    try:
        parsed: ET.Element = _safe_fromstring(text.encode("utf-8"))
    except (ET.ParseError, ValueError) as exc:
        raise ConnectorError(
            "invalid_data", "An SRU record packed as a string is not XML", _details()
        ) from exc
    return parsed


# ---------------------------------------------------------------------------
# Explain
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Schema:
    name: str
    identifier: str | None


@dataclass(frozen=True)
class Explain:
    """What a server says about itself, and the version Silene speaks to it."""

    version: str
    database: str | None
    indexes: frozenset[str]
    schemas: tuple[Schema, ...]
    maximum_records: int | None

    def schema_for(self, fmt: RecordFormat) -> Schema:
        """The announced schema of ``fmt`` (by its standard identifier); never guessed."""
        wanted = SCHEMA_IDENTIFIERS[fmt]
        for schema in self.schemas:
            if schema.identifier == wanted:
                return schema
        raise ConnectorError(
            "invalid_configuration",
            f"The SRU server's explain announces no record schema {wanted}: "
            "Silene never guesses a schema name",
            _details(identifier=wanted, announced=[s.name for s in self.schemas][:20]),
        )

    def announces(self, index: str) -> bool:
        return index.lower() in self.indexes

    def page_size(self, wanted: int = PAGE_SIZE) -> int:
        cap = self.maximum_records
        return max(1, min(wanted, cap)) if cap else max(1, wanted)

    def as_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "database": self.database,
            "indexes": sorted(self.indexes),
            "schemas": [{"name": s.name, "identifier": s.identifier} for s in self.schemas],
            "maximum_records": self.maximum_records,
        }


def explain_description(root: ET.Element) -> ET.Element | None:
    """The ZeeRex ``explain`` record of an SRU 1.x explain answer, with its serverInfo.

    ``None`` for anything else: an answer of another protocol, a
    diagnostic, or the empty explain of a server that describes nothing.
    """
    if root.tag != _tag(SRW_NS, "explainResponse"):
        return None
    record = root.find(_tag(SRW_NS, "record"))
    if record is None:
        return None
    try:
        element = _record_element(record)
    except ConnectorError:
        return None
    if element is None or element.tag != _tag(ZEEREX_NS, "explain"):
        return None
    if element.find(_tag(ZEEREX_NS, "serverInfo")) is None:
        return None
    return element


def _parse_explain(version: str, zeerex: ET.Element) -> Explain:
    z = ZEEREX_NS
    database = (zeerex.findtext(f"{_tag(z, 'serverInfo')}/{_tag(z, 'database')}") or "").strip()
    indexes: set[str] = set()
    for name in zeerex.iterfind(
        f"{_tag(z, 'indexInfo')}/{_tag(z, 'index')}/{_tag(z, 'map')}/{_tag(z, 'name')}"
    ):
        local = (name.text or "").strip()
        if not local:
            continue
        prefix = (name.get("set") or "").strip()
        indexes.add(f"{prefix}.{local}".lower() if prefix else local.lower())
    schemas = tuple(
        Schema(name=(s.get("name") or "").strip(), identifier=(s.get("identifier") or "").strip())
        for s in zeerex.iterfind(f"{_tag(z, 'schemaInfo')}/{_tag(z, 'schema')}")
        if (s.get("name") or "").strip()
    )
    maximum: int | None = None
    for setting in zeerex.iterfind(f"{_tag(z, 'configInfo')}/{_tag(z, 'setting')}"):
        text = (setting.text or "").strip()
        if setting.get("type") == "maximumRecords" and text.isdigit() and int(text) > 0:
            maximum = int(text)
    return Explain(version, database or None, frozenset(indexes), schemas, maximum)


def explain(
    client: httpx.Client,
    url: str,
    *,
    sleep: Callable[[float], None] = time.sleep,
    deadline: float | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> Explain:
    """The server's description; the version is the one it answered (1.2 or 1.1).

    1.2 is asked first; a server that refuses it with diagnostic 5 while
    answering 1.1 is asked again in 1.1, once.
    """
    asked = "1.2"
    for _attempt in range(2):
        root = _get_xml(
            client,
            url,
            {"operation": "explain", "version": asked, "recordPacking": "xml"},
            sleep=sleep,
            deadline=deadline,
            clock=clock,
        )
        if root.tag == _tag(SRU2_NS, "explainResponse"):
            raise ConnectorError(
                "unsupported",
                "The server answers SRU 2.0, outside the supported range 1.1 ≤ v < 1.3",
                _details(version="2.0"),
                code="unsupported_backend_version",
            )
        if root.tag != _tag(SRW_NS, "explainResponse"):
            raise ConnectorError(
                "invalid_data", "The address did not answer an SRU explain", _details()
            )
        got = (root.findtext(_tag(SRW_NS, "version")) or "").strip()
        diagnostics = _diagnostics(root)
        if diagnostics:
            if asked == "1.2" and diagnostics[0].number == 5 and got == "1.1":
                asked = "1.1"
                continue
            raise diagnostic_error(diagnostics[0], "explain")
        break
    if got not in SUPPORTED_VERSIONS or (asked == "1.1" and got != "1.1"):
        raise ConnectorError(
            "unsupported",
            f"The server answers SRU {got or '(no version)'}, outside the supported range "
            "1.1 ≤ v < 1.3",
            _details(version=got or None),
            code="unsupported_backend_version",
        )
    zeerex = explain_description(root)
    if zeerex is None:
        raise ConnectorError(
            "invalid_data",
            "The SRU server's explain describes nothing (no ZeeRex record with serverInfo)",
            _details(),
        )
    return _parse_explain(got, zeerex)


# ---------------------------------------------------------------------------
# searchRetrieve
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SruRecord:
    schema: str
    position: int | None
    element: ET.Element | None


@dataclass(frozen=True)
class SearchPage:
    total: int
    records: tuple[SruRecord, ...]


def _int(text: str | None) -> int | None:
    value = (text or "").strip()
    return int(value) if value.isdigit() else None


def search(
    client: httpx.Client,
    url: str,
    info: Explain,
    query: str,
    *,
    start: int,
    maximum: int,
    schema: Schema | None,
    sleep: Callable[[float], None] = time.sleep,
    deadline: float | None = None,
    clock: Callable[[], float] = time.monotonic,
    what: str = "a search",
) -> SearchPage:
    """One ``searchRetrieve`` page; every diagnostic raises, surrogate ones too."""
    params = {
        "operation": "searchRetrieve",
        "version": info.version,
        "query": query,
        "startRecord": str(start),
        "maximumRecords": str(maximum),
        "recordPacking": "xml",
    }
    if schema is not None:
        params["recordSchema"] = schema.name
    root = _get_xml(client, url, params, sleep=sleep, deadline=deadline, clock=clock)
    if root.tag != _tag(SRW_NS, "searchRetrieveResponse"):
        raise ConnectorError(
            "invalid_data", "The SRU server did not answer a searchRetrieve", _details()
        )
    got = (root.findtext(_tag(SRW_NS, "version")) or "").strip()
    if got != info.version:
        raise ConnectorError(
            "invalid_data",
            f"The SRU server answered version {got or '(none)'} to a {info.version} request",
            _details(version=got or None),
        )
    diagnostics = _diagnostics(root)
    if diagnostics:
        raise diagnostic_error(diagnostics[0], what)
    total = _int(root.findtext(_tag(SRW_NS, "numberOfRecords")))
    if total is None:
        raise ConnectorError(
            "invalid_data",
            "The SRU server did not say how many records match (numberOfRecords)",
            _details(),
        )
    records: list[SruRecord] = []
    for record in root.iterfind(f"{_tag(SRW_NS, 'records')}/{_tag(SRW_NS, 'record')}"):
        record_schema = (record.findtext(_tag(SRW_NS, "recordSchema")) or "").strip()
        element = _record_element(record)
        if record_schema == DIAGNOSTIC_SCHEMA or (
            element is not None and element.tag == _tag(DIAG_NS, "diagnostic")
        ):
            surrogate = _diagnostic(element) if element is not None else Diagnostic("", "", "")
            raise diagnostic_error(surrogate, what)
        position = _int(record.findtext(_tag(SRW_NS, "recordPosition")))
        records.append(SruRecord(record_schema, position, element))
    return SearchPage(total, tuple(records))


def _schema_mismatch(schema: Schema, received: str) -> AppError:
    return AppError(
        "record_schema_mismatch",
        f"The SRU server returned a record in {received[:120]} for the {schema.name} schema "
        "Silene asked for: nothing was withdrawn",
        {"scope": "sru", "requested": schema.name, "received": received[:120]},
        status_code=502,
    )


def record_document(record: SruRecord, schema: Schema, fmt: RecordFormat) -> dict[str, Any] | None:
    """One record as a flat document; ``None`` when it has no identifier.

    The schema the server names and the namespace of the record must be
    those asked for (``502 record_schema_mismatch`` otherwise). MARCXML
    keys on its 001, Dublin Core on its first ``dc:identifier``.
    """
    if record.schema not in {schema.name, schema.identifier}:
        raise _schema_mismatch(schema, record.schema or "a record without schema")
    element = record.element
    if element is None:
        raise _schema_mismatch(schema, "an empty record")
    if fmt == "dc":
        if element.tag not in DC_ROOTS:
            raise _schema_mismatch(schema, element.tag)
        doc = dc_fields(element)
        return doc if doc.get("id") else None
    if element.tag != _tag(MARC_NS, "record"):
        raise _schema_mismatch(schema, element.tag)
    return marcxml_record_to_doc(element, fmt)


# ---------------------------------------------------------------------------
# Enumeration
# ---------------------------------------------------------------------------


def _changed(message: str, **details: object) -> AppError:
    return AppError(
        "source_changed",
        f"{message}: nothing was withdrawn; run the synchronisation again",
        {"scope": "sru", **details},
        status_code=409,
    )


# What a record is keyed on, by format (:func:`record_document`).
_KEYS = {"dc": "its first dc:identifier", "marc21": "its 001", "unimarc": "its 001"}


def _not_unique(rid: str, fmt: RecordFormat) -> AppError:
    return AppError(
        "duplicate_identifier",
        f"The SRU database holds two records under the identifier {rid[:80]} "
        f"({_KEYS.get(fmt, 'its identifier')}): Silene keys each record on it, and it is "
        "not unique in this database; nothing was withdrawn. Running again gives the same "
        "result: have the identifiers corrected in the catalogue, or read another format",
        {"scope": "sru", "record": rid[:80], "record_format": fmt},
        status_code=409,
    )


class Listed:
    """The records a full listing read, to refuse one listed twice.

    Two different records under one identifier, or one identifier twice
    in a single answer (one view of the database), is an identifier that
    is not unique (``409 duplicate_identifier``): running again cannot
    fix it. The same record on a later page, unchanged, is a database that
    moved while it was read (``409 source_changed``: run again); so is a
    record a resumed run already holds (its content is no longer known).
    """

    def __init__(self, fmt: RecordFormat, held: Iterable[str] = ()) -> None:
        self.fmt = fmt
        self._held = set(held)
        self._digests: dict[str, bytes] = {}

    def add(self, documents: list[tuple[str, dict[str, Any]]]) -> None:
        on_page: set[str] = set()
        for rid, doc in documents:
            raw = json.dumps(doc, sort_keys=True, default=str).encode("utf-8")
            digest = hashlib.sha256(raw).digest()
            if rid in on_page or self._digests.get(rid, digest) != digest:
                raise _not_unique(rid, self.fmt)
            if rid in self._digests or rid in self._held:
                raise AppError(
                    "source_changed",
                    f"The SRU server listed record {rid[:80]} twice: the database moved while "
                    "it was read; nothing was withdrawn",
                    {"scope": "sru"},
                    status_code=409,
                )
            on_page.add(rid)
            self._digests[rid] = digest


def _refused(error: ConnectorError) -> AppError:
    return AppError(
        "enumeration_refused",
        "The SRU server refuses cql.allRecords: Silene cannot list this database "
        "reliably (level D); nothing was withdrawn",
        {"scope": "sru", "level": "D", "diagnostic": error.details.get("diagnostic")},
        status_code=409,
    )


@dataclass(frozen=True)
class Position:
    """Where an enumeration stands: the next ``startRecord``, what was read, the total.

    ``done``: the last page was read (a resumed run reads no page again).
    """

    start: int = 1
    read: int = 0
    total: int | None = None
    done: bool = False

    def as_dict(self) -> dict[str, int | bool | None]:
        out: dict[str, int | bool | None] = {
            "start": self.start,
            "read": self.read,
            "total": self.total,
        }
        if self.done:
            out["done"] = True
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Position:
        total = data.get("total")
        return cls(
            start=int(data.get("start", 1)),
            read=int(data.get("read", 0)),
            total=int(total) if total is not None else None,
            done=bool(data.get("done", False)),
        )


@dataclass(frozen=True)
class Page:
    """Records of one page: ``(identifier, document)``, and those without an identifier."""

    position: Position
    documents: list[tuple[str, dict[str, Any]]]
    without_id: int


def record_pages(
    client: httpx.Client,
    url: str,
    info: Explain,
    fmt: RecordFormat,
    *,
    start: Position | None = None,
    page_size: int | None = None,
    max_pages: int = MAX_PAGES,
    max_seconds: float = MAX_SECONDS,
    deadline: float | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Iterator[Page]:
    """Every record of the database, by ``startRecord``, until ``numberOfRecords``.

    ``numberOfRecords`` must not move between pages, positions must
    follow each other, and a page may not come back empty before the end
    (``409 source_changed``). A server that refuses ``cql.allRecords`` on
    the first page raises ``409 enumeration_refused`` (level D). Stops
    with an error past ``max_pages`` or ``max_seconds``.
    """
    schema = info.schema_for(fmt)
    size = info.page_size(PAGE_SIZE if page_size is None else page_size)
    position = start or Position()
    if position.done:
        return
    limit = clock() + max_seconds
    if deadline is not None:
        limit = min(limit, deadline)
    for _ in range(max_pages):
        if clock() > limit:
            break
        try:
            page = search(
                client,
                url,
                info,
                ALL_RECORDS,
                start=position.start,
                maximum=size,
                schema=schema,
                sleep=sleep,
                deadline=limit,
                clock=clock,
                what="the cql.allRecords listing",
            )
        except ConnectorError as exc:
            number = exc.details.get("diagnostic_number")
            if (
                position.total is None
                and isinstance(number, int)
                and (number == 4 or 10 <= number <= 50)
            ):
                raise _refused(exc) from exc
            raise
        if position.total is not None and page.total != position.total:
            raise _changed(
                "The SRU database changed while it was read (numberOfRecords "
                f"{position.total}, then {page.total})",
                read=position.read,
                total=page.total,
            )
        total = page.total
        if position.start > total:
            if position.read != total:
                raise _changed(
                    f"Silene read {position.read} records where the SRU server counts {total}",
                    read=position.read,
                    total=total,
                )
            yield Page(Position(position.start, position.read, total, done=True), [], 0)
            return
        if not page.records:
            raise _changed(
                f"The SRU server returned no record at position {position.start} of {total}",
                read=position.read,
                total=total,
            )
        documents: list[tuple[str, dict[str, Any]]] = []
        without_id = 0
        for offset, record in enumerate(page.records):
            if record.position is not None and record.position != position.start + offset:
                raise _changed(
                    f"The SRU server returned position {record.position} where "
                    f"{position.start + offset} was expected",
                    total=total,
                )
            doc = record_document(record, schema, fmt)
            if doc is None:
                without_id += 1
                continue
            documents.append((str(doc["id"]), doc))
        read = position.read + len(page.records)
        following = position.start + len(page.records)
        if following > total:
            if read != total:
                raise _changed(
                    f"Silene read {read} records where the SRU server counts {total}",
                    read=read,
                    total=total,
                )
            yield Page(Position(following, read, total, done=True), documents, without_id)
            return
        position = Position(following, read, total)
        yield Page(position, documents, without_id)
    raise ConnectorError(
        "unavailable",
        "The SRU listing went past its page or time limit",
        _details(max_pages=max_pages, max_seconds=max_seconds),
    )


# ---------------------------------------------------------------------------
# Asking again by identifier
# ---------------------------------------------------------------------------


def _unusable(index: str, why: str) -> AppError:
    return AppError(
        "id_index_unusable",
        f"The SRU identifier index {index} cannot confirm a withdrawal ({why}): "
        "nothing was withdrawn",
        {"scope": "sru", "index": index},
        status_code=409,
    )


def _lookup(
    client: httpx.Client,
    url: str,
    info: Explain,
    fmt: RecordFormat,
    schema: Schema,
    index: str,
    ids: list[str],
    *,
    sleep: Callable[[float], None],
    deadline: float,
    clock: Callable[[], float],
) -> dict[str, dict[str, Any]]:
    """The records among ``ids`` the server still holds; ``{id: document}``."""
    if clock() > deadline:
        raise ConnectorError(
            "unavailable", "The SRU identifier check went past its time limit", _details()
        )
    page = search(
        client,
        url,
        info,
        id_query(index, ids, info.version),
        start=1,
        maximum=len(ids),
        schema=schema,
        sleep=sleep,
        deadline=deadline,
        clock=clock,
        what="an identifier lookup",
    )
    if page.total > len(ids) or len(page.records) != page.total:
        raise _unusable(index, f"{page.total} records for {len(ids)} identifiers")
    found: dict[str, dict[str, Any]] = {}
    for record in page.records:
        doc = record_document(record, schema, fmt)
        rid = str(doc["id"]) if doc is not None else None
        if rid is None or rid not in ids or rid in found:
            raise _unusable(index, "it returns records other than those asked for")
        found[rid] = doc  # type: ignore[assignment]
    return found


def still_present(
    client: httpx.Client,
    url: str,
    info: Explain,
    fmt: RecordFormat,
    index: str,
    record_ids: Iterable[str],
    *,
    probe: str | None,
    max_checked: int | None = None,
    max_seconds: float | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Iterator[list[tuple[str, dict[str, Any]]]]:
    """Of the published records a full run did not read, those the server still holds.

    Each is asked for again with an exact CQL query on ``index``, which the
    explain must announce. The index must first find ``probe``, a record
    this run read, and nothing else (a server may map a relation so that
    it silently finds nothing). What it finds joins the generation; what it
    does not find is a confirmed withdrawal. Past ``max_checked`` records
    or ``max_seconds``, the run fails and withdraws nothing.
    """
    ids = sorted(set(record_ids))
    if not ids:
        return
    if not info.announces(index):
        raise ConnectorError(
            "invalid_configuration",
            f"The SRU server's explain does not announce the identifier index {index}",
            _details(index=index),
        )
    max_checked = MAX_CHECKED if max_checked is None else max_checked
    if len(ids) > max_checked:
        raise AppError(
            "source_changed",
            f"{len(ids)} published records are no longer listed by the SRU server: Silene "
            f"checks at most {max_checked} one by one before withdrawing them; nothing was "
            "withdrawn",
            {"scope": "sru", "absent": len(ids), "max_checked": max_checked},
            status_code=409,
        )
    if probe is None:
        raise _unusable(index, "this run read no record to check it with")
    schema = info.schema_for(fmt)
    deadline = clock() + (CHECK_SECONDS if max_seconds is None else max_seconds)
    kwargs: dict[str, Any] = {"sleep": sleep, "deadline": deadline, "clock": clock}
    if set(_lookup(client, url, info, fmt, schema, index, [probe], **kwargs)) != {probe}:
        raise _unusable(index, f"it does not find {probe[:80]}, which the server lists")
    batch = min(ID_BATCH, info.page_size(ID_BATCH))
    for offset in range(0, len(ids), batch):
        chunk = ids[offset : offset + batch]
        found = _lookup(client, url, info, fmt, schema, index, chunk, **kwargs)
        yield sorted(found.items())
