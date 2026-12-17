"""An Elasticsearch 8.15 stand-in on a real socket (lots L8-b, L8-l).

It records what the source receives: how many searches, how deep, when
each started and ended, and whether the caller left first. Two kinds of
source:

* ``abandons=True`` (default): like Elasticsearch and OpenSearch, it
  stops working on a search whose HTTP connection closed (task
  cancellation on channel close): a search Silene gave up on (its
  timeout) no longer counts as in flight;
* ``abandons=False``: like a source that keeps working after the caller
  left (Solr may), a search runs its full ``delay`` whatever Silene did
  (decision I-53).

``delay`` and ``status`` are class attributes a test may change while
the server runs (a source that recovers).
"""

from __future__ import annotations

import json
import selectors
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, ClassVar


class Engine(BaseHTTPRequestHandler):
    """One index, ``records``; every search answers alike."""

    delay: ClassVar[float] = 0.0
    abandons: ClassVar[bool] = True
    # The status every search answers (200, or a 4xx / 5xx).
    status: ClassVar[int] = 200
    # A search whose body holds one of these words takes that long instead
    # of ``delay`` (decision I-61: one costly query among cheap ones).
    slow: ClassVar[dict[str, float]] = {}
    url: ClassVar[str] = ""
    lock: ClassVar[threading.Lock]
    searches: ClassVar[list[dict[str, Any]]]

    def log_message(self, *_: Any) -> None:
        return

    def _send(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode()
        try:
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            # Silene gave up first (its timeout): nothing to answer.
            return

    def do_GET(self) -> None:
        if self.path == "/":
            self._send(200, {"version": {"number": "8.15.3"}, "tagline": "You Know, for Search"})
            return
        if self.path == "/_cluster/health":
            self._send(200, {"status": "green"})
            return
        if self.path.startswith("/records/_settings"):
            self._send(200, {"records": {"defaults": {"index": {"max_result_window": "10000"}}}})
            return
        self._send(404, {"error": "not found"})

    def do_POST(self) -> None:
        raw = self.rfile.read(int(self.headers.get("content-length") or 0))
        if self.path != "/records/_search":
            self._send(404, {"error": "not found"})
            return
        body = json.loads(raw or b"{}")
        cls = type(self)
        delay, status = cls.delay, cls.status
        text = raw.decode("utf-8", "replace")
        for word, seconds in cls.slow.items():
            if word in text:
                delay = seconds
        began = time.perf_counter()
        cancelled = False
        try:
            if cls.abandons:
                cancelled = self._caller_left_within(delay)
                if cancelled:
                    return
            else:
                # Works its full time, whoever is still listening.
                time.sleep(delay)
            if status != 200:
                self._send(status, {"error": {"type": "stand-in"}, "status": status})
                return
            hits = [
                {"_id": f"r{n}", "_source": {"id": f"r{n}", "type": "book", "title": f"T {n}"}}
                for n in range(3)
            ]
            self._send(
                200,
                {
                    "took": int(delay * 1000),
                    "timed_out": False,
                    "hits": {"total": {"value": 3, "relation": "eq"}, "hits": hits},
                },
            )
        finally:
            with cls.lock:
                cls.searches.append(
                    {
                        "from": int(body.get("from", 0)),
                        "size": int(body.get("size", 10)),
                        "start": began,
                        "end": time.perf_counter(),
                        "ms": (time.perf_counter() - began) * 1000,
                        "cancelled": cancelled,
                        # Silene's request id (X-Opaque-Id): pairs a search
                        # with the answer Silene gave.
                        "opaque_id": self.headers.get("X-Opaque-Id"),
                    }
                )

    def _caller_left_within(self, seconds: float) -> bool:
        """Wait ``seconds``; true as soon as the caller closes the connection."""
        deadline = time.perf_counter() + seconds
        # A selector, not select(): a worker of the whole suite holds file
        # descriptors past select()'s limit of 1024.
        with selectors.DefaultSelector() as selector:
            selector.register(self.connection, selectors.EVENT_READ)
            while (left := deadline - time.perf_counter()) > 0:
                if selector.select(min(left, 0.01)):
                    try:
                        # Nothing else is sent before the answer: readable is closed.
                        if not self.connection.recv(1, socket.MSG_PEEK):
                            return True
                    except OSError:
                        return True
        return False


@contextmanager
def engine(delay: float, *, abandons: bool = True, status: int = 200) -> Iterator[type[Engine]]:
    handler: type[Engine] = type(
        "StandIn",
        (Engine,),
        {
            "delay": delay,
            "abandons": abandons,
            "status": status,
            "slow": {},
            "lock": threading.Lock(),
            "searches": [],
        },
    )
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    handler.url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield handler
    finally:
        server.shutdown()
        server.server_close()


# Time the stand-in may take to notice that Silene closed a connection.
NOTICE_SECONDS = 0.05


def searches_so_far(source: type[Engine]) -> int:
    with source.lock:
        return len(source.searches)


def peak_at_source(searches: list[dict[str, Any]]) -> int:
    """Most searches open at once, a cancelled one ending when Silene left it."""
    events: list[tuple[float, int]] = []
    for search in searches:
        end = search["end"] - (NOTICE_SECONDS if search["cancelled"] else 0.0)
        events += [(search["start"], 1), (max(search["start"], end), -1)]
    peak = current = 0
    # At the same instant, an end comes before a start.
    for _, step in sorted(events):
        current += step
        peak = max(peak, current)
    return peak
