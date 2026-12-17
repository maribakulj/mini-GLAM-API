"""Minimal OAI-PMH 2.0 client + Dublin Core mapper (Sprint 22).

OAI-PMH is just HTTP GET with XML replies, so we avoid pulling a
third-party client (sickle drags ``requests``; lxml adds a big C
dep). The stdlib ``xml.etree.ElementTree`` is enough — we only
need ``Identify`` and ``ListRecords``, both well-specified verbs.

This module provides ``Identify`` and the per-record Dublin Core
parser plus the envelope helpers (bounded fetch, safe XML parse, OAI
error detection). The page-by-page ``ListRecords`` harvest that fills
Silene's own store lives in :mod:`app.sync.harvest`, which reuses them.

Dublin Core mapping targets the public Silene record shape:

    dc:identifier  →  id  (first non-empty)
    dc:type        →  type (fallback "record")
    dc:title       →  title (first non-empty)
    dc:description →  description (concatenated)
    dc:creator     →  creators (list)
    dc:date        →  date (first non-empty)
    dc:subject     →  subject (list)
    dc:language    →  language
    dc:publisher   →  publisher
    dc:rights      →  rights
    dc:identifier  →  iiif_manifest (heuristic: contains /iiif/ or /manifest)

Deleted records (oai:header[@status='deleted']) yield no document;
:mod:`app.sync.harvest` turns them into deletions.
"""

from __future__ import annotations

# Parser/type split: ``fromstring`` comes from ``defusedxml`` (blocks
# billion-laughs, quadratic-blowup and external-entity / XXE attacks),
# while the ``Element`` / ``ParseError`` types still come from stdlib
# because defusedxml re-exports only the parser entry points. OAI-PMH
# endpoints are admin-configured but can be untrusted or compromised
# third parties, so we treat their payloads as hostile by default.
import xml.etree.ElementTree as ET
from collections.abc import Callable
from typing import Any

import httpx
from defusedxml.ElementTree import fromstring as _safe_fromstring

from app.errors import AppError
from app.network.egress import AddressScope, Perimeter, source_client

RecordParser = Callable[
    [ET.Element, "ET.Element | None"],
    "dict[str, Any] | list[dict[str, Any]] | None",
]


_NS = {
    "oai": "http://www.openarchives.org/OAI/2.0/",
    "dc": "http://purl.org/dc/elements/1.1/",
    "oai_dc": "http://www.openarchives.org/OAI/2.0/oai_dc/",
}


# Response size cap (audit 2026-12, P3.9). An OAI endpoint is a third
# party: a hostile or broken one must not stream an unbounded body.
MAX_RESPONSE_BYTES = 32 * 1024 * 1024


def _fetch(
    client: httpx.Client,
    url: str,
    params: dict[str, str],
    *,
    max_bytes: int,
    context: str,
) -> bytes:
    """GET ``url`` and return its body, refusing anything over ``max_bytes``."""
    try:
        with client.stream("GET", url, params=params) as resp:
            resp.raise_for_status()
            declared = resp.headers.get("content-length")
            if declared and declared.isdigit() and int(declared) > max_bytes:
                raise _too_large(max_bytes)
            chunks: list[bytes] = []
            size = 0
            for chunk in resp.iter_bytes():
                size += len(chunk)
                if size > max_bytes:
                    raise _too_large(max_bytes)
                chunks.append(chunk)
            return b"".join(chunks)
    except httpx.HTTPError as exc:
        raise AppError(
            "backend_unavailable",
            f"{context}: {exc}",
            {"scope": "oaipmh", "url": url},
            status_code=502,
        ) from exc


def _too_large(max_bytes: int) -> AppError:
    return AppError(
        "backend_unavailable",
        f"OAI-PMH response exceeds {max_bytes} bytes; aborting.",
        {"scope": "oaipmh", "max_bytes": max_bytes},
        status_code=502,
    )


def _text(el: ET.Element | None) -> str:
    return (el.text or "").strip() if el is not None else ""


def _all_texts(parent: ET.Element, tag: str) -> list[str]:
    return [
        (child.text or "").strip()
        for child in parent.findall(tag, _NS)
        if child.text and child.text.strip()
    ]


def _looks_like_iiif_manifest(value: str) -> bool:
    lower = value.lower()
    return "/iiif/" in lower or lower.endswith("/manifest") or "manifest.json" in lower


