"""Edge middleware: forwarded headers, ``Host`` and HSTS (spec V1 §4.2, I-13).

The outermost layer. It reads ``network`` from the live configuration on
every request, so the network assistant's changes apply without a
restart:

1. the raw TCP peer is kept in the scope (:func:`raw_peer`) before
   anything rewrites it;
2. ``X-Forwarded-For`` / ``X-Forwarded-Proto`` rewrite the client and the
   scheme only when the TCP peer is one of ``network.trusted_proxies``;
   from any other peer they are ignored;
3. a ``Host`` outside the allowed values is refused with
   ``400 invalid_host`` (the value is neither echoed nor logged); a
   loopback name passes only from a loopback peer without relay headers
   (decision I-17);
4. HSTS is sent only when the declared public address is https and the
   request's effective scheme is https (decision I-18, RFC 6797 §7.2);
   the slash redirect Starlette builds on the ``Host`` of a request to
   the declared host is moved onto ``network.public_base_url`` (L8-n),
   and no other ``Location``;
5. a signed network probe (:mod:`app.network.probe`) gets back what this
   layer saw, so the assistant can tell whether its request went through
   the declared proxy.
"""

from __future__ import annotations

from collections.abc import Callable

from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config.models import NetworkConfig
from app.errors import AppError, to_error_response
from app.logging import get_logger
from app.network import probe
from app.network.address import TrustedPeers, forwarded_client, host_of, public_host
from app.network.links import public_location

logger = get_logger("silene.network")

HSTS_VALUE = "max-age=31536000"
# The TCP peer as the socket saw it, before any X-Forwarded-For rewrite.
RAW_PEER_KEY = "silene.raw_peer"


def raw_peer(scope: Scope) -> str | None:
    """The TCP peer of a request, read before the edge rewrote the client."""
    if RAW_PEER_KEY in scope:
        value = scope[RAW_PEER_KEY]
        return str(value) if value is not None else None
    client = scope.get("client")
    return str(client[0]) if client else None


class EdgeMiddleware:
    def __init__(self, app: ASGIApp, network_config: Callable[[], NetworkConfig]) -> None:
        self.app = app
        self._network_config = network_config
        self._peers: tuple[tuple[str, ...], TrustedPeers] = ((), TrustedPeers([]))

    def _trusted(self, entries: list[str]) -> TrustedPeers:
        key = tuple(entries)
        if self._peers[0] != key:
            self._peers = (key, TrustedPeers(entries))
        return self._peers[1]

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return
        cfg = self._network_config()
        headers = Headers(scope=scope)

        client = scope.get("client")
        peer = str(client[0]) if client else None
        scope[RAW_PEER_KEY] = peer
        trusted = self._trusted(cfg.trusted_proxies)
        via_trusted = peer is not None and peer in trusted
        if via_trusted:
            proto = headers.get("x-forwarded-proto", "").strip().lower()
            if proto in {"http", "https"}:
                scope["scheme"] = proto if scope["type"] == "http" else proto.replace("http", "ws")
            # Every line, in order: a proxy may append its own line after the
            # one the client sent, and the walk is right to left.
            forwarded_for = ",".join(headers.getlist("x-forwarded-for"))
            if forwarded_for:
                real = forwarded_client(forwarded_for, trusted)
                if real:
                    scope["client"] = (real, 0)

        if not cfg.admits_host(headers.get("host"), peer, headers.keys()):
            request = Request(scope)
            logger.info("invalid_host_refused", path=scope.get("path", ""))
            response = to_error_response(
                request,
                AppError(
                    "invalid_host",
                    "This address is not one Silene is published under",
                    status_code=400,
                ),
            )
            response.headers["X-Request-ID"] = request.state.request_id
            await response(scope, receive, send)
            return

        # Never over a transport that is not secure (I-18): the loopback
        # health check in plain HTTP does not get it.
        hsts = cfg.public_scheme == "https" and scope["scheme"] in {"https", "wss"}
        token = headers.get(probe.PROBE_HEADER)
        seen = (
            probe.describe(scheme=str(scope["scheme"]), via_trusted_proxy=via_trusted)
            if token and probe.verify(token)
            else None
        )
        # The slash redirect, built on the request's Host, is moved onto the
        # declared address (L8-n); any other Location is left alone. The
        # loopback (an SSH tunnel) keeps its own.
        host_header = headers.get("host") or ""
        public = cfg.public_base_url
        relink = (
            public is not None
            and scope["type"] == "http"
            and host_of(host_header) == public_host(public)
        )
        if not hsts and seen is None and not relink:
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                out = MutableHeaders(scope=message)
                if hsts:
                    out.setdefault("Strict-Transport-Security", HSTS_VALUE)
                if seen is not None:
                    out[probe.SEEN_HEADER] = seen
                if relink and public is not None and "location" in out:
                    out["location"] = public_location(
                        out["location"],
                        status=int(message["status"]),
                        scheme=str(scope["scheme"]),
                        host_header=host_header,
                        path=str(scope.get("path", "")),
                        query=bytes(scope.get("query_string", b"")).decode("latin-1"),
                        public_base_url=public,
                    )
            await send(message)

        await self.app(scope, receive, send_with_headers)
