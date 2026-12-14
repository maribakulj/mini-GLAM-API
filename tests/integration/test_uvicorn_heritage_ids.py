"""Heritage identifiers through a real uvicorn process (phase 2, R2.18).

Raw HTTP request lines reach ``uvicorn app.main:app``; a minimal
Elasticsearch stand-in records the exact path the adapter sends. Each
identifier must come back unchanged. The backend first sees it whole in
a ``term`` query body (review, finding 4), then, for records whose id
lives only in ``_id``, as one fully-encoded ``_doc`` segment: no
traversal, no smuggled query, no other endpoint.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, ClassVar
from urllib.parse import quote, unquote

import pytest

from app.adapters.elasticsearch.adapter import encode_path_segment
from app.config.models import AppConfig
from tests._uvicorn import raw_get, running_app

HERITAGE_IDS = [
    "ark:/12148/bpt6k1234567x",
    "hdl:10.1000/182",
    "100% coton",
    "café ñ — 東京",
    "..",
    "../../_search",
    "a?b=c#d",
    "x%2F..%2F_search",
]
# Identifiers held only in ``_id``: reached through ``GET _doc``.
ID_ONLY = {"..", "../../_search", "x%2F..%2F_search"}


class _FakeElasticsearch(BaseHTTPRequestHandler):
    docs: ClassVar[dict[str, dict[str, Any]]] = {}  # keyed by ``_id``
    seen: ClassVar[list[str]] = []

    def log_message(self, *_: Any) -> None:
        return

    def _send(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        self.seen.append(self.path)
        if self.path == "/":
            self._send(200, {"version": {"number": "8.15.3"}})
            return
        prefix = "/records/_doc/"
        segment = self.path[len(prefix) :] if self.path.startswith(prefix) else None
        if segment is None or "/" in segment or "?" in segment:
            self._send(400, {"error": f"unexpected path {self.path}"})
            return
        record_id = unquote(segment)
        if record_id in self.docs:
            self._send(200, {"_id": record_id, "found": True, "_source": self.docs[record_id]})
        else:
            self._send(404, {"_id": record_id, "found": False})

    def do_POST(self) -> None:
        if self.path != "/records/_search":
            self.seen.append(self.path)
            self._send(400, {"error": f"unexpected path {self.path}"})
            return
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        wanted = body["query"]["term"]["id"]
        self.seen.append(f"term:{wanted}")
        hits = [
            {"_id": key, "_source": doc}
            for key, doc in self.docs.items()
            if doc.get("id") == wanted
        ]
        self._send(200, {"hits": {"hits": hits}})


@pytest.fixture(scope="module")
def fake_es() -> Iterator[type[_FakeElasticsearch]]:
    handler = type(
        "Handler",
        (_FakeElasticsearch,),
        {
            # Business ids under generated ``_id``s, except the ``_id``-only ones.
            "docs": {
                (i if i in ID_ONLY else f"auto-{n}"): (
                    {"type": "object", "title": f"T {i}"}
                    if i in ID_ONLY
                    else {"id": i, "type": "object", "title": f"T {i}"}
                )
                for n, i in enumerate(HERITAGE_IDS)
            },
            "seen": [],
        },
    )
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    handler.url = f"http://127.0.0.1:{server.server_address[1]}"  # type: ignore[attr-defined]
    try:
        yield handler
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture(scope="module")
def app_port(fake_es: Any, tmp_path_factory: pytest.TempPathFactory) -> Iterator[int]:
    config = AppConfig.model_validate(
        {
            "backend": {"url": fake_es.url, "index": "records", "max_retries": 0},
            "auth": {"public_mode": "anonymous_allowed"},
        }
    )
    with running_app(config, tmp_path_factory.mktemp("home")) as port:
        yield port


@pytest.fixture(autouse=True)
def _fresh_log(fake_es: Any) -> None:
    fake_es.seen.clear()


def _backend_lookups(fake_es: Any) -> list[str]:
    return [p for p in fake_es.seen if p != "/"]


def _expected_lookups(record_id: str) -> list[str]:
    term = [f"term:{record_id}"]
    return term + (
        ["/records/_doc/" + encode_path_segment(record_id)] if record_id in ID_ONLY else []
    )


@pytest.mark.parametrize("record_id", HERITAGE_IDS)
def test_r2_18_encoded_identifier_round_trips(app_port: int, fake_es: Any, record_id: str) -> None:
    # Dots are encoded too, or a client could collapse a ``..`` segment.
    raw_path = "/v1/records/" + quote(record_id, safe="").replace(".", "%2E")
    status, body = raw_get(app_port, raw_path)
    assert status == 200, body
    assert body["id"] == record_id
    assert _backend_lookups(fake_es) == _expected_lookups(record_id)


@pytest.mark.parametrize("record_id", ["ark:/12148/bpt6k1234567x", "hdl:10.1000/182"])
def test_r2_18_literal_slashes_are_part_of_the_identifier(
    app_port: int, fake_es: Any, record_id: str
) -> None:
    status, body = raw_get(app_port, "/v1/records/" + record_id)
    assert status == 200, body
    assert body["id"] == record_id
    assert _backend_lookups(fake_es) == _expected_lookups(record_id)


def test_r2_18_raw_dot_segments_never_escape_the_index(app_port: int, fake_es: Any) -> None:
    # uvicorn does not normalise the request target: the whole tail,
    # dots included, is the identifier, and it is sent as one segment.
    status, body = raw_get(app_port, "/v1/records/../../_search")
    assert status == 200, body
    assert body["id"] == "../../_search"
    assert _backend_lookups(fake_es) == [
        "term:../../_search",
        "/records/_doc/%2E%2E%2F%2E%2E%2F_search",
    ]
    for path in _backend_lookups(fake_es)[1:]:
        assert path.startswith("/records/_doc/")
        assert "/" not in path[len("/records/_doc/") :]
        assert "." not in path[len("/records/_doc/") :]


def test_r2_18_control_characters_are_refused_before_the_backend(
    app_port: int, fake_es: Any
) -> None:
    status, body = raw_get(app_port, "/v1/records/a%0Ab")
    assert status == 400, body
    assert _backend_lookups(fake_es) == []


def test_r2_18_unknown_identifier_is_404(app_port: int, fake_es: Any) -> None:
    status, body = raw_get(app_port, "/v1/records/" + quote("ark:/99999/nope", safe=""))
    assert status == 404, body


def test_review_4_record_is_found_under_its_published_id(app_port: int, fake_es: Any) -> None:
    """Search publishes ``id``, not the generated ``_id``: lookups must agree."""
    status, body = raw_get(app_port, "/v1/records/" + quote("hdl:10.1000/182", safe=""))
    assert status == 200 and body["id"] == "hdl:10.1000/182"
    status, _ = raw_get(app_port, "/v1/records/auto-1")  # its ``_id`` is not an identifier
    assert status == 404
