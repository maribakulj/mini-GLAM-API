"""The ``Secure`` attribute of the admin session cookie (decision I-28).

``Secure`` is the default (SEC-14, ``auth.admin_cookie_secure``). It is
left out in one case only: the desktop launcher's own loopback server,
for a request from the machine itself. All five conditions must hold:

1. the process was started by :mod:`app.desktop`: an in-memory flag on
   the container, set before uvicorn starts, never read from an
   environment variable or from the configuration;
2. the server listens on a loopback literal (the launcher refuses any
   other host) and the request arrived on a loopback socket;
3. :func:`~app.network.address.loopback_exception` (I-17) holds for the
   request: a loopback ``Host``, a loopback raw TCP peer, no relay header;
4. no ``network.public_base_url`` is declared;
5. ``auth.admin_cookie_samesite`` is ``strict`` or ``lax``: ``none``
   needs ``Secure``.

Otherwise ``Secure`` is set. ``HttpOnly`` and ``SameSite`` never change.
On ``http://127.0.0.1`` the traffic never leaves the machine, and some
WebKit versions drop a ``Secure`` cookie there, which would send the
desktop window back to the sign-in page without a word.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable

from starlette.requests import Request

from app.config.models import AppConfig
from app.network.address import loopback_exception
from app.network.middleware import raw_peer

# SameSite values that do not need Secure (``none`` does, RFC 6265bis).
_SAMESITE_WITHOUT_SECURE = frozenset({"strict", "lax"})


def is_loopback_literal(host: str | None) -> bool:
    """Whether ``host`` is a loopback IP literal (``127.0.0.0/8``, ``::1``).

    A name (``localhost``) is not a literal: what it resolves to is not a
    fact of the process.
    """
    if not host:
        return False
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def desktop_cookie_exception(
    *,
    desktop_bind: str | None,
    server_host: str | None,
    host_header: str | None,
    peer: str | None,
    header_names: Iterable[str],
    public_base_url: str | None,
    samesite: str,
) -> bool:
    """Whether the session cookie may go without ``Secure`` (I-28, all five)."""
    return (
        desktop_bind is not None  # 1. set by app.desktop only
        and is_loopback_literal(desktop_bind)  # 2. bound to loopback...
        and is_loopback_literal(server_host)  # ...and reached there
        and loopback_exception(host_header, peer, header_names)  # 3. I-17
        and not public_base_url  # 4.
        and samesite in _SAMESITE_WITHOUT_SECURE  # 5.
    )


def session_cookie_secure(request: Request, config: AppConfig) -> bool:
    """The ``Secure`` attribute of the session cookie set or cleared now."""
    if not config.auth.admin_cookie_secure:
        return False  # the operator's explicit choice, refused with https (I-13)
    from app.dependencies import container

    server = request.scope.get("server")
    return not desktop_cookie_exception(
        desktop_bind=container.desktop_loopback_bind,
        server_host=str(server[0]) if server else None,
        host_header=request.headers.get("host"),
        peer=raw_peer(request.scope),
        header_names=request.headers.keys(),
        public_base_url=config.network.public_base_url,
        samesite=config.auth.admin_cookie_samesite,
    )
