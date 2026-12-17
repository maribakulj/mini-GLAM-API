"""Source detection (spec V1 §6.2, CON-03 to CON-05; decision I-3).

1. :func:`normalize_target` normalises what the operator typed: HTTPS by
   default for a remote host, the installation sub-path kept, no secret in
   the URL.
2. :func:`detect` probes the paths the registry's signatures declare, on
   that origin only, without credentials, within a :class:`ProbeBudget`
   (16 requests, 4 at a time, 2 s each, 10 s in all by default).
3. Each response goes through pure *detectors*. A verdict rests on a
   structural signature (a JSON or XML shape, a version field), never on
   one string in an HTML page; a 401/403 proves nothing about the software.
4. The result is classified ``confirmed``, ``probable``,
   ``protocol_recognized``, ``auth_required``, ``unsupported`` or
   ``unknown`` and carries its *evidence*: path, status, signature id,
   version string. Never a response body.
"""

from __future__ import annotations

import concurrent.futures
import io
import ipaddress
import json
import re
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any, Literal, cast
from urllib.parse import urlsplit, urlunsplit

import httpx

# Parsing goes through defusedxml (no DTD entity expanded, no external
# entity or DTD fetched): a probed address is a third party. The types
# (``Element``, ``ParseError``) still come from the standard library,
# which defusedxml does not re-export; its refusals are ``ValueError``s.
from defusedxml.ElementTree import fromstring as _safe_fromstring, iterparse as _safe_iterparse

from app.connectors.errors import ConnectorError
from app.connectors.registry import load_registry, parse_version
from app.env import env_str
from app.network.egress import AddressScope, Perimeter, SourceClient, source_client

DetectionClass = Literal[
    "confirmed", "probable", "protocol_recognized", "auth_required", "unsupported", "unknown"
]

# Most specific first: the overall verdict is the best class any probe got.
_CLASS_RANK: dict[str, int] = {
    "confirmed": 5,
    "unsupported": 4,
    "probable": 3,
    "protocol_recognized": 2,
    "auth_required": 1,
    "unknown": 0,
}

_MAX_BODY_BYTES = 256 * 1024


# ---------------------------------------------------------------------------
# Address normalisation and transport rules
# ---------------------------------------------------------------------------


def is_loopback_host(host: str | None) -> bool:
    if not host:
        return False
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


@dataclass(frozen=True)
class Target:
    """A normalised source address: scheme, host, port and installation path."""

    url: str
    host: str
    loopback: bool


def normalize_target(raw: str) -> Target:
    """Normalise an operator-typed address (§6.2 step 1).

    ``catalogue.example.org/koha`` becomes ``https://catalogue.example.org/koha``;
    a loopback host without a scheme stays ``http``. Credentials, query
    strings and fragments are refused: a secret never travels in a URL.
    """
    text = (raw or "").strip()
    if not text:
        raise ConnectorError("invalid_configuration", "Enter the address of the source.")
    if "://" not in text:
        host_part = text.split("/", 1)[0].rsplit("@", 1)[-1]
        host_only = host_part.rsplit(":", 1)[0] if host_part.count(":") == 1 else host_part
        scheme = "http" if is_loopback_host(host_only) else "https"
        text = f"{scheme}://{text}"
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError as exc:
        raise ConnectorError("invalid_configuration", "The address is not a valid URL.") from exc
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ConnectorError("invalid_configuration", "Use an http:// or https:// address.")
    if parts.username is not None or parts.password is not None:
        raise ConnectorError(
            "invalid_configuration",
            "Do not put credentials in the address; enter them in the credentials step.",
        )
    if parts.query or parts.fragment:
        raise ConnectorError(
            "invalid_configuration",
            "Enter the base address without a query string or fragment.",
        )
    netloc = parts.hostname if port is None else f"{parts.hostname}:{port}"
    if ":" in parts.hostname:  # IPv6 literal
        netloc = f"[{parts.hostname}]" + ("" if port is None else f":{port}")
    path = parts.path.rstrip("/")
    url = urlunsplit((parts.scheme, netloc, path, "", ""))
    return Target(url=url, host=parts.hostname, loopback=is_loopback_host(parts.hostname))


def credential_transport_problem(url: str) -> str | None:
    """Why credentials may not be sent to ``url``, or ``None`` if they may."""
    parts = urlsplit(url)
    if parts.scheme == "https" or is_loopback_host(parts.hostname):
        return None
    return (
        "Credentials are only sent over HTTPS (or to this machine). Use an https:// "
        "address for the source, or anonymous access."
    )


