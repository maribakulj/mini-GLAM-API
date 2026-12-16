"""Every public surface of Silene, crawled exhaustively (TST-07, TST-21).

Shared by the qualification suites that publish a synchronised source
from Silene's own store (``backend.type: mirror``) and look for canaries
in what it serves: the JSON API (search in every format, sorts, facets
and each facet value, records in JSON and JSON-LD, the manifest
redirect, suggestions) and the outbound OAI-PMH provider (every list,
each set, each record). Every response, headers included, is kept for
the canary check (:func:`leaks`).

The configuration under test must allow anonymous ``search``, ``csv``
and ``oai``, approve the facets it names, and enable ``oai`` with
``repository_identifier``.
"""

from __future__ import annotations

import contextlib
import math
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, unquote

import anyio.from_thread
import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

CANARY_PREFIX = "SILENECANARY"
OAI = "{http://www.openarchives.org/OAI/2.0/}"


@contextlib.contextmanager
def one_loop_client(app: FastAPI) -> Iterator[TestClient]:
    """A test client that keeps one event loop for all its requests.

    Without it, each request starts its own loop and worker threads, and
    each new thread opens its own read connection to the store: a crawl
    of thousands of requests runs out of file descriptors. The app's
    lifespan is not run, as for a client used outside a ``with``.
    """
    client = TestClient(app)
    with anyio.from_thread.start_blocking_portal(**client.async_backend) as portal:
        client.portal = portal
        try:
            yield client
        finally:
            client.portal = None


def record_path(rid: str, route: str = "records") -> str:
    """A record's public path, for the test client.

    Starlette's test client decodes a path once more than a server does
    (it unquotes the already decoded path), so the identifier is quoted
    twice here; a real client quotes it once.
    """
    return f"/v1/{route}/" + quote(quote(rid, safe=":/"), safe=":/")


