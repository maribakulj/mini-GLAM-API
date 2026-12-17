"""Who a call to the source is made for (decision I-61, SEC-13, spec V1 §9.2).

The public subject of a request (``key:<key_id>``, ``ip:<address>`` with
IPv6 reduced to its /64, or ``anonymous``) is computed once, by
:func:`app.auth.dependencies.public_subject`, for the quota and the
per-subject share alike. It is kept here, in a context variable, so that
code far from the request (the circuit breaker of the adapter) can tell
one caller from another. A call made for no public caller (the console,
jobs, ``/v1/readyz``) is ``system``.

FastAPI runs a synchronous dependency and the handler after it in two
copies of the request's context: a value set in the dependency would be
lost before the handler. :func:`request_scope` therefore puts one mutable
cell in the context at the ASGI layer, before any copy is made; the
dependency writes into that cell (:func:`set_public_subject`), and every copy reads the same cell.
The cell also remembers the place the request holds in the per-subject
share, which :class:`PublicShareMiddleware` gives back once the response
has been sent.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Awaitable, Callable, Iterator, MutableMapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Protocol

SYSTEM = "system"
ANONYMOUS = "anonymous"
# IPv6 callers are grouped by this prefix: whoever holds a /64 holds 2^64
# addresses, so one address is not one caller.
IPV6_SUBJECT_PREFIX = 64


@dataclass
class RequestCell:
    """What one request learnt about its caller, shared by every copy of its context."""

    subject: str | None = None
    # The subject whose share this request holds a place of, if any.
    place: str | None = None


_cell: ContextVar[RequestCell | None] = ContextVar("silene_public_subject", default=None)


def subject_of_address(host: str) -> str:
    """``ip:<IPv4>``, ``ip:<IPv6 /64>``; a host that is no address is kept as is."""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return f"ip:{host}"
    if isinstance(address, ipaddress.IPv6Address):
        mapped = address.ipv4_mapped
        if mapped is not None:
            # An IPv4 caller seen through a dual-stack socket is that caller.
            return f"ip:{mapped}"
        network = ipaddress.IPv6Network((address, IPV6_SUBJECT_PREFIX), strict=False)
        return f"ip:{network}"
    return f"ip:{address}"


def current_cell() -> RequestCell | None:
    return _cell.get()


@contextmanager
def request_scope() -> Iterator[RequestCell]:
    """A fresh cell for the calls made inside (one request)."""
    cell = RequestCell()
    token = _cell.set(cell)
    try:
        yield cell
    finally:
        _cell.reset(token)


def set_public_subject(subject: str) -> RequestCell:
    """Record the public subject of the current request; its cell.

    Only inside :func:`request_scope`: a place taken outside one would
    never be given back, so this refuses rather than guess.
    """
    cell = _cell.get()
    if cell is None:
        raise RuntimeError("a public caller is authorised outside a request scope")
    cell.subject = subject
    return cell


def current_subject() -> str:
    """The public subject the current call is made for, else ``system``."""
    cell = _cell.get()
    if cell is None or cell.subject is None:
        return SYSTEM
    return cell.subject


class _Releaser(Protocol):
    def release(self, subject: str) -> None: ...


Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


class PublicShareMiddleware:
    """Give the request's cell to the app; give its place back once answered.

    A pure ASGI middleware: ``await self.app(...)`` returns once the whole
    response has been sent, a streamed body included, so the place is
    held for exactly that long, and given back in a ``finally`` whatever
    happened.
    """

    def __init__(self, app: ASGIApp, limiter: Callable[[], _Releaser]) -> None:
        self.app = app
        self._limiter = limiter

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        with request_scope() as cell:
            try:
                await self.app(scope, receive, send)
            finally:
                if cell.place is not None:
                    self._limiter().release(cell.place)
                    cell.place = None
