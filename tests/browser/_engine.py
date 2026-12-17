"""A stand-in Elasticsearch on a real socket, for the uvicorn server to read (L6-d).

It answers as Elasticsearch 6.8.23, a version outside every supported
range: checking it measures level C, which brings the expert
acknowledgement onto the dashboard. Every read Silene makes of an index
(search, settings, field capabilities, aliases) is answered for the
index ``records``, empty; nothing is ever written to it.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

INDEX = "records"
VERSION = "6.8.23"


def _answer(path: str, query: dict[str, list[str]]) -> tuple[int, Any]:
    if path in {"", "/"}:
        return 200, {
            "name": "stand-in",
            "cluster_name": "stand-in",
            "version": {"number": VERSION, "build_flavor": "default"},
            "tagline": "You Know, for Search",
        }
    if path == "/_cluster/health":
        return 200, {"status": "green"}
    if not path.startswith(f"/{INDEX}/"):
        return 404, {"error": "no such index", "status": 404}
    action = path.removeprefix(f"/{INDEX}/")
    if action == "_search":
        return 200, {
            "took": 1,
            "timed_out": False,
            "hits": {"total": {"value": 0, "relation": "eq"}, "max_score": None, "hits": []},
        }
    if action.startswith("_settings"):
        settings = {"max_result_window": "10000", "version": {"created": "6082399"}}
        return 200, {INDEX: {"settings": {"index": settings}}}
    if action == "_field_caps":
        names = ",".join(query.get("fields", [""])).split(",")
        entry = {"type": "keyword", "searchable": True, "aggregatable": True}
        return 200, {"indices": [INDEX], "fields": {n: {"keyword": entry} for n in names if n}}
    if action == "_alias":
        return 200, {INDEX: {"aliases": {}}}
    if action == "_mapping":
        return 200, {INDEX: {"mappings": {"properties": {}}}}
    return 404, {"error": "not found", "status": 404}


class _Handler(BaseHTTPRequestHandler):
    # The paths asked, in order (one list per stand-in, see fake_engine).
    seen: list[str]

    def log_message(self, *_: Any) -> None:
        return

    def _reply(self) -> None:
        type(self).seen.append(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        parts = urlsplit(self.path)
        status, body = _answer(parts.path, parse_qs(parts.query))
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        self._reply()

    def do_POST(self) -> None:
        self._reply()

    def do_HEAD(self) -> None:
        self._reply()


@contextmanager
def fake_engine(seen: list[str] | None = None) -> Iterator[str]:
    """``http://127.0.0.1:<port>`` of the stand-in, for as long as it runs.

    ``seen`` receives the path of every request it answers.
    """
    handler = type("Handler", (_Handler,), {"seen": seen if seen is not None else []})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