@dataclass
class Crawl:
    client: TestClient
    page_size: int
    facets: tuple[str, ...]
    repository: str
    bodies: list[tuple[str, str]] = field(default_factory=list)
    search_ids: list[str] = field(default_factory=list)
    records: dict[str, dict[str, Any]] = field(default_factory=dict)
    oai_headers: dict[str, str | None] = field(default_factory=dict)
    oai_pages: int = 0
    suggestions: int = 0
    facet_buckets: dict[str, int] = field(default_factory=dict)

    def get(
        self,
        path: str,
        params: dict[str, Any] | list[tuple[str, str]] | None = None,
        headers: dict[str, str] | None = None,
        expect: tuple[int, ...] = (200,),
    ) -> httpx.Response:
        resp = self.client.get(path, params=params, headers=headers)
        url = str(resp.request.url)
        shown = "\n".join(f"{k}: {v}" for k, v in resp.headers.items()) + "\n" + resp.text
        # A probe for a canary may be echoed back (``q`` of /v1/suggest):
        # what the caller sent is not a leak, anything else is.
        pairs = params.items() if isinstance(params, dict) else params or []
        for _name, value in pairs:
            if CANARY_PREFIX.lower() in str(value).lower():
                shown = re.sub(re.escape(str(value)), "", shown, flags=re.IGNORECASE)
        self.bodies.append((url, shown))
        assert resp.status_code in expect, (url, resp.status_code, resp.text[:500])
        return resp

    # -- JSON API ------------------------------------------------------------

    def search_all(self, extra: list[tuple[str, str]], fmt: str = "json") -> list[str]:
        """Every page of a search; the ids listed (JSON)."""
        ids: list[str] = []
        page, pages = 1, 1
        while page <= pages:
            params = [("page", str(page)), ("page_size", str(self.page_size)), *extra]
            if fmt != "json":
                params.append(("format", fmt))
            resp = self.get("/v1/search", params)
            if fmt == "csv":
                # No total in a CSV: as many pages as the JSON listing had.
                pages = max(1, math.ceil(len(self.search_ids) / self.page_size))
            else:
                body = resp.json()
                pages = max(1, math.ceil(int(body["total"]) / self.page_size))
                if fmt == "json":
                    ids.extend(str(r["id"]) for r in body["results"])
            page += 1
        return ids

    def api(self, suggest_extra: Iterable[str] = ()) -> None:
        for path in ("/v1/livez", "/v1/readyz", "/v1/collections", "/v1/schema"):
            self.get(path)
        self.get("/v1/auth/whoami")
        facets = [("facet", f) for f in self.facets]
        self.search_ids = self.search_all(facets)
        self.search_all(facets, fmt="jsonld")
        self.search_all([], fmt="csv")
        for sort in ("title_asc", "title_desc"):
            self.search_all([("sort", sort)])
        buckets = self.get("/v1/facets", facets).json()["facets"] if facets else {}
        for name in self.facets:
            self.facet_buckets[name] = len(buckets.get(name, {}))
            for value in buckets.get(name, {}):
                self.search_all([(name, str(value))])
        for rid in self.search_ids:
            self.records[rid] = self.get(record_path(rid)).json()
            self.get(record_path(rid), headers={"Accept": "application/ld+json"})
            # No IIIF link was harvested: the redirect has nowhere to go.
            self.get(record_path(rid, "manifest"), expect=(404,))
        self.suggest_all(suggest_extra)

    def suggest_all(self, extra: Iterable[str]) -> None:
        prefixes: set[str] = set(extra)
        for record in self.records.values():
            for word in str(record.get("title") or "").split():
                word = word.lower()
                for n in range(1, min(4, len(word)) + 1):
                    prefixes.add(word[:n])
                prefixes.add(word)
        for prefix in sorted(prefixes):
            found = self.get("/v1/suggest", {"q": prefix, "limit": "25"}).json()
            self.suggestions += len(found["suggestions"])

    # -- OAI-PMH -------------------------------------------------------------

    def local_id(self, identifier: str) -> str:
        prefix = f"oai:{self.repository}:"
        assert identifier.startswith(prefix), identifier
        return unquote(identifier[len(prefix) :])

    def oai(self, params: dict[str, str]) -> ET.Element:
        resp = self.get("/v1/oai", params)
        return ET.fromstring(resp.text)

    def oai_list(self, verb: str, params: dict[str, str]) -> list[tuple[str, str | None]]:
        """Every page of a list, following resumption tokens."""
        found: list[tuple[str, str | None]] = []
        root = self.oai({"verb": verb, **params})
        pages = 0
        while True:
            pages += 1
            self.oai_pages += 1
            assert pages < 1000, "endless resumption"
            error = root.find(f"{OAI}error")
            if error is not None:
                assert error.get("code") == "noRecordsMatch", error.get("code")
                return found
            listing = root.find(f"{OAI}{verb}")
            assert listing is not None
            for header in listing.iter(f"{OAI}header"):
                identifier = header.findtext(f"{OAI}identifier") or ""
                found.append((identifier, header.get("status")))
            token = listing.find(f"{OAI}resumptionToken")
            if token is None or not (token.text or "").strip():
                return found
            root = self.oai({"verb": verb, "resumptionToken": (token.text or "").strip()})

    def oai_all(self) -> None:
        self.oai({"verb": "Identify"})
        sets = self.oai({"verb": "ListSets"})
        specs = [s.findtext(f"{OAI}setSpec") or "" for s in sets.iter(f"{OAI}set")]
        prefixes = [
            p.findtext(f"{OAI}metadataPrefix") or ""
            for p in self.oai({"verb": "ListMetadataFormats"}).iter(f"{OAI}metadataFormat")
        ]
        assert prefixes == ["oai_dc"]
        listed = self.oai_list("ListRecords", {"metadataPrefix": "oai_dc"})
        identifiers = self.oai_list("ListIdentifiers", {"metadataPrefix": "oai_dc"})
        assert sorted(listed, key=str) == sorted(identifiers, key=str)
        for spec in specs:
            self.oai_list("ListRecords", {"metadataPrefix": "oai_dc", "set": spec})
            self.oai_list("ListIdentifiers", {"metadataPrefix": "oai_dc", "set": spec})
        for identifier, status in identifiers:
            local = self.local_id(identifier)
            assert local not in self.oai_headers, f"{identifier} listed twice"
            self.oai_headers[local] = status
            root = self.oai(
                {"verb": "GetRecord", "metadataPrefix": "oai_dc", "identifier": identifier}
            )
            got = root.find(f"{OAI}GetRecord/{OAI}record/{OAI}header")
            assert got is not None and got.get("status") == status
        if identifiers:
            self.oai({"verb": "ListMetadataFormats", "identifier": identifiers[0][0]})

    def everything(self, suggest_extra: Iterable[str] = ()) -> Crawl:
        self.api(suggest_extra)
        self.oai_all()
        return self


def leaks(tokens: dict[str, str], texts: list[tuple[str, str]]) -> list[str]:
    """Each canary ``token -> label`` found in ``texts``, and any other ``SILENECANARY``."""
    found = []
    for where, text in texts:
        lowered = text.lower()
        hits = [t for t in tokens if t.lower() in lowered]
        found.extend(f"{tokens[t]} ({t}) at {where}" for t in hits)
        if CANARY_PREFIX.lower() in lowered and not hits:
            found.append(f"{CANARY_PREFIX} at {where}")
    return found
