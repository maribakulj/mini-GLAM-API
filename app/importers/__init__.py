"""app.importers — format parsers for synchronising into Silene's own store.

Each parser turns a source payload into flat ``dict`` documents; the
synchronisation in :mod:`app.sync` (``harvest.py`` for OAI-PMH,
``files.py`` for uploaded files, driven by ``task.py``) projects them
and writes them to the store Silene owns. Nothing here writes to a
search engine: Silene never writes to an engine it reads (decision
D-2).

Sprint 22 ships OAI-PMH / Dublin Core.
Sprint 24 adds LIDO (museum DAMS) over OAI-PMH **and** flat files.
Sprint 25 adds MARC21 / UNIMARC (ISO 2709 binary and MARCXML, over
OAI-PMH or flat files) plus CSV flat-file.
Sprint 26 adds EAD (archive finding aids).

This module also holds the per-kind contract of an import source
(:data:`SUPPORTED_KINDS`, :func:`normalize_metadata_prefix`) that the
admin REST API and UI validate against.

Scope freeze (see docs/adr-002-compiler-separation.md)
------------------------------------------------------
These are **lightweight built-in parsers**. They extract flat
fields; they deliberately do **not** build a semantic model (events,
agents with roles, normalised patrimonial dates, Linked Art
projection, CIDOC CRM alignment). Advanced format transformation is
delegated to the external document compiler described in ADR 002.

For contributors: if you are about to add a new field mapping to
LIDO / EAD / MARC here — stop and ask whether it belongs in the
compiler instead. The built-in parsers are in maintenance: bug
fixes welcome, new semantic coverage is not.
"""

from __future__ import annotations

import re
from typing import Any

from app.importers.csv_importer import SUPPORTED_CSV_ENCODINGS
from app.importers.ead import oai_record_to_docs as ead_oai_record_to_docs
from app.importers.lido import oai_record_to_doc as lido_oai_record_to_doc
from app.importers.marc import oai_record_parser_for_flavor

__all__ = [
    "OAIPMH_KINDS",
    "PULLED_KINDS",
    "SUPPORTED_KINDS",
    "SUPPORTED_MARC_FLAVORS",
    "ead_oai_record_to_docs",
    "lido_oai_record_to_doc",
    "normalize_metadata_prefix",
    "oai_record_parser_for_flavor",
]

# Every ``kind`` the system knows about. The admin REST schema
# validates the incoming payload against this set; the UI template
# renders the matching label for each entry.
SUPPORTED_KINDS: tuple[str, ...] = (
    "oaipmh",
    "oaipmh_lido",
    "oaipmh_marcxml",
    "oaipmh_ead",
    "lido_file",
    "marc_file",
    "marcxml_file",
    "csv_file",
    "ead_file",
    "dc_xml_file",
    "omeka_s",
    "sru",
    "koha",
    "atom",
    "collectiveaccess",
)

# Sub-set that supports the OAI-PMH ``Identify`` verb. The admin API
# and UI guard against calling ``/identify`` on flat-file kinds.
OAIPMH_KINDS: frozenset[str] = frozenset({"oaipmh", "oaipmh_lido", "oaipmh_marcxml", "oaipmh_ead"})

# Sources Silene reads at their address (a job pulls them), as opposed to
# files uploaded to a source (I-15): OAI-PMH, the Omeka S REST API, one
# SRU database (lot L5-a), Koha's OAI-PMH server (lot L5-d), AtoM's
# (lot L5-g) and CollectiveAccess's GraphQL services (lot L5-i).
PULLED_KINDS: frozenset[str] = OAIPMH_KINDS | {
    "omeka_s",
    "sru",
    "koha",
    "atom",
    "collectiveaccess",
}

# MARC flavors supported by :mod:`app.importers.marc`. Stored on the
# ``metadata_prefix`` column for MARC kinds.
SUPPORTED_MARC_FLAVORS: frozenset[str] = frozenset({"marc21", "unimarc"})