def dc_fields(dc_root: ET.Element) -> dict[str, Any]:
    """The Silene fields of one Dublin Core element (``oai_dc:dc``, ``srw_dc:dc``...).

    Shared by the OAI-PMH harvest and the SRU client (lot L5-a): the
    same Dublin Core gives the same document whatever protocol carried
    it. ``type`` is ``"record"`` when the element names none.
    """
    doc: dict[str, Any] = {}
    identifiers = _all_texts(dc_root, "dc:identifier")
    titles = _all_texts(dc_root, "dc:title")
    descriptions = _all_texts(dc_root, "dc:description")
    creators = _all_texts(dc_root, "dc:creator")
    subjects = _all_texts(dc_root, "dc:subject")
    dates = _all_texts(dc_root, "dc:date")
    types = _all_texts(dc_root, "dc:type")
    languages = _all_texts(dc_root, "dc:language")
    publishers = _all_texts(dc_root, "dc:publisher")
    rights = _all_texts(dc_root, "dc:rights")

    if identifiers:
        doc["id"] = identifiers[0]
        # Extra identifiers kept verbatim for consumers that
        # want the raw list (e.g. DOIs + URLs).
        if len(identifiers) > 1:
            doc["identifiers"] = identifiers
        # Heuristic for IIIF manifest URL.
        for cand in identifiers:
            if _looks_like_iiif_manifest(cand):
                doc["iiif_manifest"] = cand
                break
    if titles:
        doc["title"] = titles[0]
    if descriptions:
        doc["description"] = "\n\n".join(descriptions)
    if creators:
        doc["creators"] = creators
    if subjects:
        doc["subject"] = subjects
    if dates:
        doc["date"] = dates[0]
    if types:
        doc["type"] = types[0]
    else:
        doc["type"] = "record"
    if languages:
        doc["language"] = languages[0]
    if publishers:
        doc["publisher"] = publishers[0]
    if rights:
        doc["rights"] = rights[0]
    return doc


def dc_record_to_doc(header: ET.Element, metadata: ET.Element | None) -> dict[str, Any] | None:
    """Turn one OAI-PMH ``<record>`` into a backend document.

    Returns ``None`` for deleted records or records without any
    identifier (malformed upstream). The returned ``dict`` is the raw
    document :mod:`app.sync` projects into Silene's store — no public
    ``Record`` validation here; the mapping layer handles it.
    """
    status = header.get("status", "").strip()
    if status == "deleted":
        return None

    header_identifier = _text(header.find("oai:identifier", _NS))

    doc: dict[str, Any] = {}
    if metadata is not None:
        # ``Element.__bool__`` is "has children", not "was found".
        dc_root = metadata.find("oai_dc:dc", _NS)
        if dc_root is None:
            dc_root = metadata.find("dc", _NS)
        if dc_root is None:
            # Payloads sometimes wrap Dublin Core under a different
            # prefix; take the first child with dc: children.
            for child in metadata:
                if any(c.tag.startswith("{" + _NS["dc"]) for c in child):
                    dc_root = child
                    break
        if dc_root is not None:
            doc.update(dc_fields(dc_root))

    # Fall back to the OAI header identifier when no dc:identifier
    # was present — at least we have something stable to key on.
    if "id" not in doc and header_identifier:
        doc["id"] = header_identifier
    if "type" not in doc:
        doc["type"] = "record"

    if "id" not in doc:
        return None  # unusable, skip
    return doc


def _parse_response(xml_body: bytes) -> ET.Element:
    # defusedxml raises ``EntitiesForbidden``/``EntityBomb`` (subclass of
    # ``ValueError``) on XML bombs, and ``ET.ParseError`` on malformed
    # XML. We surface both as a single 502 so the caller doesn't need
    # to know which hostile shape the upstream was sending.
    try:
        return _safe_fromstring(xml_body)
    except (ET.ParseError, ValueError) as exc:
        raise AppError(
            "backend_unavailable",
            f"OAI-PMH response is not valid XML: {exc}",
            {"scope": "oaipmh"},
            status_code=502,
        ) from exc


def _detect_oaipmh_error(root: ET.Element) -> None:
    error = root.find("oai:error", _NS)
    if error is not None:
        code = (error.get("code") or "error").strip()
        raise AppError(
            "backend_unavailable",
            f"OAI-PMH server returned an error: {code} — {(error.text or '').strip()}",
            {"scope": "oaipmh", "oai_error": code},
            status_code=502,
        )


def identify(
    url: str,
    *,
    client: httpx.Client | None = None,
    timeout: float = 10.0,
    address_scope: AddressScope = "auto",
) -> dict[str, str]:
    """Call ``?verb=Identify`` and return a summary dict.

    Used by the UI to show *"we reached repo X, last update Y"*
    before the operator commits an import. Raises
    ``AppError("backend_unavailable", …)`` on HTTP / XML / OAI-level
    failure so the caller can display a single clean error.
    """
    close_after = False
    if client is None:
        # ``follow_redirects=False`` blocks SSRF via OAI-PMH redirects to
        # internal addresses (matches the Elasticsearch adapter's policy).
        # Operators whose endpoint relies on redirects must resolve the
        # final URL in their source config.
        client = source_client(perimeter=Perimeter.of(url, address_scope), timeout=timeout)
        close_after = True
    try:
        body = _fetch(
            client,
            url,
            {"verb": "Identify"},
            max_bytes=MAX_RESPONSE_BYTES,
            context="Could not reach OAI-PMH endpoint",
        )
        root = _parse_response(body)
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
            "repository_name": _text(info.find("oai:repositoryName", _NS)),
            "base_url": _text(info.find("oai:baseURL", _NS)),
            "protocol_version": _text(info.find("oai:protocolVersion", _NS)),
            "earliest_datestamp": _text(info.find("oai:earliestDatestamp", _NS)),
            "granularity": _text(info.find("oai:granularity", _NS)),
        }
    finally:
        if close_after:
            client.close()
