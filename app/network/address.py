"""The public address, trusted proxies and ``Host`` rules (spec V1 §4.2, I-13).

Pure functions, shared by the strict config model, the edge middleware
and the network assistant:

* ``network.public_base_url`` is the one origin (``scheme://host[:port]``)
  every generated link is built on; a request's ``Host`` header is never
  reflected into a link once it is declared;
* ``network.trusted_proxies`` lists the hops (IP addresses or networks)
  whose ``X-Forwarded-For`` / ``X-Forwarded-Proto`` are believed. From any
  other peer the headers are ignored. ``Forwarded`` (RFC 7239) is never
  read: the documented proxies all send ``X-Forwarded-*``;
* the allowed ``Host`` values are the public host and
  ``network.allowed_hosts``; a loopback name (``localhost``, ``127.0.0.1``,
  ``::1``) is answered besides only from the machine itself, without any
  relay header (:func:`loopback_exception`, decision I-17).
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Iterable
from urllib.parse import urlsplit

# Answered once a public address is declared only under the conditions of
# :func:`loopback_exception` (decision I-17): ``silene update``'s health
# check, Docker's HEALTHCHECK and an SSH tunnel to the console all reach
# Silene from the machine itself, without a relay.
LOOPBACK_HOSTS: tuple[str, ...] = ("localhost", "127.0.0.1", "::1")
# A request carrying any of these came through a relay (a reverse proxy
# passing the client's ``Host`` on), whoever the TCP peer is. ``Via``
# (RFC 9110 §7.6.3) is what Apache httpd's mod_proxy and Varnish add.
RELAY_HEADERS: tuple[str, ...] = (
    "forwarded",
    "via",
    "x-forwarded-for",
    "x-forwarded-host",
    "x-forwarded-proto",
    "x-real-ip",
)

_LABEL = r"(?!-)[a-z0-9-]{1,63}(?<!-)"
_HOSTNAME_RE = re.compile(rf"^{_LABEL}(\.{_LABEL})*$")


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


def parse_public_base_url(value: str) -> str:
    """Normalise ``value`` to ``scheme://host[:port]`` or raise ``ValueError``.

    Only an origin is accepted: Silene answers at the root of the address
    (no path prefix in V1), and credentials, a query or a fragment have no
    place in a URL that every link is built on.
    """
    raw = value.strip()
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        raise ValueError(
            "network.public_base_url must be an http(s) address such as "
            "https://collections.example.org"
        ) from None
    host = (parts.hostname or "").lower()
    if (
        parts.scheme not in {"http", "https"}
        or not host
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
        or "?" in raw
        or "#" in raw
    ):
        raise ValueError(
            "network.public_base_url must be an http(s) address such as "
            "https://collections.example.org, without credentials, query or fragment"
        )
    if parts.path not in {"", "/"}:
        raise ValueError(
            "network.public_base_url must not carry a path: Silene is published at the "
            "root of its address (a path prefix is not supported in V1)"
        )
    if not (_is_ip(host) or _HOSTNAME_RE.match(host)):
        raise ValueError(f"network.public_base_url: {host!r} is not a valid host name")
    netloc = f"[{host}]" if ":" in host else host
    default_port = 443 if parts.scheme == "https" else 80
    if port is not None and port != default_port:
        netloc = f"{netloc}:{port}"
    return f"{parts.scheme}://{netloc}"


def public_host(base_url: str) -> str:
    """Host name of a normalised public base URL (lower case, no brackets)."""
    return (urlsplit(base_url).hostname or "").lower()


def public_scheme(base_url: str) -> str:
    return urlsplit(base_url).scheme


def check_trusted_proxy(entry: str) -> str:
    """An IP address, a network (CIDR) or ``*``; anything else is refused.

    A name (``proxy.local``) used to be accepted and silently matched
    nothing, or a literal peer label: trust is now explicit.
    """
    value = entry.strip()
    if value == "*":
        return value
    try:
        if "/" in value:
            return str(ipaddress.ip_network(value, strict=False))
        return str(ipaddress.ip_address(value))
    except ValueError:
        raise ValueError(
            f"network.trusted_proxies: {entry!r} is not an IP address or a network "
            "(e.g. 127.0.0.1, 10.0.0.0/8)"
        ) from None


def check_allowed_host(entry: str) -> str:
    """A host name, ``*.suffix`` or an IP address, without scheme or port."""
    value = entry.strip().lower()
    name = value[2:] if value.startswith("*.") else value
    bare = name[1:-1] if name.startswith("[") and name.endswith("]") else name
    if _is_ip(bare) and not value.startswith("*."):
        return bare
    if not _HOSTNAME_RE.match(name):
        raise ValueError(
            f"network.allowed_hosts: {entry!r} must be a host name such as "
            "collections.example.org or *.example.org (no scheme, no port)"
        )
    return value


def host_of(header: str) -> str | None:
    """Host name of a ``Host`` header value, port and brackets removed."""
    value = header.strip().lower()
    if not value:
        return None
    if value.startswith("["):
        end = value.find("]")
        if end == -1:
            return None
        rest = value[end + 1 :]
        if rest and not re.fullmatch(r":\d{1,5}", rest):
            return None
        return value[1:end]
    if value.count(":") == 1:
        value, port = value.split(":", 1)
        if not re.fullmatch(r"\d{1,5}", port):
            return None
    elif ":" in value:
        return None
    return value or None


def host_allowed(header: str | None, patterns: list[str]) -> bool:
    """Whether a ``Host`` header names one of ``patterns``."""
    host = host_of(header or "")
    if host is None:
        return False
    for pattern in patterns:
        if pattern == "*":
            return True
        if pattern.startswith("*."):
            if host.endswith(pattern[1:]):
                return True
        elif host == pattern:
            return True
    return False


class TrustedPeers:
    """Membership test for ``network.trusted_proxies``."""

    def __init__(self, entries: list[str]) -> None:
        self.any = "*" in entries
        self.networks = [ipaddress.ip_network(e, strict=False) for e in entries if e and e != "*"]

    def __bool__(self) -> bool:
        return self.any or bool(self.networks)

    def __contains__(self, host: object) -> bool:
        if not isinstance(host, str):
            return False
        if self.any:
            return True
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            return False
        return any(address in network for network in self.networks)


def _hop_address(hop: str) -> str:
    """``1.2.3.4``, ``1.2.3.4:5678`` or ``[::1]:80`` → the bare address."""
    value = hop.strip()
    if value.startswith("["):
        end = value.find("]")
        return value[1:end] if end != -1 else value
    if value.count(":") == 1:
        return value.split(":", 1)[0]
    return value


def forwarded_client(header: str, trusted: TrustedPeers) -> str | None:
    """The client of an ``X-Forwarded-For`` chain, read right to left.

    Each trusted proxy appends the address it saw: the right-most address
    that is not a trusted proxy is the client. Anything to its left was
    sent by the client and proves nothing.
    """
    hops = [_hop_address(h) for h in header.split(",") if h.strip()]
    if not hops:
        return None
    for hop in reversed(hops):
        if hop not in trusted:
            return hop
    return hops[0]


def is_loopback_peer(peer: str | None) -> bool:
    """Whether a TCP peer address is the loopback (``::ffff:127.0.0.1`` too)."""
    if not peer:
        return False
    try:
        address = ipaddress.ip_address(peer)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped.is_loopback
    return address.is_loopback


def loopback_exception(
    host_header: str | None, peer: str | None, header_names: Iterable[str]
) -> bool:
    """Whether a loopback ``Host`` is answered beyond the declared names (I-17).

    Only when all three hold: the ``Host`` names the loopback, the raw TCP
    peer (read before any ``X-Forwarded-For`` rewrite) is a loopback
    address, and the request carries none of :data:`RELAY_HEADERS`. A
    reverse proxy on the same machine that passes a client's
    ``Host: localhost`` on always adds a relay header, so it never
    qualifies. ``Host`` is not an access control: nothing may take this
    for a proof of local access.
    """
    host = host_of(host_header or "")
    if host not in LOOPBACK_HOSTS or not is_loopback_peer(peer):
        return False
    names = {name.lower() for name in header_names}
    return not any(relay in names for relay in RELAY_HEADERS)
