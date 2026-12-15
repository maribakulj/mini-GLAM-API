"""A stand-in Omeka S on a real socket, for the uvicorn server to read (L6-a).

The browser tests cannot patch the server's HTTP client the way the
in-process tests do (``tests/security/test_v1_l4_wizard.py``): the
application runs in its own process. This serves the anonymous REST API
of an installation under ``/omeka`` the same way: pages by
``page``/``per_page`` in id order, ``Omeka-S-Total-Results`` and
``Omeka-S-Version`` headers, ``404`` elsewhere.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, ClassVar
from urllib.parse import parse_qs, urlsplit

VERSION = "4.2.1"


def _literal(text: str) -> dict[str, Any]:
    return {"type": "literal", "property_id": 1, "@value": text, "is_public": True}


def _item(base: str, oid: int, title: str, creator: str, description: str) -> dict[str, Any]:
    return {
        "@context": f"{base}/api-context",
        "@id": f"{base}/api/items/{oid}",
        "@type": "o:Item",
        "o:id": oid,
        "o:is_public": True,
        "o:title": title,
        "o:item_set": [],
        "o:media": [],
        "o:created": {"@value": "2026-01-01T00:00:00+00:00", "@type": "xsd:dateTime"},
        "o:modified": {"@value": "2026-01-02T00:00:00+00:00", "@type": "xsd:dateTime"},
        "dcterms:title": [_literal(title)],
        "dcterms:creator": [_literal(creator)],
        "dcterms:description": [_literal(description)],
        "dcterms:date": [_literal("1850")],
    }


class _Handler(BaseHTTPRequestHandler):
    items: ClassVar[list[dict[str, Any]]] = []  # set per server

    def log_message(self, *_: Any) -> None:
        return

    def do_GET(self) -> None:
        parts = urlsplit(self.path)
        if not parts.path.startswith("/omeka/api/"):
            self._send(404, b"Not found", "text/plain")
            return
        name = parts.path.removeprefix("/omeka/api/")
        pools = {"items": self.items, "item_sets": [], "resource_classes": []}
        if name not in pools:
            self._send(404, json.dumps({"errors": {"error": "Not found"}}).encode())
            return
        params = {k: v[0] for k, v in parse_qs(parts.query).items()}
        per_page = int(params.get("per_page", "25"))
        start = (int(params.get("page", "1")) - 1) * per_page
        pool = pools[name]
        body = json.dumps(pool[start : start + per_page]).encode()
        self._send(200, body, total=len(pool))

    def _send(
        self, status: int, body: bytes, kind: str = "application/json", total: int | None = None
    ) -> None:
        self.send_response(status)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(body)))
        if total is not None:
            self.send_header("Omeka-S-Total-Results", str(total))
            self.send_header("Omeka-S-Version", VERSION)
        self.end_headers()
        self.wfile.write(body)


@contextmanager
def fake_omeka() -> Iterator[str]:
    """Serve a small Omeka S collection; yield its installation address."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    base = f"http://127.0.0.1:{server.server_address[1]}/omeka"

    class Handler(_Handler):
        items: ClassVar[list[dict[str, Any]]] = [
            _item(base, 1, "Vue du port", "Nadar", "Une vue du port de Marseille"),
            _item(base, 2, "Carte marine", "Anonyme", "Une carte du littoral"),
            _item(base, 3, "Portrait", "Nadar", "Un portrait d'atelier"),
        ]

    server.RequestHandlerClass = Handler
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield base
    finally:
        server.shutdown()
        server.server_close()
