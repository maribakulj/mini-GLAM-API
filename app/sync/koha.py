"""Koha, read through its OAI-PMH server (lot L5-d; decisions I-41 to I-46).

Silene reads Koha anonymously at ``/cgi-bin/koha/oai.pl`` (never through
SRU, I-41), in MARCXML (I-46). What Koha serves there follows the OPAC's
rules since 25.11.05 (bug 37713): a record suppressed from the OPAC, or
whose items the ``OpacHiddenItems`` rules all hide, is served as deleted;
subfields hidden at the OPAC are left out. On Silene's side, fail closed:

* the version is proven before anything is read, and checked again at
  each synchronisation (:func:`assess`): a version that serves hidden
  records, or one that cannot be read, is level D, whatever connector the
  operator chose (I-42), and nothing is read;
* the format is chosen in ``ListMetadataFormats`` by its namespace
  (``http://www.loc.gov/MARC21/slim``, the first token of
  ``metadataNamespace``: Koha writes the schema location after it), never
  by its name; Koha may announce several (its ``marc21`` with items, its
  ``marcxml`` without): the one whose records carry no item field is
  preferred (:func:`choose_prefix`);
* item fields (952 in MARC 21, 995 in UNIMARC), every local field (9XX,
  942$n and the set keys included) and every local subfield ``$9``
  (Koha's authority links) are dropped from each record
  before anything else reads it (:func:`record_document`);
* the MARC flavour is the operator's, proposed from the records
  (:func:`propose_flavour`); records that contradict it stop the run
  before anything is written (``409 marc_flavour_mismatch``).

A record becomes a flat document: ``id`` (the biblionumber, from the
OAI identifier), ``type`` (the leader's type of record) and one
``marc_<tag><code>`` field per subfield (a list when repeated); the
registry's mapping profile of the flavour (``koha-marc21-v1``,
``koha-unimarc-v1``) chooses what is published (MAP-02).
"""

from __future__ import annotations

import time
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

import httpx

from app.connectors.contracts import Capabilities
from app.connectors.detection import ProbeBudget, detect, installation_url, normalize_target
from app.connectors.errors import ConnectorError
from app.connectors.levels import LevelAssessment, LiveChecks, SourceIdentity, support_level
from app.connectors.registry import load_registry
from app.errors import AppError
from app.importers.oaipmh import _NS, _detect_oaipmh_error, _parse_response, _text
from app.network.egress import SourceClient
from app.sync import recheck
from app.sync.harvest import fetch, parse_page
from app.sync.recheck import Repository

KOHA = "koha"
INTERFACE_PATH = "/cgi-bin/koha/oai.pl"
MARC_NAMESPACE = "http://www.loc.gov/MARC21/slim"
_MARC = "{" + MARC_NAMESPACE + "}"
FLAVOURS = ("marc21", "unimarc")
# Where Koha keeps items: never read unless the operator widens (I-44).
ITEM_TAGS = frozenset({"952", "995"})
# The record's own evidence of its MARC flavour (:func:`propose_flavour`).
FLAVOUR_FIELD = "@marc_flavour"
# Leader position 06, type of record (MARC 21 and UNIMARC agree on these).
_RECORD_TYPES = {
    "a": "text",
    "b": "text",
    "c": "notated music",
    "d": "notated music",
    "e": "cartographic material",
    "f": "cartographic material",
    "g": "projected medium",
    "i": "sound recording",
    "j": "sound recording",
    "k": "still image",
    "l": "electronic resource",
    "m": "electronic resource",
    "o": "kit",
    "p": "mixed materials",
    "r": "three-dimensional object",
    "t": "text",
}
# The version check of a synchronisation (not the assistant's discovery,
# CON-03): Koha's two probes, with the time a harvest request has.
CHECK_BUDGET = ProbeBudget(
    max_requests=2, concurrency=2, per_request_seconds=30.0, total_seconds=60.0
)
# Share of the decisive records a flavour needs to be proposed.
_FLAVOUR_MAJORITY = 0.8


def _invalid(message: str) -> ConnectorError:
    return ConnectorError("invalid_configuration", message, {"scope": "koha"})


def oai_url(address: str) -> str:
    """Koha's OAI-PMH interface for an OPAC address, or for that interface itself.

    ``https://opac.example.org`` and ``https://opac.example.org/cgi-bin/koha/oai.pl``
    both give the second. No credentials, query string or fragment.
    """
    target = normalize_target(address)
    return installation_url(target.url) + INTERFACE_PATH


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------