_OAI_PREFIX_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")
_DEFAULT_OAI_PREFIX = {"oaipmh": "oai_dc", "oaipmh_lido": "lido", "oaipmh_ead": "ead"}
_MARC_KINDS = frozenset({"oaipmh_marcxml", "marc_file", "marcxml_file"})


def normalize_metadata_prefix(kind: str, raw: str | None) -> str | None:
    """Validate the per-kind ``metadata_prefix`` and fill the kind default.

    Audit 2026-12 (P3.11): the REST API defaulted every source to
    ``oai_dc``, so a LIDO or EAD source created without an explicit
    prefix harvested Dublin Core and parsed it as LIDO/EAD, and a bad
    MARC flavor silently became ``marc21``. Raises ``ValueError``.
    """
    value = (raw or "").strip()
    if kind in _DEFAULT_OAI_PREFIX:
        if not value:
            return _DEFAULT_OAI_PREFIX[kind]
        if not _OAI_PREFIX_RE.match(value):
            raise ValueError(f"invalid OAI metadataPrefix {value!r}")
        if kind != "oaipmh" and value == "oai_dc":
            raise ValueError(f"{kind} sources cannot harvest oai_dc")
        return value
    if kind in _MARC_KINDS:
        flavor = value.lower() or "marc21"
        if flavor not in SUPPORTED_MARC_FLAVORS:
            raise ValueError(f"MARC flavor must be one of {sorted(SUPPORTED_MARC_FLAVORS)}")
        return flavor
    if kind == "csv_file":
        if not value:
            return None
        if value.lower() not in SUPPORTED_CSV_ENCODINGS:
            raise ValueError(f"CSV encoding must be one of {sorted(SUPPORTED_CSV_ENCODINGS)}")
        return value.lower()
    if kind == "koha":
        # The MARC flavour the operator confirmed (I-46); empty: not yet
        # confirmed, and nothing is synchronised until it is.
        if not value:
            return None
        if value.lower() not in SUPPORTED_MARC_FLAVORS:
            raise ValueError(f"MARC flavour must be one of {sorted(SUPPORTED_MARC_FLAVORS)}")
        return value.lower()
    if kind == "sru":
        # The record format read: explicit, never guessed (decision I-40).
        from app.sync.sru import check_record_format

        return check_record_format(value)
    if kind == "atom":
        # AtoM is read in Dublin Core only (EAD is out of V1, D-5).
        if value and value != "oai_dc":
            raise ValueError("atom sources are read in oai_dc only")
        return "oai_dc"
    if kind == "collectiveaccess":
        # The public access codes, ``1`` by default; another code is a
        # widening the operator acknowledges (I-32, I-45).
        return format_access_codes(parse_access_codes(value or "1"))
    if kind in {"lido_file", "ead_file", "dc_xml_file", "omeka_s"}:
        if value:
            raise ValueError(f"{kind} sources take no metadata_prefix")
        return None
    raise ValueError(f"unknown import kind {kind!r}")


def parse_access_codes(raw: str) -> tuple[int, ...]:
    """``"1, 2"`` → ``(1, 2)``: the public access codes of a CollectiveAccess source.

    ``0`` is CollectiveAccess's « not accessible to public »: never a
    public code, refused like any other non-positive value.
    """
    codes: set[int] = set()
    for part in raw.split(","):
        text = part.strip()
        if not (text.isascii() and text.isdigit()) or len(text) > 4 or int(text) < 1:
            raise ValueError(
                "access codes are positive integers separated by commas (1 by default; "
                "0 is CollectiveAccess's 'not accessible to public')"
            )
        codes.add(int(text))
    return tuple(sorted(codes))


def format_access_codes(codes: tuple[int, ...]) -> str:
    return ",".join(str(c) for c in codes)


def _marc_flavor(source: Any) -> str:
    raw = (source.metadata_prefix or "").strip().lower()
    if raw in SUPPORTED_MARC_FLAVORS:
        return raw
    return "marc21"