def require_safe_credential_transport(url: str, *, has_credentials: bool) -> None:
    """CON-05 / I-3: credentials never cross plain HTTP, except on loopback.

    This holds on a private Docker network too: the documented way out is
    TLS or anonymous access.
    """
    if not has_credentials:
        return
    problem = credential_transport_problem(url)
    if problem is not None:
        raise ConnectorError("invalid_configuration", problem, {"scheme": urlsplit(url).scheme})


# ---------------------------------------------------------------------------
# Budget
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ProbeBudget:
    """CON-03: bounded probing, configurable and tested."""

    max_requests: int = 16
    concurrency: int = 4
    per_request_seconds: float = 2.0
    total_seconds: float = 10.0

    @classmethod
    def from_env(cls) -> ProbeBudget:
        """``SILENE_DISCOVERY_MAX_REQUESTS`` / ``_CONCURRENCY`` / ``_TIMEOUT`` / ``_DEADLINE``."""
        default = cls()

        def read(name: str, fallback: float) -> float:
            raw = env_str(name, "").strip()
            if not raw:
                return fallback
            try:
                value = float(raw)
            except ValueError as exc:
                raise ConnectorError(
                    "invalid_configuration", f"SILENE_{name} must be a number"
                ) from exc
            if value <= 0:
                raise ConnectorError("invalid_configuration", f"SILENE_{name} must be positive")
            return value

        def count(name: str, fallback: int) -> int:
            value = read(name, fallback)
            if value != int(value):
                raise ConnectorError(
                    "invalid_configuration", f"SILENE_{name} must be a whole number"
                )
            return int(value)

        return cls(
            max_requests=count("DISCOVERY_MAX_REQUESTS", default.max_requests),
            concurrency=count("DISCOVERY_CONCURRENCY", default.concurrency),
            per_request_seconds=read("DISCOVERY_TIMEOUT", default.per_request_seconds),
            total_seconds=read("DISCOVERY_DEADLINE", default.total_seconds),
        )


# ---------------------------------------------------------------------------
# Detectors: pure functions of one response
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Response:
    """What a detector sees: status, a few headers, a bounded body."""

    status: int
    headers: dict[str, str]
    body: bytes


@dataclass(frozen=True)
class Finding:
    product: str  # registry id
    detection_class: DetectionClass
    version: str | None = None
    # Why a version proof gave no version (assets that disagree).
    note: str | None = None