def _kept(tag: str, include_items: bool) -> bool:
    """Whether a data field reaches the document (9XX never, items on widening)."""
    if not (len(tag) == 3 and tag.isdigit()) or tag.startswith("00"):
        return False
    if tag.startswith("9"):
        return include_items and tag in ITEM_TAGS
    return True


def _flavour_evidence(record: ET.Element) -> str | None:
    """``marc21`` or ``unimarc`` when the record's title field says it, else ``None``."""
    tags = {field.get("tag") for field in record.findall(f"{_MARC}datafield")}
    if "245" in tags and "200" not in tags:
        return "marc21"
    if "200" in tags and "245" not in tags:
        return "unimarc"
    return None


def record_document(
    header: ET.Element, metadata: ET.Element | None, *, include_items: bool = False
) -> dict[str, Any] | None:
    """One Koha OAI-PMH record as a flat document; ``None`` for a deleted header.

    Item fields and local fields are dropped first (fail closed): no
    mapping can read them, whatever the operator configures.
    """
    if header.get("status", "").strip() == "deleted" or metadata is None:
        return None
    record = metadata.find(f"{_MARC}record")
    if record is None:
        return None
    doc: dict[str, list[str]] = {}
    for field in record.findall(f"{_MARC}datafield"):
        tag = (field.get("tag") or "").strip()
        if not _kept(tag, include_items):
            continue
        for sub in field.findall(f"{_MARC}subfield"):
            code = (sub.get("code") or "").strip()
            value = (sub.text or "").strip()
            # ``$9`` is local in MARC (Koha's link to its authority id).
            if len(code) == 1 and code.isalnum() and code != "9" and value:
                doc.setdefault(f"marc_{tag}{code.lower()}", []).append(value)
    out: dict[str, Any] = {k: v[0] if len(v) == 1 else v for k, v in doc.items()}
    # Koha's OAI identifier is ``<archiveID>:<biblionumber>``: the
    # biblionumber is the one identifier Koha keeps unique (001 is
    # whatever the cataloguing source wrote there).
    identifier = _text(header.find("oai:identifier", _NS))
    control = identifier.rsplit(":", 1)[-1].strip()
    if not control:
        return None
    out["id"] = control
    leader = (_text(record.find(f"{_MARC}leader")) + " " * 24)[:24]
    out["type"] = _RECORD_TYPES.get(leader[6], "record")
    flavour = _flavour_evidence(record)
    if flavour is not None:
        out[FLAVOUR_FIELD] = flavour
    return out


def record_parser(
    include_items: bool = False,
) -> Callable[[ET.Element, ET.Element | None], dict[str, Any] | None]:
    """:func:`record_document` as the harvest's record parser."""

    def _parse(header: ET.Element, metadata: ET.Element | None) -> dict[str, Any] | None:
        return record_document(header, metadata, include_items=include_items)

    return _parse


def propose_flavour(docs: list[dict[str, Any]]) -> str | None:
    """The flavour most records show (four in five of those that show one), else ``None``."""
    shown = [d.get(FLAVOUR_FIELD) for d in docs if d.get(FLAVOUR_FIELD) in FLAVOURS]
    for flavour in FLAVOURS:
        if shown and shown.count(flavour) >= _FLAVOUR_MAJORITY * len(shown):
            return flavour
    return None


def check_flavour(declared: str, docs: list[dict[str, Any]]) -> None:
    """``409 marc_flavour_mismatch`` when the records show another flavour (I-46)."""
    proposed = propose_flavour(docs)
    if proposed is not None and proposed != declared:
        raise AppError(
            "marc_flavour_mismatch",
            f"The Koha records read are {proposed}, not {declared}: confirm the MARC "
            "flavour again; nothing was written",
            {"scope": "koha", "declared": declared, "records": proposed},
            status_code=409,
        )


# ---------------------------------------------------------------------------
# Formats
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MarcFormat:
    prefix: str
    namespace: str


def marc_formats(
    client: httpx.Client, url: str, *, sleep: Callable[[float], None] = time.sleep
) -> list[MarcFormat]:
    """The formats Koha announces in the MARCXML namespace, in its order.

    Koha writes ``metadataNamespace`` as the namespace and the schema
    location, separated by a space: the first token is the namespace.
    """
    root = _parse_response(fetch(client, url, {"verb": "ListMetadataFormats"}, sleep=sleep))
    _detect_oaipmh_error(root)
    out: list[MarcFormat] = []
    for fmt in root.iterfind("oai:ListMetadataFormats/oai:metadataFormat", _NS):
        prefix = _text(fmt.find("oai:metadataPrefix", _NS))
        tokens = _text(fmt.find("oai:metadataNamespace", _NS)).split()
        if prefix and tokens and tokens[0] == MARC_NAMESPACE:
            out.append(MarcFormat(prefix, tokens[0]))
    return out


