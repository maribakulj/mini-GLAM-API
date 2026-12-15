"""Sources replayed from recorded answers, for the assistant's tests (lot L6-f).

* :class:`RecordedOmeka`: the public items, item sets and resource classes
  recorded from Omeka S 4.2.1 (or 4.1.1) with the synthetic dataset
  ``silene-synthetic-v1`` (``tests/fixtures/omeka_s``), served the way the
  anonymous REST API serves them: pages by ``page``/``per_page`` in id
  order, ``item_set_id`` and ``id[]`` filters, ``Omeka-S-Total-Results``
  and ``Omeka-S-Version``. The base address the bodies hold is rewritten
  to the one served.
* :class:`RecordedOai`: an OAI-PMH repository answering from
  ``tests/fixtures/oai_pmh``: ``Identify``, two sets, ``ListRecords`` in
  two pages (a resumption token), one record ``deleted``, and per set.

Each answers ``(method, path, query)`` with ``(status, headers, body)``:
the in-process tests mount it on an ``httpx.MockTransport``, the browser
tests on a real socket (:func:`serve`). Nothing here qualifies a
profile (decision D-5).
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import parse_qsl, urlsplit

import httpx

FIXTURES = Path(__file__).resolve().parent / "fixtures"
Answer = tuple[int, dict[str, str], bytes]


class Replayed(Protocol):
    requests: list[str]

    def answer(self, method: str, path: str, query: list[tuple[str, str]]) -> Answer: ...


def mock_client(source: Replayed) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        query = parse_qsl(request.url.query.decode("ascii"), keep_blank_values=True)
        status, headers, body = source.answer(request.method, request.url.path, query)
        return httpx.Response(status, headers=headers, content=body)

    return httpx.Client(transport=httpx.MockTransport(handler))


# ---------------------------------------------------------------------------
# Omeka S
# ---------------------------------------------------------------------------


def _is_item(body: Any) -> bool:
    kinds = body.get("@type") if isinstance(body, dict) else None
    kinds = kinds if isinstance(kinds, list) else [kinds]
    return isinstance(body, dict) and isinstance(body.get("o:id"), int) and "o:Item" in kinds


class RecordedOmeka:
    """The recorded public resources of an Omeka S installation at ``base``."""

    def __init__(self, base: str, version: str = "4.2.1") -> None:
        folder = FIXTURES / "omeka_s" / version
        recorded_base = json.loads((folder / "manifest.json").read_text("utf-8"))["base_url"]
        self.version = version
        self.prefix = urlsplit(base).path.rstrip("/")
        self.requests: list[str] = []
        self.unreachable = False
        items: dict[int, dict[str, Any]] = {}
        item_sets: list[dict[str, Any]] = []
        classes: list[dict[str, Any]] = []
        for path in sorted(folder.glob("*.json")):
            if path.name == "manifest.json":
                continue
            text = path.read_text("utf-8").replace(recorded_base, base)
            data = json.loads(text)
            if data.get("status") != 200 or "body" not in data:
                continue
            body = data["body"]
            if path.name == "item_sets.json":
                item_sets = list(body)
            elif path.name.startswith("resource_classes"):
                classes = list(body)
            for resource in body if isinstance(body, list) else [body]:
                if _is_item(resource):
                    items[resource["o:id"]] = resource
        self.items = items
        self.pools: dict[str, list[dict[str, Any]]] = {
            "item_sets": item_sets,
            "resource_classes": classes,
        }

    def set_ids(self, oid: int) -> list[int]:
        return [s["o:id"] for s in self.items[oid].get("o:item_set") or []]

    def move(self, oid: int, *set_ids: int) -> None:
        """Put item ``oid`` in the item sets ``set_ids`` (and no other)."""
        base = self.items[oid]["@id"].rsplit("/items/", 1)[0]
        self.items[oid]["o:item_set"] = [
            {"@id": f"{base}/item_sets/{s}", "o:id": s} for s in set_ids
        ]

    def answer(self, method: str, path: str, query: list[tuple[str, str]]) -> Answer:
        self.requests.append(f"{method} {path}?{'&'.join(f'{k}={v}' for k, v in query)}")
        if self.unreachable:
            raise httpx.ConnectError("unreachable")
        if method != "GET" or not path.startswith(f"{self.prefix}/api/"):
            return 404, {"content-type": "text/plain"}, b"Not found"
        name = path.removeprefix(f"{self.prefix}/api/")
        if name == "items":
            pool = sorted(self.items.values(), key=lambda r: r["o:id"])
        elif name in self.pools:
            pool = sorted(self.pools[name], key=lambda r: r["o:id"])
        else:
            return 404, {"content-type": "application/json"}, b'{"errors":{"error":"Not found"}}'
        params = dict(query)
        ids = {int(v) for k, v in query if k == "id[]"}
        if ids:
            pool = [r for r in pool if r["o:id"] in ids]
        if "item_set_id" in params:
            wanted = int(params["item_set_id"])
            pool = [r for r in pool if wanted in [s["o:id"] for s in r.get("o:item_set") or []]]
        per_page = int(params.get("per_page", "25"))
        start = (int(params.get("page", "1")) - 1) * per_page
        headers = {
            "content-type": "application/json",
            "Omeka-S-Total-Results": str(len(pool)),
            "Omeka-S-Version": self.version,
        }
        return 200, headers, json.dumps(pool[start : start + per_page]).encode("utf-8")

    def client(self, *_args: Any, **_kwargs: Any) -> httpx.Client:
        return mock_client(self)


# ---------------------------------------------------------------------------
# OAI-PMH
# ---------------------------------------------------------------------------


class RecordedOai:
    """An OAI-PMH repository at ``path`` answering from ``tests/fixtures/oai_pmh``."""

    def __init__(self, path: str = "/oai") -> None:
        self.path = path
        self.folder = FIXTURES / "oai_pmh"
        self.requests: list[str] = []
        self.unreachable = False

    def _file(self, name: str) -> bytes:
        return (self.folder / name).read_bytes()

    def answer(self, method: str, path: str, query: list[tuple[str, str]]) -> Answer:
        self.requests.append(f"{method} {path}?{'&'.join(f'{k}={v}' for k, v in query)}")
        if self.unreachable:
            raise httpx.ConnectError("unreachable")
        if method != "GET" or path.rstrip("/") != self.path:
            return 404, {"content-type": "text/plain"}, b"Not found"
        params = dict(query)
        verb = params.get("verb")
        headers = {"content-type": "text/xml; charset=utf-8"}
        if verb == "Identify":
            return 200, headers, self._file("identify.xml")
        if verb == "ListSets":
            return 200, headers, self._file("listsets.xml")
        if verb == "ListMetadataFormats":
            return 200, headers, self._file("listmetadataformats.xml")
        if verb == "ListRecords":
            token = params.get("resumptionToken")
            if token == "page-2":
                return 200, headers, self._file("listrecords_2.xml")
            if token is not None:
                return 200, headers, self._file("error_badresumptiontoken.xml")
            if params.get("metadataPrefix") != "oai_dc":
                return 200, headers, self._file("error_cannotdisseminateformat.xml")
            spec = params.get("set")
            if spec is None:
                return 200, headers, self._file("listrecords_1.xml")
            name = f"listrecords_set_{spec}.xml"
            if (self.folder / name).is_file():
                return 200, headers, self._file(name)
            return 200, headers, self._file("error_norecordsmatch.xml")
        return 200, headers, self._file("error_badverb.xml")

    def client(self, *_args: Any, **_kwargs: Any) -> httpx.Client:
        return mock_client(self)


# ---------------------------------------------------------------------------
# On a real socket (the browser tests)
# ---------------------------------------------------------------------------


@contextmanager
def serve(make: Any) -> Iterator[tuple[str, Replayed]]:
    """Serve ``make(origin)`` on 127.0.0.1; yield its origin and the source."""
    holder: dict[str, Replayed] = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_: Any) -> None:
            return

        def do_GET(self) -> None:
            parts = urlsplit(self.path)
            query = parse_qsl(parts.query, keep_blank_values=True)
            status, headers, body = holder["source"].answer("GET", parts.path, query)
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    origin = f"http://127.0.0.1:{server.server_address[1]}"
    holder["source"] = make(origin)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield origin, holder["source"]
    finally:
        server.shutdown()
        server.server_close()