def _json(resp: Response) -> Any:
    try:
        return json.loads(resp.body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None


def _xml(resp: Response) -> ET.Element | None:
    head = resp.body.lstrip()[:1]
    if head != b"<":
        return None
    try:
        root: ET.Element = _safe_fromstring(resp.body)
    except (ET.ParseError, ValueError):
        return None
    return root


def _es_like_root(resp: Response) -> tuple[dict[str, Any], str] | None:
    """A cluster root document: ``version.number`` plus Lucene and cluster fields."""
    doc = _json(resp)
    if not isinstance(doc, dict):
        return None
    version = doc.get("version")
    if not isinstance(version, dict):
        return None
    number = version.get("number")
    if not isinstance(number, str) or not number:
        return None
    if "lucene_version" not in version or "cluster_name" not in doc:
        return None
    return version, number


def detect_elasticsearch(resp: Response) -> Finding | None:
    root = _es_like_root(resp)
    if root is None:
        return None
    version, number = root
    if str(version.get("distribution", "")).lower() not in {"", "elasticsearch"}:
        return None
    try:
        parse_version(number.split("-", 1)[0])
    except ValueError:
        return Finding("elasticsearch", "probable")
    return Finding("elasticsearch", "confirmed", number)


def detect_opensearch(resp: Response) -> Finding | None:
    root = _es_like_root(resp)
    if root is None:
        return None
    version, number = root
    if str(version.get("distribution", "")).lower() != "opensearch":
        return None
    return Finding("opensearch", "confirmed", number)


_SOLR_MODES = frozenset({"std", "solrcloud"})


def detect_solr(resp: Response) -> Finding | None:
    """``/solr/admin/info/system`` (decision D-7): Solr's own system information.

    The whole shape is required: a successful ``responseHeader``
    (``status`` 0), the node ``mode`` Solr reports (``std`` or
    ``solrcloud``) and a ``lucene`` block naming both the Solr and the
    Lucene specification versions. A search answer, a core list, an
    error, the admin page or another product's Lucene keys are not it.
    The version is the ``solr-spec-version``; one that does not read as
    a version leaves the product probable.
    """
    return solr_system_finding(_json(resp))


def solr_system_finding(doc: Any) -> Finding | None:
    """:func:`detect_solr` of a ``/solr/admin/info/system`` body already decoded.

    The Solr adapter identifies the source with the same check before it
    reads the version (level check, ``check-backend``, the wizard).
    """
    if not isinstance(doc, dict):
        return None
    header = doc.get("responseHeader")
    lucene = doc.get("lucene")
    if not isinstance(header, dict) or not isinstance(lucene, dict):
        return None
    status = header.get("status")
    if type(status) is not int or status != 0 or doc.get("mode") not in _SOLR_MODES:
        return None
    spec = lucene.get("solr-spec-version")
    lucene_spec = lucene.get("lucene-spec-version")
    if not isinstance(spec, str) or not spec or not isinstance(lucene_spec, str):
        return None
    try:
        parse_version(spec.split("-", 1)[0])
    except ValueError:
        return Finding("solr", "probable")
    return Finding("solr", "confirmed", spec)


_OAI_NS = "{http://www.openarchives.org/OAI/2.0/}"


def detect_oai(resp: Response) -> Finding | None:
    root = _xml(resp)
    if root is None or root.tag != f"{_OAI_NS}OAI-PMH":
        return None
    identify = root.find(f"{_OAI_NS}Identify")
    if identify is None:
        return None
    protocol = identify.findtext(f"{_OAI_NS}protocolVersion")
    if protocol != "2.0":
        return None
    return Finding("oai-pmh", "protocol_recognized", protocol)


def _request_path(resp: Response) -> str:
    """The path of the address an OAI-PMH answer names in ``<request>`` ('' if none)."""
    root = _xml(resp)
    text = root.findtext(f"{_OAI_NS}request") if root is not None else None
    try:
        return urlsplit((text or "").strip()).path
    except ValueError:
        return ""


_SRU_NAMESPACES = (
    "{http://www.loc.gov/zing/srw/}",
    "{http://docs.oasis-open.org/ns/search-ws/sruResponse}",
)


_ZEEREX = "{http://explain.z3950.org/dtd/2.0/}"


def _zeerex(record_data: ET.Element) -> ET.Element | None:
    """The ZeeRex record an explain carries, packed as XML or as a string."""
    for child in record_data:
        return child
    text = (record_data.text or "").strip()
    if not text.startswith("<"):
        return None
    try:
        root: ET.Element = _safe_fromstring(text)
    except (ET.ParseError, ValueError):
        return None
    return root


def detect_sru(resp: Response) -> Finding | None:
    """An SRU explain that describes a server: a ZeeRex record with its serverInfo.

    An ``explainResponse`` alone proves little (an empty one is what a
    server answers that describes nothing): the record must be a ZeeRex
    ``explain`` with ``serverInfo``. The version is the one the answer
    states; the server behind it is never named (TST-03).
    """
    root = _xml(resp)
    if root is None:
        return None
    for ns in _SRU_NAMESPACES:
        if root.tag != f"{ns}explainResponse":
            continue
        data = root.find(f"{ns}record/{ns}recordData")
        explain = _zeerex(data) if data is not None else None
        if explain is None or explain.tag != f"{_ZEEREX}explain":
            return None
        if explain.find(f"{_ZEEREX}serverInfo") is None:
            return None
        version = (root.findtext(f"{ns}version") or "").strip()
        return Finding("sru", "protocol_recognized", version or None)
    return None


def _omeka_item(doc: Any) -> bool:
    """An Omeka S item as its REST API represents it (JSON-LD, ``o:`` terms)."""
    if not isinstance(doc, dict) or not isinstance(doc.get("o:id"), int):
        return False
    kinds = doc.get("@type")
    kinds = kinds if isinstance(kinds, list) else [kinds]
    return "o:Item" in kinds and isinstance(doc.get("@context"), str)


def _cut_list(body: bytes) -> tuple[bool, Any]:
    """``(is a JSON list, its first element or None)`` of a body cut short."""
    text = body.decode("utf-8", errors="ignore").lstrip()
    if not text.startswith("["):
        return False, None
    try:
        first, _end = json.JSONDecoder().raw_decode(text[1:].lstrip())
    except ValueError:
        return True, None
    return True, first


def detect_omeka_s(resp: Response) -> Finding | None:
    """``/api/items``: a JSON list of items, and the ``Omeka-S-Version`` header.

    Both make a confirmation: the list's structure (or an empty list) and
    the version Omeka S sends with every API answer. Items without the
    header make it probable. A list the probe had to cut (its body cap) is
    judged on its first item; when even that one was cut, on the header.
    """
    version = resp.headers.get("omeka-s-version", "").strip() or None
    doc = _json(resp)
    if doc is None and len(resp.body) >= _MAX_BODY_BYTES:
        is_list, first = _cut_list(resp.body)
        if is_list and first is None:
            return Finding("omeka-s", "confirmed", version) if version is not None else None
        doc = [first] if is_list else None
    if not isinstance(doc, list):
        return None
    structural = bool(doc) and all(_omeka_item(d) for d in doc)
    if version is not None and (structural or not doc):
        return Finding("omeka-s", "confirmed", version)
    if structural:
        return Finding("omeka-s", "probable")
    return None


KOHA = "koha"


def detect_koha_oai(resp: Response) -> Finding | None:
    """A valid OAI-PMH 2.0 ``Identify`` on Koha's own path (``/cgi-bin/koha/oai.pl``).

    The structure proof of Koha (I-43): the protocol answers on a path
    that belongs to Koha (CON-04), and names its own script as the
    address of the request (Koha writes ``.../oai.pl``). A server that
    answers ``Identify`` under any path but names another address (the
    OAI-PMH provider of CollectiveAccess routes every path below its own
    to it, lot L5-h) is not Koha. It names no version: alone, probable.
    """
    if detect_oai(resp) is None or not _request_path(resp).endswith("/oai.pl"):
        return None
    return Finding(KOHA, "probable")


# What Koha::Template::Plugin::Asset appends to an OPAC asset: ``_`` and
# Koha's version ``MM.mm.pp.bbb`` written ``MM.mmppbbb``, before the
# extension (``opac_25.1111000.css`` is 25.11.11).
_ASSET_ATTR = re.compile(r"""\b(?:href|src)\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.IGNORECASE)
_ASSET_SUFFIX = re.compile(r"_(\d{2})\.(\d{2})(\d{2})(\d{3})\.(?:css|js)$")


def koha_asset_version(html: str) -> tuple[str | None, str | None]:
    """``(version, None)``, or ``(None, why)``, from the OPAC's asset URLs.

    Strict (I-43): at least two distinct assets carry the suffix, every
    one the same, decoded as ``MM.mmppbbb`` (two-digit minor and patch,
    three-digit build). Any other value, or two values, is no version.
    ``(None, None)``: no suffix at all.
    """
    suffixes: dict[str, str] = {}
    for match in _ASSET_ATTR.finditer(html):
        url = (match.group(1) or match.group(2) or "").split("?", 1)[0].split("#", 1)[0]
        found = _ASSET_SUFFIX.search(url)
        if found is not None:
            suffixes[url] = ".".join(found.groups())
    if not suffixes:
        return None, None
    values = set(suffixes.values())
    if len(values) > 1:
        return None, "the OPAC's assets carry different version suffixes"
    if len(suffixes) < 2:
        return None, "a single OPAC asset carries a version suffix"
    major, minor, patch, _build = values.pop().split(".")
    return f"{int(major)}.{minor}.{patch}", None


def detect_koha_opac_assets(resp: Response) -> Finding | None:
    """The version proof of Koha: its OPAC's asset suffix (I-43).

    It recognises nothing alone: :func:`detect` keeps it only next to the
    structure proof of the same origin (``evidence_required``).
    """
    if _xml(resp) is not None or _json(resp) is not None:
        return None
    text = resp.body.decode("utf-8", errors="replace")
    version, note = koha_asset_version(text)
    if version is None and note is None:
        return None
    return Finding(KOHA, "probable", version, note)


ATOM = "atom"


def detect_atom_oai(resp: Response) -> Finding | None:
    """A valid OAI-PMH 2.0 ``Identify`` on AtoM's own path (``/;oai``).

    The structure proof of AtoM (I-43): the protocol answers on the path
    arOaiPlugin routes, which belongs to AtoM (CON-04). It names no
    version (AtoM's ``Identify`` carries none): alone, probable. AtoM
    names that path as the address of the request (``.../;oai``); a
    server that answers under any path but names another address
    (CollectiveAccess's provider, lot L5-h) is not AtoM.
    """
    if detect_oai(resp) is None or not _request_path(resp).endswith("/;oai"):
        return None
    return Finding(ATOM, "probable")


_DC = "{http://purl.org/dc/elements/1.1/}"
# An AtoM slug (QubitSlug::slugify: lower-case letters, digits, hyphens).
_ATOM_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,254}$")


def _complete_records(body: bytes) -> list[ET.Element]:
    """The ``record`` elements a (possibly cut) OAI-PMH answer holds whole.

    Read incrementally by defusedxml's parser (the body is at most the
    probe's 256 KB cap): the records closed before the cut are kept. A
    body that declares an entity or an external DTD yields none.
    """
    records: list[ET.Element] = []
    try:
        # typeshed's union for the events does not unpack: only "end"
        # events are asked for, whose second item is an element.
        events = cast(
            "Iterator[tuple[str, object]]",
            _safe_iterparse(io.BytesIO(body[:_MAX_BODY_BYTES]), events=("end",)),
        )
        for _event, element in events:
            if isinstance(element, ET.Element) and element.tag == f"{_OAI_NS}record":
                records.append(element)
    except ValueError:
        return []  # an entity or a DTD: nothing is read from this body
    except ET.ParseError:
        pass  # cut short: the records closed before the cut
    return records


def locate_atom_description(resp: Response) -> str | None:
    """The EAD export of one description AtoM's OAI-PMH lists, or ``None``.

    Read in the first ``ListRecords`` page in Dublin Core: the last live
    record of the page that is not a collection root (its set is not
    itself: AtoM's set of a record is its collection root). The export
    holds a description's whole subtree, so the one least likely to hold
    others is chosen: a root never, and AtoM lists the oldest changes
    first, parents usually before their children. Its first
    ``dc:identifier`` is the description's address (the site's base URL
    and its slug); only the slug is kept: the path is asked at the probed
    installation, never at the address the record names.
    """
    for record in reversed(_complete_records(resp.body)):
        header = record.find(f"{_OAI_NS}header")
        if header is None or header.get("status") == "deleted":
            continue
        identifier = (header.findtext(f"{_OAI_NS}identifier") or "").strip()
        sets = {(s.text or "").strip() for s in header.findall(f"{_OAI_NS}setSpec")}
        if not identifier or identifier in sets:
            continue
        values = [(e.text or "").strip() for e in record.iter(f"{_DC}identifier")]
        address = next((v for v in values if v.startswith(("http://", "https://"))), None)
        if address is None:
            return None
        slug = urlsplit(address).path.rstrip("/").rsplit("/", 1)[-1]
        if not _ATOM_SLUG.fullmatch(slug):
            return None
        return f"/{slug};ead?sf_format=xml"
    return None


# sfEadPlugin's ``<profiledesc><creation>``: "Generated by" (translated) and
# ``Access to Memory (AtoM) <qubitConfiguration::VERSION>``, then the date.
_EAD_HEADER = re.compile(r"<eadheader\b.*?</eadheader>", re.DOTALL)
_EAD_CREATION = re.compile(r"<creation\b")
_ATOM_EAD_CREATION = re.compile(
    r"<profiledesc>\s*<creation>[^<]*?\bAccess to Memory \(AtoM\) (\d+\.\d+\.\d+)\s*<date\b"
)
_EAD_ROOT = re.compile(r"^\s*(?:<\?xml[^>]*\?>\s*)?(?:<!DOCTYPE ead\b[^>]*>\s*)?<ead[\s>]")


def detect_atom_ead_version(resp: Response) -> Finding | None:
    """The version proof of AtoM: its EAD 2002 export's ``creation`` (I-43).

    AtoM writes its version in no response of its OAI-PMH and in no page
    of its public site; its EAD export of a public description names the
    software that generated it. It recognises nothing alone:
    :func:`detect` keeps it only next to the structure proof of the same
    origin (``evidence_required``). Strict: an EAD document whose header
    holds one ``creation``, which names AtoM with a three-part version.
    """
    text = resp.body.decode("utf-8", errors="replace")
    if not _EAD_ROOT.match(text):
        return None
    header = _EAD_HEADER.search(text)
    if header is None or len(_EAD_CREATION.findall(header.group(0))) != 1:
        return None
    found = _ATOM_EAD_CREATION.findall(header.group(0))
    if len(found) != 1:
        return None
    return Finding(ATOM, "probable", found[0])


LOCATORS: dict[str, Callable[[Response], str | None]] = {
    "atom_oai_description": locate_atom_description,
}


DETECTORS: dict[str, Callable[[Response], Finding | None]] = {
    "es_root_version": detect_elasticsearch,
    "os_root_distribution": detect_opensearch,
    "solr_system_info": detect_solr,
    "oai_identify": detect_oai,
    "sru_explain": detect_sru,
    "omeka_s_items": detect_omeka_s,
    "koha_oai_identify": detect_koha_oai,
    "koha_opac_assets": detect_koha_opac_assets,
    "atom_oai_identify": detect_atom_oai,
    "atom_ead_version": detect_atom_ead_version,
}


def classify(signature_id: str, resp: Response) -> Finding | None:
    """Run one detector; 401/403 is *not* evidence of any product."""
    if resp.status in {401, 403}:
        return None
    if resp.status != 200:
        return None
    detector = DETECTORS.get(signature_id)
    return detector(resp) if detector is not None else None


SOLR_SYSTEM_INFO_PATH = "/solr/admin/info/system"


def root_evidence(root: Any, *, path: str = "/") -> list[dict[str, Any]]:
    """Evidence for a document the setup wizard already fetched at ``path``.

    The detectors the registry declares for that probe path judge it
    (``/``: Elasticsearch and OpenSearch roots; ``/solr/admin/info/system``:
    Solr); what is kept is the signature that matched and the version it
    read, never the body (I-3). No match keeps an entry without a
    signature, so a document that only looked right is not recorded as
    proof.
    """
    resp = Response(200, {}, json.dumps(root).encode("utf-8"))
    signatures = [sig for probe_path, sig in _probe_plan() if probe_path == path]
    for signature_id in signatures:
        finding = classify(signature_id, resp)
        if finding is not None:
            return [
                {
                    "path": path,
                    "status": 200,
                    "signature": signature_id,
                    "product": finding.product,
                    "class": finding.detection_class,
                    "version": finding.version,
                }
            ]
    return [{"path": path, "status": 200, "signature": None}]


# ---------------------------------------------------------------------------
# Probing
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Evidence:
    """What a verdict rests on; never a response body (I-3)."""

    path: str
    status: int | None
    signature: str
    version: str | None = None
    note: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "status": self.status,
            "signature": self.signature,
            "version": self.version,
            "note": self.note,
        }


@dataclass(frozen=True)
class Candidate:
    product: str
    detection_class: DetectionClass
    version: str | None
    evidence: tuple[Evidence, ...]


@dataclass(frozen=True)
class DetectionResult:
    target: Target
    detection_class: DetectionClass
    candidates: tuple[Candidate, ...]
    evidence: tuple[Evidence, ...]
    requests_made: int
    budget_exhausted: bool = False
    notes: tuple[str, ...] = field(default=())

    @property
    def best(self) -> Candidate | None:
        return self.candidates[0] if self.candidates else None


def _probe_plan() -> list[tuple[str, str]]:
    """``(probe_path, signature_id)`` pairs judged on the probe's own answer."""
    return [(path, sig) for path, sig, _at, locate, _p in _located_plan() if locate is None]


def _located_plan(
    products: frozenset[str] | None = None,
) -> list[tuple[str, str, bool, str | None, str]]:
    """``(probe_path, signature_id, at_installation, locator, product)``, deduplicated.

    ``at_installation``: the signature belongs to a product that declares
    its interface path (CON-04), so it is probed under the installation an
    address typed with that path names (:func:`installation_url`).
    ``locator``: a located probe (:data:`LOCATORS`), whose detector judges
    the answer at the path the locator reads in the probe's answer.
    ``product``: the registry entry the signature belongs to.
    ``products`` keeps the signatures of these registry entries only.
    """
    seen: set[tuple[str, str]] = set()
    plan: list[tuple[str, str, bool, str | None, str]] = []
    for entry in load_registry().values():
        if products is not None and entry.id not in products:
            continue
        for sig in entry.signatures:
            key = (sig.probe_path, sig.detector)
            if key in seen or sig.detector not in DETECTORS:
                continue
            if sig.locate is not None and sig.locate not in LOCATORS:
                continue
            seen.add(key)
            plan.append(
                (
                    sig.probe_path,
                    sig.detector,
                    entry.interface_path is not None,
                    sig.locate,
                    entry.id,
                )
            )
    return plan


def installation_url(url: str) -> str:
    """``url`` without a product's interface path it ends with (CON-04).

    ``https://opac.example.org/cgi-bin/koha/oai.pl`` is Koha's OAI-PMH
    interface of the installation ``https://opac.example.org``: Koha's
    signatures are probed there, never under the interface itself.
    """
    for entry in load_registry().values():
        suffix = entry.interface_path
        if suffix and url.endswith(suffix) and len(url) > len(suffix):
            return url[: -len(suffix)]
    return url


def _combine(
    product: str, items: list[tuple[Finding, Evidence]]
) -> tuple[DetectionClass, str | None, list[str]] | None:
    """The verdict on ``product`` from every proof of one origin (I-43).

    A product that declares ``evidence_required`` is confirmed only when
    each required signature matched and the version proof gave a version;
    with its structure proof but not the rest, probable, version unknown;
    with a version proof alone, not recognised at all. ``None``: no
    candidate.
    """
    entry = load_registry().get(product)
    if entry is None or not entry.evidence_required:
        best = max(items, key=lambda item: _CLASS_RANK[item[0].detection_class])[0]
        return best.detection_class, best.version, []
    roles = {s.detector: s.proves for s in entry.signatures}
    matched = {ev.signature: finding for finding, ev in items}
    if not any(roles.get(sig) == "structure" for sig in matched):
        return None
    notes = [f.note for f in matched.values() if f.note]
    versions = [
        f.version for sig, f in matched.items() if roles.get(sig) == "version" and f.version
    ]
    if all(req in matched for req in entry.evidence_required) and len(set(versions)) == 1:
        return "confirmed", versions[0], notes
    if not versions and not notes:
        notes.append(f"{entry.label}: no proof of its version at this address")
    return "probable", None, notes


def _probe_url(base: str, probe_path: str) -> str:
    """A probe under the installation path (CON-04: sub-paths and proxies).

    ``?verb=Identify`` is a request *on* the base URL (an OAI or SRU
    endpoint), not on a guessed sub-path: Silene never invents an
    interface URL.
    """
    if probe_path.startswith("?"):
        return base + probe_path
    return base + probe_path


def _version_supported(product: str, version: str | None) -> bool | None:
    entry = load_registry().get(product)
    if entry is None or version is None or not entry.qualification.supported_ranges:
        return None
    try:
        return entry.qualification.in_supported_range(version.split("-", 1)[0])
    except ValueError:
        return None


def detect(
    raw_url: str,
    *,
    budget: ProbeBudget | None = None,
    client: SourceClient | None = None,
    clock: Callable[[], float] = time.monotonic,
    products: frozenset[str] | None = None,
    address_scope: AddressScope = "auto",
) -> DetectionResult:
    """Probe ``raw_url`` within ``budget`` and classify what answers.

    Probes carry no credentials and stay on the given origin; redirects
    are not followed (a redirect elsewhere is not the source).
    ``products`` sends only the probes of these registry entries (a
    configured source's product checked again, I-42).
    """
    target = normalize_target(raw_url)
    budget = budget or ProbeBudget.from_env()
    installation = installation_url(target.url)
    # Group by URL: one request serves every detector of the same path.
    by_url: dict[str, list[str]] = {}
    # Located probes: the URL whose answer names the path to judge, and the
    # product whose structure proof must match first.
    located: dict[str, list[tuple[str, str, str, str]]] = {}
    shown: dict[str, str] = {}
    for probe_path, signature, at_installation, locate, product in _located_plan(products):
        base = installation if at_installation else target.url
        url = _probe_url(base, probe_path)
        if locate is None:
            by_url.setdefault(url, []).append(signature)
        else:
            located.setdefault(url, []).append((locate, signature, base, product))
        shown[url] = (url[len(base) :] or "/") if base == installation else ""
    # A located probe's source is asked only once its product's own
    # signatures matched (AtoM's ListRecords after its Identify): another
    # product's server never pays for it.
    sources = [u for u in located if u not in by_url]
    urls = list(by_url)
    notes: list[str] = []
    exhausted = len(urls) > budget.max_requests
    if exhausted:
        notes.append(f"probe budget: {budget.max_requests} of {len(urls)} probes sent")
        urls = urls[: budget.max_requests]

    own_client = client is None
    http = client or source_client(
        perimeter=Perimeter.of(target.url, address_scope),
        timeout=budget.per_request_seconds,
        headers={"User-Agent": "Silene"},
    )
    started = clock()
    responses: dict[str, Response | str] = {}

    def fetch(url: str) -> Response | str:
        remaining = budget.total_seconds - (clock() - started)
        if remaining <= 0:
            return "deadline"
        timeout = min(budget.per_request_seconds, remaining)
        try:
            with http.stream("GET", url, timeout=timeout) as resp:
                body = b""
                for chunk in resp.iter_bytes():
                    body += chunk
                    if len(body) >= _MAX_BODY_BYTES:
                        break
                headers = {
                    k.lower(): v
                    for k, v in resp.headers.items()
                    if k.lower()
                    in {"content-type", "server", "www-authenticate", "omeka-s-version"}
                }
                if clock() - started > budget.total_seconds:
                    return "deadline"  # arrived too late: not used
                return Response(resp.status_code, headers, body[:_MAX_BODY_BYTES])
        except httpx.TimeoutException:
            return "timeout"
        except httpx.HTTPError as exc:
            return type(exc).__name__

    def wave(batch: list[str]) -> None:
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=budget.concurrency)
        try:
            futures = {pool.submit(fetch, url): url for url in batch}
            try:
                for fut in concurrent.futures.as_completed(
                    futures, timeout=max(0.0, budget.total_seconds - (clock() - started))
                ):
                    responses[futures[fut]] = fut.result()
            except concurrent.futures.TimeoutError:
                notes.append("probe deadline reached")
        finally:
            # Never wait past the deadline for a slow probe: queued ones are
            # cancelled, running ones finish in the background and are ignored.
            pool.shutdown(wait=False, cancel_futures=True)

    def product_matched(url: str, product: str) -> bool:
        outcome = responses.get(url)
        if not isinstance(outcome, Response):
            return False
        return any(
            (f := classify(sig, outcome)) is not None and f.product == product
            for sig in by_url.get(url, [])
        )

    def follow(batch: list[str], kind: str) -> list[str]:
        """Send what fits of ``batch`` in the budget left; the URLs sent."""
        room = max(budget.max_requests - len(urls), 0)
        if len(batch) > room:
            nonlocal exhausted
            exhausted = True
            notes.append(f"probe budget: {room} of {len(batch)} {kind} sent")
            batch = batch[:room]
        if batch:
            wave(batch)
        return batch

    try:
        wave(urls)
        # Second wave: the sources of located probes whose product matched.
        proven = {u for u in urls if by_url[u]}
        gated = [
            u
            for u in sources
            if any(
                product_matched(p, product) for p in proven for _l, _s, _b, product in located[u]
            )
        ]
        for url in follow(gated, "located sources"):
            by_url[url] = []
            urls.append(url)
        # Third wave: the paths their answers name.
        second: dict[str, list[str]] = {}
        for url in [u for u in urls if u in located]:
            outcome = responses.get(url)
            if not isinstance(outcome, Response) or outcome.status != 200:
                continue
            for locate, signature, base, _product in located[url]:
                path = LOCATORS[locate](outcome)
                if path is None:
                    continue
                target_url = base + path
                second.setdefault(target_url, []).append(signature)
                shown[target_url] = path if base == installation else ""
        for url in follow([u for u in second if u not in by_url], "located probes"):
            by_url[url] = second[url]
            urls.append(url)
    finally:
        if own_client:
            http.close()

    evidence: list[Evidence] = []
    findings: dict[str, list[tuple[Finding, Evidence]]] = {}
    auth_required = False
    for url in urls:
        path = shown[url] or url[len(target.url) :] or "/"
        outcome = responses.get(url, "deadline")
        if isinstance(outcome, str):
            evidence.append(Evidence(path, None, "-", note=outcome))
            continue
        if outcome.status in {401, 403}:
            auth_required = True
            evidence.append(Evidence(path, outcome.status, "-", note="authentication required"))
            continue
        matched = False
        for signature in by_url[url]:
            finding = classify(signature, outcome)
            if finding is None:
                continue
            matched = True
            ev = Evidence(path, outcome.status, signature, finding.version, finding.note)
            evidence.append(ev)
            findings.setdefault(finding.product, []).append((finding, ev))
        if not matched:
            note = "no signature matched" if by_url[url] else "located probe"
            evidence.append(Evidence(path, outcome.status, "-", note=note))

    candidates: list[Candidate] = []
    for product, items in findings.items():
        verdict = _combine(product, items)
        if verdict is None:
            continue
        cls, version, why = verdict
        notes.extend(why)
        if cls == "confirmed" and _version_supported(product, version) is False:
            cls = "unsupported"
        candidates.append(Candidate(product, cls, version, tuple(ev for _, ev in items)))
    candidates.sort(key=lambda c: (-_CLASS_RANK[c.detection_class], c.product))

    if candidates:
        overall: DetectionClass = candidates[0].detection_class
        if len({c.product for c in candidates if c.detection_class == overall}) > 1:
            notes.append("several products match: confirm which one")
    elif auth_required:
        overall = "auth_required"
    else:
        overall = "unknown"
    return DetectionResult(
        target=target,
        detection_class=overall,
        candidates=tuple(candidates),
        evidence=tuple(evidence),
        requests_made=len(urls),
        budget_exhausted=exhausted,
        notes=tuple(notes),
    )