@dataclass(frozen=True)
class Sample:
    """The first page of records in a format: what choosing it rests on."""

    prefix: str
    documents: tuple[dict[str, Any], ...]
    with_items: int


def sample(
    client: httpx.Client,
    url: str,
    prefix: str,
    *,
    sleep: Callable[[float], None] = time.sleep,
    set_spec: str | None = None,
) -> Sample:
    """The first ``ListRecords`` page of ``prefix``, items counted, nothing kept."""
    params = {"verb": "ListRecords", "metadataPrefix": prefix}
    if set_spec:
        params["set"] = set_spec
    root = _parse_response(fetch(client, url, params, sleep=sleep))
    with_items = 0
    for record in root.iterfind("oai:ListRecords/oai:record/oai:metadata", _NS):
        marc = record.find(f"{_MARC}record")
        if marc is not None and any(
            f.get("tag") in ITEM_TAGS for f in marc.findall(f"{_MARC}datafield")
        ):
            with_items += 1
    page = parse_page(root, record_parser(include_items=False))
    return Sample(prefix, tuple(doc for _rid, doc in page.upserts), with_items)


#: Koha's MARCXML format without items (``marcxml`` in its default
#: OAI-PMH configuration); ``marc21`` carries them with ``include_items``.
ITEM_FREE_PREFIX = "marcxml"


