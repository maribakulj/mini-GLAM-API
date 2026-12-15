"""Edge middleware: forwarded headers, ``Host`` and HSTS (spec V1 §4.2, I-13).

The outermost layer. It reads ``proxy`` from the live configuration on
every request, so the network assistant's changes apply without a
restart:

1. ``X-Forwarded-For`` / ``X-Forwarded-Proto`` rewrite the client and the
   scheme only when the TCP peer is one of ``proxy.trusted_proxies``;
   from any other peer they are ignored;
2. a ``Host`` outside the allowed values is refused with
   ``400 invalid_host`` (the value is neither echoed nor logged);
3. HSTS is sent only when the declared public address is https;
4. a signed network probe (:mod:`app.network.probe`) gets back what this
   layer saw, so the assistant can tell whether its request went through
   the declared proxy.
"""

from __future__ import annotations

from collections.abc import Callable

from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config.models import ProxyConfig
from app.errors import AppError, to_error_response
from app.logging import get_logger
from app.network import probe
from app.network.address import TrustedPeers, forwarded_client, host_allowed

logger = get_logger("silene.network")

HSTS_VALUE = "max-age=31536000"


class EdgeMiddleware:
    def __init__(self, app: ASGIApp, proxy_config: Callable[[], ProxyConfig]) -> None:
        self.app = app
        self._proxy_config = proxy_config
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
        cfg = self._proxy_config()
        headers = Headers(scope=scope)

        client = scope.get("client")
        trusted = self._trusted(cfg.trusted_proxies)
        via_trusted = client is not None and client[0] in trusted
        if via_trusted:
            proto = headers.get("x-forwarded-proto", "").strip().lower()
            if proto in {"http", "https"}:
                scope["scheme"] = proto if scope["type"] == "http" else proto.replace("http", "ws")
            forwarded_for = headers.get("x-forwarded-for")
            if forwarded_for:
                real = forwarded_client(forwarded_for, trusted)
                if real:
                    scope["client"] = (real, 0)

        allowed = cfg.effective_allowed_hosts()
        if allowed and not host_allowed(headers.get("host"), allowed):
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

        hsts = cfg.public_scheme == "https"
        token = headers.get(probe.PROBE_HEADER)
        seen = (
            probe.describe(scheme=str(scope["scheme"]), via_trusted_proxy=via_trusted)
            if token and probe.verify(token)
            else None
        )
        if not hsts and seen is None:
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                out = MutableHeaders(scope=message)
                if hsts:
                    out.setdefault("Strict-Transport-Security", HSTS_VALUE)
                if seen is not None:
                    out[probe.SEEN_HEADER] = seen
            await send(message)

        await self.app(scope, receive, send_with_headers)
