"""OAI-PMH 2.0 provider — Silene as an OAI source (Sprint 27).

Sprint 22 taught Silene to *consume* OAI-PMH. Sprint 27 closes the loop:
Silene now re-exposes its own indexed content as an OAI-PMH endpoint so
aggregators (Europeana, Gallica, Isidore, BASE, OpenAIRE) can harvest
the institution's collection through a protocol they already speak.
This turns every Silene install into a credible OAI node — a legal
requirement for some French regional programmes and a common ask
from CollEx and DARIAH partners.

The endpoint lives at ``GET /v1/oai`` (unauthenticated by spec). It
implements the six verbs from OAI-PMH 2.0 §3 with Dublin Core as the
only supported metadataPrefix:

* ``Identify`` — repository metadata (name, baseURL, admin email,
  earliest datestamp, deleted record policy).
* ``ListMetadataFormats`` — single entry for ``oai_dc``.
* ``ListSets`` — empty by design (Silene does not partition by set yet;
  returning ``noSetHierarchy`` keeps us compliant rather than lying).
* ``ListIdentifiers`` — headers only.
* ``ListRecords`` — headers + Dublin Core payload.
* ``GetRecord`` — one record by OAI identifier.

``ListRecords`` / ``ListIdentifiers`` support **resumption tokens**
(OAI-PMH §3.5). The token encodes the adapter cursor + the metadata
prefix; no server state is kept — harvesters can pause / resume across
process restarts.

All error surfaces follow OAI-PMH §3.6: the verb-level errors
(``badVerb``, ``badArgument``, ``cannotDisseminateFormat``,
``idDoesNotExist``, ``noRecordsMatch``, ``noSetHierarchy``,
``badResumptionToken``) are emitted inside the envelope with HTTP 200,
because OAI clients are trained to read the error code from the XML —
returning HTTP 4xx confuses the older tools.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote, unquote
from xml.sax.saxutils import escape as xml_escape

from app.adapters.base import hit_document
from app.adapters.elasticsearch.adapter import _dotted_get
from app.dependencies import container
from app.errors import AppError

logger = logging.getLogger("silene.oai_provider")


DEFAULT_PAGE_SIZE = 100
MAX_PAGE_SIZE = 500
SUPPORTED_METADATA_PREFIXES: frozenset[str] = frozenset({"oai_dc"})

OAI_NS = "http://www.openarchives.org/OAI/2.0/"
OAI_DC_NS = "http://www.openarchives.org/OAI/2.0/oai_dc/"
DC_NS = "http://purl.org/dc/elements/1.1/"
XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _now_iso() -> str:
    return _utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")


# Characters XML 1.0 forbids even when escaped (§2.2): C0 controls other
# than TAB/LF/CR, lone surrogates, U+FFFE/U+FFFF. Backend text containing
# them used to produce documents every harvester rejects (audit 2026-12, P3.8).
_XML_ILLEGAL_RE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _clean(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return _XML_ILLEGAL_RE.sub("", str(value))


def _esc(value: Any) -> str:
    """Escape for XML text content."""
    return xml_escape(_clean(value))


def _attr(value: Any) -> str:
    """Escape for a double-quoted XML attribute value."""
    return xml_escape(_clean(value), {'"': "&quot;", "\n": "&#10;", "\r": "&#13;", "\t": "&#9;"})


# OAI-PMH §3.3.1: day or second granularity, UTC.
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SECOND_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def _parse_oai_date(value: str, *, end_of_day: bool) -> datetime | None:
    try:
        if _DAY_RE.match(value):
            day = datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            return day.replace(hour=23, minute=59, second=59) if end_of_day else day
        if _SECOND_RE.match(value):
            return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return None


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _exclusive_upper_bound(until_dt: datetime | None) -> str:
    """Exclusive upper datestamp bound, frozen when a harvest starts.

    ``until`` is inclusive at second granularity, so the bound is the next
    second. It never exceeds the start of the current second: records
    touched while the harvest runs belong to the next incremental harvest.
    """
    now = _utcnow().replace(microsecond=0)
    if until_dt is None:
        return _iso(now)
    return _iso(min(until_dt + timedelta(seconds=1), now))


def _to_utc_datestamp(value: Any) -> str | None:
    """Normalise a record timestamp to ``YYYY-MM-DDThh:mm:ssZ`` in UTC.

    Returns ``None`` for a missing or unparsable value: a datestamp is
    never invented (phase 2, R2.7, decision DP-2).
    """
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return _sort_value_to_datestamp(value)
    if isinstance(value, str) and value.strip():
        raw = value.strip()
        if raw.endswith(("Z", "z")):
            raw = raw[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError:
            parsed = None
        if parsed is not None:
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return None


_MAX_TOKEN_LENGTH = 2048
TOKEN_VERSION = "v1"  # noqa: S105 - format tag, not a secret
TOKEN_TTL = timedelta(hours=24)
_TOKEN_RE = re.compile(r"^v1\.([A-Za-z0-9_-]{1,1800})\.([A-Za-z0-9_-]{43})$")


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _search_after_is_well_formed(values: Any) -> bool:
    return (
        isinstance(values, list)
        and 0 < len(values) <= 4
        and all(v is None or isinstance(v, (str, int, float)) for v in values)
        and not any(isinstance(v, bool) for v in values)
    )


def _list_context() -> str:
    """Fingerprint of what a token's ``search_after`` values mean.

    Repository, backend index, datestamp field, tie-breaker and
    publication revision: if any of them changes, outstanding tokens
    would resume a different list (or one wider than what is published
    now), so they are refused instead (decision DP-7, lot L1).
    """
    cfg = container.config_manager.config
    base_id, _ = _repository_identity()
    datestamp_field, tiebreaker = _harvest_fields()
    material = json.dumps(
        [base_id, cfg.backend.index, datestamp_field, tiebreaker, cfg.publication.revision]
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:24]


@dataclass
class _Token:
    """Signed, versioned, expiring resumption token (phase 2, R2.2).

    ``v1.<payload>.<HMAC-SHA256>``, both base64url. The payload binds the
    token to the verb, metadataPrefix, from/until, the frozen upper bound,
    the list context (repository, index, sort) and an expiry, so a token
    cannot be replayed on another list, edited, or used forever.
    """

    verb: str
    metadata_prefix: str
    search_after: list[Any]
    bound: str
    from_: str | None = None
    until: str | None = None
    offset: int = 0
    expires: int = 0
    context: str = ""

    @staticmethod
    def _sign(body: str) -> str:
        from app.runtime_paths import resolve_oai_token_key

        mac = hmac.new(resolve_oai_token_key(), f"{TOKEN_VERSION}.{body}".encode(), "sha256")
        return _b64(mac.digest())

    def encode(self) -> str:
        payload = {
            "v": self.verb,
            "m": self.metadata_prefix,
            "a": self.search_after,
            "b": self.bound,
            "f": self.from_,
            "u": self.until,
            "o": self.offset,
            "e": self.expires,
            "c": self.context,
        }
        body = _b64(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        return f"{TOKEN_VERSION}.{body}.{self._sign(body)}"

    @classmethod
    def decode(cls, raw: str, *, verb: str, context: str, now: datetime) -> _Token | None:
        """Return the token, or ``None`` for anything not issued for this list."""
        match = _TOKEN_RE.match(raw or "") if len(raw or "") <= _MAX_TOKEN_LENGTH else None
        if match is None:
            return None
        body, signature = match.groups()
        if not hmac.compare_digest(signature, cls._sign(body)):
            return None
        try:
            payload = json.loads(_unb64(body).decode("utf-8"))
            token = cls(
                verb=str(payload["v"]),
                metadata_prefix=str(payload["m"]),
                search_after=payload["a"],
                bound=str(payload["b"]),
                from_=payload["f"],
                until=payload["u"],
                offset=int(payload["o"]),
                expires=int(payload["e"]),
                context=str(payload["c"]),
            )
        except (ValueError, KeyError, TypeError, UnicodeDecodeError):
            return None
        if (
            token.verb != verb
            or token.context != context
            or token.expires <= int(now.timestamp())
            or token.offset < 0
            or not _SECOND_RE.match(token.bound)
            or not _search_after_is_well_formed(token.search_after)
        ):
            return None
        for bound in (token.from_, token.until):
            if bound is not None and (
                not isinstance(bound, str) or _parse_oai_date(bound, end_of_day=False) is None
            ):
                return None
        return token


# Characters the oai-identifier scheme allows verbatim in a local
# identifier; anything else (spaces, Unicode, '#', '%'…) is %-encoded.
_LOCAL_ID_SAFE = "-_.!~*'();/?:@&=+$,"


def _local_id_from(identifier: str, *, base_id: str) -> str | None:
    """Record id from an ``oai:<repository>:<local>`` identifier we issued."""
    prefix = f"oai:{base_id}:"
    if not identifier.startswith(prefix) or len(identifier) == len(prefix):
        return None
    return unquote(identifier[len(prefix) :])


def _identifier_for(record_id: str, *, base_id: str) -> str:
    # OAI-PMH §2.4 + oai-identifier scheme: "oai:<repository-id>:<local>".
    return f"oai:{base_id}:{quote(record_id, safe=_LOCAL_ID_SAFE)}"


def _dublin_core_block(record: dict[str, Any]) -> str:
    """Build the ``<oai_dc:dc>`` payload for one record.

    Works off the public ``Record.model_dump()`` output (dict) so any
    deployment that already maps Dublin-Core-friendly fields (title,
    creators, description, date, subjects, languages, identifiers,
    rights) gets a correct export without extra configuration.
    """

    elements: list[str] = []

    def _add(tag: str, value: Any) -> None:
        if value is None or value == "" or value == []:
            return
        if isinstance(value, list):
            for item in value:
                text = _esc(item)
                if text:
                    elements.append(f"<dc:{tag}>{text}</dc:{tag}>")
        else:
            text = _esc(value)
            if text:
                elements.append(f"<dc:{tag}>{text}</dc:{tag}>")

    _add("title", record.get("title"))
    _add("creator", record.get("creators"))
    subjects = record.get("subjects")
    keywords = record.get("keywords")
    combined_subjects: list[str] = []
    if isinstance(subjects, list):
        combined_subjects.extend(s for s in subjects if s)
    elif subjects:
        combined_subjects.append(str(subjects))
    if isinstance(keywords, list):
        combined_subjects.extend(k for k in keywords if k)
    _add("subject", combined_subjects)
    _add("description", record.get("description"))
    date_info = record.get("date")
    if isinstance(date_info, dict):
        _add("date", date_info.get("display") or date_info.get("value"))
    else:
        _add("date", date_info)
    _add("language", record.get("languages"))
    _add("publisher", record.get("publisher"))
    _add("type", record.get("type"))
    identifiers = record.get("identifiers")
    if isinstance(identifiers, dict):
        for key in ("isbn", "issn", "doi", "url", "canonical"):
            _add("identifier", identifiers.get(key))
    rights = record.get("rights")
    if isinstance(rights, dict):
        _add("rights", rights.get("label") or rights.get("license"))
    else:
        _add("rights", rights)
    links = record.get("links")
    if isinstance(links, dict) and links.get("iiif_manifest"):
        _add("identifier", links["iiif_manifest"])

    return (
        f'<oai_dc:dc xmlns:oai_dc="{OAI_DC_NS}" xmlns:dc="{DC_NS}" '
        f'xmlns:xsi="{XSI_NS}" '
        f'xsi:schemaLocation="{OAI_DC_NS} '
        f'http://www.openarchives.org/OAI/2.0/oai_dc.xsd">' + "".join(elements) + "</oai_dc:dc>"
    )


def _envelope(*, request_url: str, verb: str, params: dict[str, str], body: str) -> str:
    """Wrap a verb response in the standard OAI-PMH envelope."""

    # Only legal verbs/argument names are echoed: §3.6 forbids reflecting
    # the arguments of a badVerb/badArgument request, and values are
    # attribute-escaped (a ``"`` used to break the document).
    verb_attr = f' verb="{_attr(verb)}"' if verb in _ALLOWED_ARGS else ""
    request_attrs = " ".join(
        f'{key}="{_attr(value)}"'
        for key, value in sorted(params.items())
        if value and key in _ALL_ARGUMENTS and _valid_argument(key, value)
    )
    attr_prefix = " " if request_attrs else ""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<OAI-PMH xmlns="{OAI_NS}" xmlns:xsi="{XSI_NS}" '
        f'xsi:schemaLocation="{OAI_NS} http://www.openarchives.org/OAI/2.0/OAI-PMH.xsd">'
        f"<responseDate>{_now_iso()}</responseDate>"
        f"<request{verb_attr}{attr_prefix}{request_attrs}>{_esc(request_url)}</request>"
        f"{body}"
        "</OAI-PMH>"
    )


def _error(*, request_url: str, verb: str, params: dict[str, str], code: str, message: str) -> str:
    body = f'<error code="{_attr(code)}">{_esc(message)}</error>'
    if code in {"badVerb", "badArgument"}:
        # §3.6: the <request> element then carries only the base URL.
        verb, params = "", {}
    return _envelope(request_url=request_url, verb=verb or "", params=params, body=body)


# ---------------------------------------------------------------------------
# Verb handlers
# ---------------------------------------------------------------------------


def _repository_identity() -> tuple[str, str]:
    """Return ``(repository_identifier, repository_name)`` from the config.

    Both come from ``oai.*`` (phase 2, R2.8). The fallbacks only serve a
    config mutated in memory: the validator requires the identifier once
    OAI is enabled.
    """
    cfg = container.config_manager.config
    name = cfg.oai.repository_name or cfg.publication.scope.collections[0].label
    return cfg.oai.repository_identifier or "silene.invalid", name


def _harvest_fields() -> tuple[str, str]:
    """``(datestamp_field, tiebreaker)`` for the active config.

    The config validator refuses ``oai.enabled`` without a datestamp
    field; this guard covers configs mutated in memory.
    """
    cfg = container.config_manager.config
    field = cfg.effective_oai_datestamp_field()
    if not field:
        raise AppError(
            "invalid_configuration",
            "OAI-PMH needs oai.datestamp_field or a direct timestamps.updated_at mapping.",
            status_code=500,
        )
    return field, cfg.effective_tiebreaker()


def _sort_value_to_datestamp(value: Any) -> str | None:
    """Datestamp from a date sort value (epoch milliseconds in ES/OpenSearch)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return _to_utc_datestamp(value)
    try:
        stamp = datetime.fromtimestamp(value / 1000, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None
    return stamp.strftime("%Y-%m-%dT%H:%M:%SZ")


def _hit_datestamp(hit: dict[str, Any], datestamp_field: str) -> str | None:
    """The datestamp the backend filtered and sorted on, never invented."""
    sort_values = hit.get("sort")
    if isinstance(sort_values, list) and sort_values:
        return _sort_value_to_datestamp(sort_values[0])
    return _to_utc_datestamp(_dotted_get(hit.get("_source", {}), datestamp_field))


# ``date_nanos`` sort values are nanoseconds: the millisecond resumption
# tokens and range filters would silently match nothing (review, finding 3).
_DATE_TYPES = frozenset({"date"})


def _require_harvestable_fields(datestamp_field: str, tiebreaker: str) -> None:
    """Refuse to harvest without a total order (DP-4, R2.15).

    ``search_after`` needs a date datestamp and a sortable tie-breaker that
    exist in the index. An identifier that lives only in ``_id`` cannot be
    sorted on (Elasticsearch 8), so OAI-PMH is refused explicitly instead
    of returning pages in an unstable order or failing at the backend.
    """
    caps = container.adapter.field_caps([datestamp_field, tiebreaker])
    problems: dict[str, str] = {}
    stamp = caps.get(datestamp_field)
    if stamp is None:
        problems[datestamp_field] = "absent from the index mapping"
    elif not set(stamp["types"]) <= _DATE_TYPES:
        problems[datestamp_field] = (
            f"must be a date field (not date_nanos), found {'/'.join(stamp['types'])}"
        )
    tie = caps.get(tiebreaker)
    if tie is None:
        problems[tiebreaker] = "tie-breaker absent from the index mapping"
    elif not tie["aggregatable"]:
        problems[tiebreaker] = "tie-breaker is not sortable (a text field needs a keyword copy)"
    if problems:
        raise AppError(
            "invalid_configuration",
            "OAI-PMH needs a date datestamp field and a sortable, unique tie-breaker.",
            {"fields": problems},
            status_code=500,
        )


@dataclass
class _Page:
    entries: list[tuple[dict[str, Any], str]]  # (mapped record, datestamp)
    next_after: list[Any] | None
    total: int


def _harvest(
    *,
    from_inclusive: str | None,
    until_exclusive: str,
    search_after: list[Any] | None,
    page_size: int,
) -> _Page:
    """Fetch one page plus one look-ahead hit (phase 2, R2.5).

    The extra hit tells whether another page exists, so the last page
    always carries the empty resumption token and no request ever
    returns an empty list, even when the total is a multiple of the
    page size.
    """
    datestamp_field, tiebreaker = _harvest_fields()
    _require_harvestable_fields(datestamp_field, tiebreaker)
    page_size = max(1, min(MAX_PAGE_SIZE, page_size))
    payload = container.adapter.harvest_page(
        datestamp_field=datestamp_field,
        from_inclusive=from_inclusive,
        until_exclusive=until_exclusive,
        search_after=search_after,
        size=page_size + 1,
        scope=container.publication.scope(),
    )
    hits_block = payload.get("hits", {}) or {}
    hits = list(hits_block.get("hits", []) or [])
    total_raw = hits_block.get("total", {})
    total = int(total_raw.get("value", len(hits)) if isinstance(total_raw, dict) else total_raw)
    more = len(hits) > page_size
    page_hits = hits[:page_size]
    next_after: list[Any] | None = None
    if more:
        last_sort = page_hits[-1].get("sort")
        if not isinstance(last_sort, list) or not last_sort:
            raise AppError("bad_gateway", "Backend returned no sort values", status_code=502)
        next_after = last_sort
    entries: list[tuple[dict[str, Any], str]] = []
    for hit in page_hits:
        stamp = _hit_datestamp(hit, datestamp_field)
        if stamp is None:  # pragma: no cover - the backend filtered on this field
            continue
        entries.append((_map(hit_document(hit)), stamp))
    return _Page(entries=entries, next_after=next_after, total=total)


def _map(record_source: dict[str, Any]) -> dict[str, Any]:
    return container.mapper.map_record(record_source).model_dump(exclude_none=True)


def _record_block(
    record_dict: dict[str, Any],
    *,
    datestamp: str,
    base_id: str,
    headers_only: bool,
    metadata_prefix: str,
) -> str:
    local_id = record_dict.get("id") or ""
    header = (
        "<header>"
        f"<identifier>{_esc(_identifier_for(local_id, base_id=base_id))}</identifier>"
        f"<datestamp>{_esc(datestamp)}</datestamp>"
        "</header>"
    )
    if headers_only:
        return header
    metadata = _dublin_core_block(record_dict) if metadata_prefix == "oai_dc" else ""
    return f"<record>{header}<metadata>{metadata}</metadata></record>"


# Lower bound published when the repository holds no datestamped record:
# OAI-PMH only requires earliestDatestamp to be <= every datestamp.
_EMPTY_REPOSITORY_EARLIEST = "1970-01-01T00:00:00Z"


def _earliest_datestamp() -> str:
    """Real minimum datestamp of the repository (phase 2, R2.7).

    Also reports, in the log, how many records the provider leaves out
    because they carry no datestamp (decision DP-2).
    """
    datestamp_field, _ = _harvest_fields()
    stats = container.adapter.datestamp_stats(datestamp_field, container.publication.scope())
    missing = int(stats.get("missing") or 0)
    if missing:
        logger.warning(
            "oai_records_without_datestamp missing=%s field=%s (not harvested, see DP-2)",
            missing,
            datestamp_field,
        )
    earliest = stats.get("earliest")
    if earliest is None:
        return _EMPTY_REPOSITORY_EARLIEST
    return _sort_value_to_datestamp(earliest) or _EMPTY_REPOSITORY_EARLIEST


def _verb_identify(request_url: str, params: dict[str, str]) -> str:
    base_id, repo_name = _repository_identity()
    earliest = _earliest_datestamp()
    body = (
        "<Identify>"
        f"<repositoryName>{_esc(repo_name)}</repositoryName>"
        f"<baseURL>{_esc(request_url.split('?', 1)[0])}</baseURL>"
        "<protocolVersion>2.0</protocolVersion>"
        f"<adminEmail>{_esc(container.config_manager.config.oai.admin_email or '')}</adminEmail>"
        f"<earliestDatestamp>{_esc(earliest)}</earliestDatestamp>"
        "<deletedRecord>no</deletedRecord>"
        "<granularity>YYYY-MM-DDThh:mm:ssZ</granularity>"
        f'<description><oai-identifier xmlns="http://www.openarchives.org/OAI/2.0/oai-identifier" '
        f'xmlns:xsi="{XSI_NS}" '
        f'xsi:schemaLocation="http://www.openarchives.org/OAI/2.0/oai-identifier '
        f'http://www.openarchives.org/OAI/2.0/oai-identifier.xsd">'
        f"<scheme>oai</scheme>"
        f"<repositoryIdentifier>{_esc(base_id)}</repositoryIdentifier>"
        f"<delimiter>:</delimiter>"
        f"<sampleIdentifier>oai:{_esc(base_id)}:sample-1</sampleIdentifier>"
        f"</oai-identifier></description>"
        "</Identify>"
    )
    return _envelope(request_url=request_url, verb="Identify", params=params, body=body)


def _verb_list_metadata_formats(request_url: str, params: dict[str, str]) -> str:
    identifier = params.get("identifier")
    if identifier and _lookup_oai_record(identifier) is None:
        # §4.4: formats for one item exist only if the item does (review,
        # finding 12).
        return _error(
            request_url=request_url,
            verb="ListMetadataFormats",
            params=params,
            code="idDoesNotExist",
            message="No record has this identifier.",
        )
    body = (
        "<ListMetadataFormats>"
        "<metadataFormat>"
        "<metadataPrefix>oai_dc</metadataPrefix>"
        "<schema>http://www.openarchives.org/OAI/2.0/oai_dc.xsd</schema>"
        "<metadataNamespace>http://www.openarchives.org/OAI/2.0/oai_dc/</metadataNamespace>"
        "</metadataFormat>"
        "</ListMetadataFormats>"
    )
    return _envelope(request_url=request_url, verb="ListMetadataFormats", params=params, body=body)


def _verb_list_sets(request_url: str, params: dict[str, str]) -> str:
    return _error(
        request_url=request_url,
        verb="ListSets",
        params=params,
        code="noSetHierarchy",
        message="This repository does not expose OAI-PMH sets.",
    )


def _verb_list(
    *,
    request_url: str,
    verb: str,
    params: dict[str, str],
    headers_only: bool,
) -> str:
    metadata_prefix = params.get("metadataPrefix") or ""
    resumption = params.get("resumptionToken") or ""
    from_raw = params.get("from") or None
    until_raw = params.get("until") or None
    search_after: list[Any] | None = None
    until_bound: str | None = None
    offset = 0
    now = _utcnow()
    if resumption:
        token = _Token.decode(resumption, verb=verb, context=_list_context(), now=now)
        if token is None:
            return _error(
                request_url=request_url,
                verb=verb,
                params=params,
                code="badResumptionToken",
                message="The resumption token is not valid.",
            )
        metadata_prefix = token.metadata_prefix
        search_after = token.search_after
        from_raw, until_raw = token.from_, token.until
        until_bound, offset = token.bound, token.offset
    from_dt = _parse_oai_date(from_raw, end_of_day=False) if from_raw else None
    until_dt = _parse_oai_date(until_raw, end_of_day=True) if until_raw else None
    if (
        (from_raw and from_dt is None)
        or (until_raw and until_dt is None)
        or (from_raw and until_raw and len(from_raw) != len(until_raw))
        or (from_dt and until_dt and from_dt > until_dt)
    ):
        return _error(
            request_url=request_url,
            verb=verb,
            params=params,
            code="badArgument",
            message="from/until must be valid UTC dates of the same granularity, from <= until.",
        )
    if params.get("set"):
        # After the argument checks: a badArgument wins (review, finding 12).
        return _error(
            request_url=request_url,
            verb=verb,
            params=params,
            code="noSetHierarchy",
            message="This repository does not expose OAI-PMH sets.",
        )
    if metadata_prefix not in SUPPORTED_METADATA_PREFIXES:
        return _error(
            request_url=request_url,
            verb=verb,
            params=params,
            code="cannotDisseminateFormat",
            message=f"metadataPrefix {metadata_prefix!r} is not supported.",
        )

    if until_bound is None:
        # First request: freeze the upper bound for the whole harvest
        # (phase 2, R2.3, decision DP-1). A record modified while the
        # harvester pages gets a datestamp past the bound, so it is not
        # listed twice here and the next incremental harvest
        # (from = this harvest's start) picks it up.
        until_bound = _exclusive_upper_bound(until_dt)
    from_inclusive = _iso(from_dt) if from_dt is not None else None

    base_id, _ = _repository_identity()
    page_size = min(DEFAULT_PAGE_SIZE, container.policy.profile.page_size_max)
    try:
        page = _harvest(
            from_inclusive=from_inclusive,
            until_exclusive=until_bound,
            search_after=search_after,
            page_size=page_size,
        )
    except AppError as exc:
        # Only a backend *rejection* of the resumed query means the token
        # no longer fits the index (index rebuilt with other field types).
        # An outage, a timeout or a malformed backend answer is ours: it
        # propagates as HTTP 503 + Retry-After and the token stays usable
        # (phase 2, R2.6).
        if search_after is None or exc.code != "backend_rejected_request":
            raise
        return _error(
            request_url=request_url,
            verb=verb,
            params=params,
            code="badResumptionToken",
            message="The resumption token is not valid.",
        )
    if not page.entries:
        # Never an empty ListRecords/ListIdentifiers (the XSD requires at
        # least one child). On a resumption this means the remaining
        # records left the window since the previous page.
        return _error(
            request_url=request_url,
            verb=verb,
            params=params,
            code="noRecordsMatch",
            message="No records match the request.",
        )

    listing = "".join(
        _record_block(
            record,
            datestamp=stamp,
            base_id=base_id,
            headers_only=headers_only,
            metadata_prefix=metadata_prefix,
        )
        for record, stamp in page.entries
    )
    wrapper = "ListRecords" if verb == "ListRecords" else "ListIdentifiers"
    attrs = f' completeListSize="{int(page.total)}" cursor="{int(offset)}"'
    resumption_xml = ""
    if page.next_after is not None:
        expires = now.replace(microsecond=0) + TOKEN_TTL
        token_str = _Token(
            verb=verb,
            metadata_prefix=metadata_prefix,
            search_after=page.next_after,
            bound=until_bound,
            from_=from_raw,
            until=until_raw,
            offset=offset + len(page.entries),
            expires=int(expires.timestamp()),
            context=_list_context(),
        ).encode()
        resumption_xml = (
            f'<resumptionToken expirationDate="{_iso(expires)}"{attrs}>'
            f"{_esc(token_str)}</resumptionToken>"
        )
    elif resumption:
        # §3.5: the last response of an incomplete list carries an empty token.
        resumption_xml = f"<resumptionToken{attrs}/>"
    body = f"<{wrapper}>{listing}{resumption_xml}</{wrapper}>"
    return _envelope(request_url=request_url, verb=verb, params=params, body=body)


def _lookup_oai_record(identifier: str) -> tuple[dict[str, Any], str] | None:
    """``(document, datestamp)`` of the record behind an OAI identifier.

    ``None`` when the identifier is not ours, the record does not exist or
    it has no datestamp: such records are not part of the OAI repository
    (decision DP-2), so GetRecord and ListMetadataFormats agree with lists.
    """
    base_id, _ = _repository_identity()
    record_id = _local_id_from(identifier, base_id=base_id)
    if record_id is None:
        return None
    try:
        container.policy.validate_record_id(record_id)
    except AppError:
        return None
    raw = container.adapter.get_record(record_id, container.publication.scope())
    if raw is None:
        return None
    datestamp_field, _ = _harvest_fields()
    value = container.adapter.record_datestamp(raw, datestamp_field)
    datestamp = _sort_value_to_datestamp(value) if value is not None else None
    if datestamp is None:
        return None
    return raw, datestamp


def _verb_get_record(request_url: str, params: dict[str, str]) -> str:
    identifier = params.get("identifier") or ""
    metadata_prefix = params.get("metadataPrefix") or ""
    if not identifier:
        return _error(
            request_url=request_url,
            verb="GetRecord",
            params=params,
            code="badArgument",
            message="identifier is required.",
        )
    if metadata_prefix not in SUPPORTED_METADATA_PREFIXES:
        return _error(
            request_url=request_url,
            verb="GetRecord",
            params=params,
            code="cannotDisseminateFormat",
            message=f"metadataPrefix {metadata_prefix!r} is not supported.",
        )
    found = _lookup_oai_record(identifier)
    if found is None:
        return _error(
            request_url=request_url,
            verb="GetRecord",
            params=params,
            code="idDoesNotExist",
            message="No record has this identifier.",
        )
    raw, datestamp = found
    base_id, _ = _repository_identity()
    body = (
        "<GetRecord>"
        + _record_block(
            _map(raw),
            datestamp=datestamp,
            base_id=base_id,
            headers_only=False,
            metadata_prefix=metadata_prefix,
        )
        + "</GetRecord>"
    )
    return _envelope(request_url=request_url, verb="GetRecord", params=params, body=body)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


_LIST_ARGS = frozenset({"metadataPrefix", "from", "until", "set", "resumptionToken"})
_ALLOWED_ARGS: dict[str, frozenset[str]] = {
    "Identify": frozenset(),
    "ListMetadataFormats": frozenset({"identifier"}),
    "ListSets": frozenset({"resumptionToken"}),
    "ListIdentifiers": _LIST_ARGS,
    "ListRecords": _LIST_ARGS,
    "GetRecord": frozenset({"identifier", "metadataPrefix"}),
}
_ALL_ARGUMENTS: frozenset[str] = frozenset().union(*_ALLOWED_ARGS.values())

# Value syntax of the arguments the OAI-PMH 2.0 schema types (review,
# finding 12). A value outside it is a badArgument, and is never echoed in
# ``<request>``, which would make the response itself invalid.
_UNRESERVED = r"[A-Za-z0-9\-_.!~*'()]"
_ARGUMENT_SYNTAX: dict[str, re.Pattern[str]] = {
    "metadataPrefix": re.compile(rf"{_UNRESERVED}+"),
    "set": re.compile(rf"{_UNRESERVED}+(?::{_UNRESERVED}+)*"),
}


def _valid_argument(name: str, value: str) -> bool:
    if name in {"from", "until"}:
        return _parse_oai_date(value, end_of_day=False) is not None
    pattern = _ARGUMENT_SYNTAX.get(name)
    return pattern is None or pattern.fullmatch(value) is not None


_REQUIRED_PARAMS = {
    "Identify": set(),
    "ListMetadataFormats": set(),
    "ListSets": set(),
    "ListIdentifiers": {"metadataPrefix"},
    "ListRecords": {"metadataPrefix"},
    "GetRecord": {"identifier", "metadataPrefix"},
}


def handle(
    *,
    request_url: str,
    query_params: dict[str, str],
    query_items: list[tuple[str, str]] | None = None,
) -> str:
    """Dispatch a raw OAI-PMH request to the matching verb handler.

    ``query_params`` is a flat ``dict`` (Starlette's ``QueryParams``
    coerced with ``dict(...)``). The function always returns well-formed
    XML; HTTP-level errors (malformed envelope, unexpected verb) are
    encoded inside the envelope per the OAI-PMH error-handling contract.
    """

    items = query_items if query_items is not None else list(query_params.items())
    names = [k for k, _ in items]
    verb = query_params.get("verb") or ""
    params = {k: v for k, v in query_params.items() if k != "verb"}
    if verb not in _REQUIRED_PARAMS or names.count("verb") != 1:
        return _error(
            request_url=request_url,
            verb=verb,
            params=params,
            code="badVerb",
            message=f"Unknown or missing verb: {verb!r}",
        )

    # §3.6: unknown, repeated, or (for resumptionToken) non-exclusive
    # arguments are a badArgument.
    unknown = sorted(set(params) - _ALLOWED_ARGS[verb])
    repeated = sorted({k for k in names if names.count(k) > 1})
    if unknown or repeated:
        return _error(
            request_url=request_url,
            verb=verb,
            params=params,
            code="badArgument",
            message="Illegal or repeated argument(s).",
        )
    if "resumptionToken" in params:
        if set(params) != {"resumptionToken"}:
            return _error(
                request_url=request_url,
                verb=verb,
                params=params,
                code="badArgument",
                message="resumptionToken is an exclusive argument.",
            )
    else:
        missing = _REQUIRED_PARAMS[verb] - set(params)
        if missing:
            return _error(
                request_url=request_url,
                verb=verb,
                params=params,
                code="badArgument",
                message=f"Missing required argument(s): {', '.join(sorted(missing))}",
            )

    malformed = sorted(k for k, v in params.items() if not _valid_argument(k, v))
    if malformed:
        return _error(
            request_url=request_url,
            verb=verb,
            params=params,
            code="badArgument",
            message=f"Malformed value for: {', '.join(malformed)}",
        )

    if verb == "Identify":
        return _verb_identify(request_url, params)
    if verb == "ListMetadataFormats":
        return _verb_list_metadata_formats(request_url, params)
    if verb == "ListSets":
        return _verb_list_sets(request_url, params)
    if verb == "ListIdentifiers":
        return _verb_list(request_url=request_url, verb=verb, params=params, headers_only=True)
    if verb == "ListRecords":
        return _verb_list(request_url=request_url, verb=verb, params=params, headers_only=False)
    if verb == "GetRecord":
        return _verb_get_record(request_url, params)
    # Defensive: _REQUIRED_PARAMS has a key for every verb above.
    return _error(  # pragma: no cover
        request_url=request_url,
        verb=verb,
        params=params,
        code="badVerb",
        message="Verb dispatch failed.",
    )


def build_request_url(*, scheme: str, host: str, path: str) -> str:
    """Helper the route uses to reconstruct the ``<request>`` URL."""

    return f"{scheme}://{host}{quote(path, safe='/:')}"