def choose_prefix(
    client: httpx.Client,
    url: str,
    *,
    include_items: bool = False,
    set_spec: str | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> Sample:
    """The MARCXML format to read, by namespace; the one without items by default.

    The formats of the namespace are sampled (one page each) until one
    fits. Koha announces them in an order that changes from one request to
    the next, so ``marcxml``, Koha's item-free format, comes first without
    items and last with them; the others keep Koha's order. Without items:
    the first whose records carry no item field, else the first (items are
    dropped anyway). With items (a widening, I-44): the first whose records
    carry them, else ``409 koha_items_unavailable``. A source that reads
    one set samples that set (its records are the ones read).
    """
    formats = marc_formats(client, url, sleep=sleep)
    if not formats:
        raise AppError(
            "koha_format_unavailable",
            f"Koha's OAI-PMH server announces no MARCXML format (namespace {MARC_NAMESPACE})",
            {"scope": "koha"},
            status_code=409,
        )
    # Sampled one at a time: a format with items is read only when every
    # one before it carries items too.
    ordered = sorted(formats, key=lambda f: (f.prefix == ITEM_FREE_PREFIX) == include_items)
    samples: list[Sample] = []
    for fmt in ordered:
        found = sample(client, url, fmt.prefix, sleep=sleep, set_spec=set_spec)
        if bool(found.with_items) == include_items:
            return found
        samples.append(found)
    if include_items:
        raise AppError(
            "koha_items_unavailable",
            "Koha's OAI-PMH server serves no MARCXML format with items "
            "(include_items in OAI-PMH:ConfFile)",
            {"scope": "koha"},
            status_code=409,
        )
    return samples[0]


# ---------------------------------------------------------------------------
# Withdrawal
# ---------------------------------------------------------------------------


def repository(
    url: str, prefix: str, *, include_items: bool = False, set_spec: str | None = None
) -> Repository:
    """Koha's OAI-PMH server as a full run asks it again, in the run's format."""
    return Repository(
        url=url,
        prefix=prefix,
        parser=record_parser(include_items),
        name="Koha",
        scope=KOHA,
        set_spec=set_spec,
    )


def still_served(
    client: httpx.Client,
    url: str,
    prefix: str,
    absent: list[str],
    *,
    include_items: bool = False,
    set_spec: str | None = None,
    max_checked: int | None = None,
    max_seconds: float | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Iterator[list[tuple[str, dict[str, Any]]]]:
    """The absent records Koha still serves, asked one by one (``GetRecord``).

    A full run lists every record Koha serves, but a list may skip one (a
    page that shifted while it was read): each record the active
    generation serves and the run did not read is asked again before it
    is withdrawn. One Koha serves live, in the chosen set when the source
    reads one, joins the new generation; ``idDoesNotExist`` or a deleted
    header (deleted, suppressed, every item hidden: bug 37713 applies to
    ``GetRecord`` as to the lists) confirms the withdrawal; any other
    answer stops the run with nothing withdrawn. Bounded in count and
    time (:func:`app.sync.recheck.still_served`).
    """
    return recheck.still_served(
        client,
        repository(url, prefix, include_items=include_items, set_spec=set_spec),
        absent,
        max_checked=max_checked,
        max_seconds=max_seconds,
        sleep=sleep,
        clock=clock,
    )


# ---------------------------------------------------------------------------
# Level (decisions I-2, I-42, I-43)
# ---------------------------------------------------------------------------


def _identify(client: httpx.Client, url: str) -> dict[str, str]:
    root = _parse_response(fetch(client, url, {"verb": "Identify"}))
    _detect_oaipmh_error(root)
    info = root.find("oai:Identify", _NS)
    if info is None:
        raise AppError(
            "backend_unavailable",
            "OAI-PMH response did not contain an Identify block.",
            {"scope": "oaipmh"},
            status_code=502,
        )
    return {
        "protocol_version": _text(info.find("oai:protocolVersion", _NS)),
        "deleted_record": _text(info.find("oai:deletedRecord", _NS)),
    }


def capabilities(identify: dict[str, str]) -> Capabilities:
    """What a repository harvested into the store offers, from its ``Identify``."""
    deletions = identify.get("deleted_record") in {"persistent", "transient"}
    return Capabilities(
        text_search=False,
        lookup=False,
        filters=False,
        facets=False,
        sorts=False,
        suggest=False,
        date_range=False,
        enumeration=True,
        exact_totals=False,
        deletions=deletions,
        max_depth=None,
        visibility="public_surface",
        evidence=(f"deletedRecord={identify.get('deleted_record') or '?'}",),
    )


def on_interface_path(url: str) -> bool:
    """Whether ``url`` is on Koha's OAI-PMH path (where Koha can be recognised)."""
    try:
        return normalize_target(url).url.endswith(INTERFACE_PATH)
    except ConnectorError:
        return False


def recognised(
    url: str, *, client: SourceClient, budget: ProbeBudget | None = None
) -> SourceIdentity | None:
    """Koha behind ``url``, as detection proves it, or ``None``.

    Only an address that ends with Koha's interface path is probed
    (two requests, the probe budget applies); any other address is not
    Koha as far as Silene can tell (a rewritten path: the generic
    acknowledgement names the case, I-42).
    """
    if not on_interface_path(url):
        return None
    result = detect(url, budget=budget, client=client, products=frozenset({KOHA}))
    for candidate in result.candidates:
        if candidate.product == KOHA:
            return SourceIdentity(KOHA, candidate.detection_class, candidate.version)
    return None


def assess(
    connector: str,
    url: str,
    *,
    client: SourceClient,
    variant: str | None = None,
    budget: ProbeBudget | None = None,
) -> LevelAssessment:
    """The level of a pulled OAI-PMH source (``connector`` ``koha`` or ``oaipmh``).

    A Koha recognised behind it is judged by Koha's registry entry first,
    whatever the connector (I-42): a refused or unreadable version is D.
    The Koha connector on an address where Koha is not recognised is D
    as well: its interface does not answer there.
    """
    registry = load_registry()
    identify = _identify(client, url)
    found = recognised(url, client=client, budget=budget)
    caps = LiveChecks(capabilities(identify))
    protocol = identify.get("protocol_version") or None
    if connector == KOHA:
        identity = found or SourceIdentity(KOHA, "unknown")
        identity = SourceIdentity(KOHA, identity.detection_class, identity.version, variant=variant)
        return support_level(identity, registry[KOHA], caps, "passed")
    identity = (
        SourceIdentity(KOHA, found.detection_class, found.version, protocol_version=protocol)
        if found is not None
        else SourceIdentity("oai-pmh", "protocol_recognized", protocol)
    )
    return support_level(identity, registry["oai-pmh"], caps, "passed")


def refuse_unreadable(assessment: LevelAssessment) -> None:
    """``409 support_level_refused`` at D: nothing is read from the source (I-42).

    C is not refused here: it is a publication matter (an expert
    acknowledgement), and the assessment names the fallback.
    """
    if assessment.level == "D":
        details: dict[str, object] = {
            "level": assessment.level,
            "reasons": list(assessment.reasons),
            "notes": list(assessment.notes),
        }
        if assessment.fallback is not None:
            details["fallback"] = assessment.fallback
        raise AppError(
            "support_level_refused",
            f"This source cannot be read (level {assessment.level}): "
            + "; ".join(assessment.reasons),
            details,
            status_code=409,
        )


def check_generic_source(url: str, *, client: SourceClient) -> None:
    """A generic OAI-PMH source recognised as a refused Koha is not read (I-42).

    Only an address on Koha's interface path is checked (Koha is not
    recognised elsewhere): any other one costs no request.
    """
    if on_interface_path(url):
        refuse_unreadable(assess("oaipmh", url, client=client, budget=CHECK_BUDGET))
