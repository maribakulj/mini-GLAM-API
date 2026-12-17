"""Outbound connections to a source: the destination guard (decision I-58, SEC-11).

Every HTTP client Silene opens towards a source (a search engine, an
OAI-PMH or SRU server, Omeka S, Koha, AtoM, CollectiveAccess...) comes
from :func:`source_client`. Its transport resolves the host name itself,
at each new TCP connection, checks every address it got, and connects to
a checked address: there is no second resolution between the check and
the connection, so a name cannot pass the check on one address and
connect to another. TLS keeps the original name (SNI and certificate
check). Redirects are never followed.

The rules:

* **always refused**, even at the first resolution: unspecified
  addresses, link-local (169.254.0.0/16, fe80::/10, so the cloud
  metadata address 169.254.169.254), multicast, broadcast, reserved
  (240.0.0.0/4), ``fd00:ec2::254``, and their IPv4 forms inside IPv6;
* **internal** (loopback, RFC 1918, 100.64.0.0/10, fc00::/7) or
  **public**: the class of a host name is fixed by its first successful
  resolution within a client (an adapter lives one configuration
  revision; a job's client lives one job). Afterwards a public name that
  resolves to an internal address is refused (DNS rebinding); the
  reverse is admitted.

The administrator typing the source's address is the explicit act: the
class of its first resolution is the perimeter (SEC-11, "adresses
internes permises seulement dans le périmètre explicitement configuré
par l'admin"), without a setting of its own.

Source clients connect directly: the ``HTTP(S)_PROXY`` variables are
not used for a source, whose destination could not be checked through a
proxy. Clients that reach Silene itself, GitHub's release API or the
local loopback keep ``httpx.Client`` (a closed list, checked by
``tests/security/test_v1_l8m_egress.py``).
"""

from __future__ import annotations

import ipaddress
import socket
import threading
from collections.abc import Callable, Iterable
from typing import Any, Literal

import httpcore
import httpx

from app.connectors.errors import ConnectorError

AddressClass = Literal["internal", "public"]
IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
# ``socket.getaddrinfo``-like: (host, port) -> the addresses, as text.
Resolver = Callable[[str, int], list[str]]

_REFUSED_NETWORKS = tuple(
    ipaddress.ip_network(n)
    for n in (
        "0.0.0.0/8",  # unspecified, "this network"
        "169.254.0.0/16",  # link-local, cloud metadata
        "224.0.0.0/4",  # multicast
        "240.0.0.0/4",  # reserved
        "255.255.255.255/32",  # broadcast
        "::/128",  # unspecified
        "fe80::/10",  # link-local
        "ff00::/8",  # multicast
        "fd00:ec2::254/128",  # cloud metadata (AWS, IPv6)
    )
)
_INTERNAL_NETWORKS = tuple(
    ipaddress.ip_network(n)
    for n in (
        "127.0.0.0/8",
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "100.64.0.0/10",  # carrier-grade NAT
        "::1/128",
        "fc00::/7",  # unique local
    )
)
# IPv4 written inside IPv6: mapped (::ffff:a.b.c.d) and compatible (::a.b.c.d).
_IPV4_COMPATIBLE = ipaddress.ip_network("::/96")


class DestinationRefused(ConnectorError):
    """The source's address is outside what may be reached (decision I-58).

    ``unavailable`` of reason ``destination_refused``: a public caller
    gets the plain ``503 backend_unavailable`` (5xx carry no detail); the
    administration sees the reason and the class, never a credential.
    """

    def __init__(self, why: str, address_class: str) -> None:
        super().__init__(
            "unavailable",
            "The source's address is refused",
            {"reason": "destination_refused", "why": why, "address_class": address_class},
        )


def _embedded_ipv4(address: IPAddress) -> ipaddress.IPv4Address | None:
    if not isinstance(address, ipaddress.IPv6Address):
        return None
    if address.ipv4_mapped is not None:
        return address.ipv4_mapped
    if address in _IPV4_COMPATIBLE and int(address) > 1:
        return ipaddress.IPv4Address(int(address) & 0xFFFFFFFF)
    return None


def classify(address: str) -> str:
    """``refused``, ``internal`` or ``public`` for one address."""
    ip: IPAddress = ipaddress.ip_address(address.split("%", 1)[0])
    inner = _embedded_ipv4(ip)
    if inner is not None:
        ip = inner
    if any(ip in network for network in _REFUSED_NETWORKS):
        return "refused"
    if any(ip in network for network in _INTERNAL_NETWORKS):
        return "internal"
    return "public"


def system_resolver(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    found: list[str] = []
    for info in infos:
        text = str(info[4][0])
        if text not in found:
            found.append(text)
    return found


class DestinationGuard:
    """The class of each host name, fixed at its first resolution."""

    def __init__(self, resolver: Resolver | None = None) -> None:
        self._resolver = resolver or system_resolver
        self._lock = threading.Lock()
        self._classes: dict[str, AddressClass] = {}

    def address_class(self, host: str) -> AddressClass | None:
        """What the first resolution of ``host`` fixed; ``None``: not resolved yet."""
        with self._lock:
            return self._classes.get(host.lower())

    def checked(self, host: str, port: int) -> list[str]:
        """The addresses of ``host`` a connection may use, or :class:`DestinationRefused`."""
        try:
            addresses = self._resolver(host, port)
        except OSError as exc:
            raise httpcore.ConnectError(f"name resolution failed: {exc}") from exc
        if not addresses:
            raise httpcore.ConnectError("name resolution returned no address")
        classes = {classify(a) for a in addresses}
        if "refused" in classes:
            raise DestinationRefused("special_address", "refused")
        found: AddressClass = "internal" if "internal" in classes else "public"
        with self._lock:
            pinned = self._classes.setdefault(host.lower(), found)
        if pinned == "public" and found == "internal":
            # A public name now resolving to an internal address (rebinding).
            raise DestinationRefused("public_to_internal", found)
        return addresses


class GuardedBackend(httpcore.NetworkBackend):
    """httpcore's network backend, connecting only to checked addresses."""

    def __init__(self, guard: DestinationGuard, inner: httpcore.NetworkBackend | None = None):
        self.guard = guard
        self._inner = inner or httpcore.SyncBackend()

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.NetworkStream:
        last: Exception | None = None
        for address in self.guard.checked(host, port):
            try:
                return self._inner.connect_tcp(
                    address,
                    port,
                    timeout=timeout,
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                last = exc
        # checked() never returns an empty list: ``last`` is set.
        raise last or httpcore.ConnectError("no address to connect to")

    def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.NetworkStream:
        raise httpcore.ConnectError("a source is never a Unix socket")

    def sleep(self, seconds: float) -> None:
        self._inner.sleep(seconds)


class SourceClient(httpx.Client):
    """An ``httpx.Client`` whose connections go through a :class:`DestinationGuard`."""

    egress: DestinationGuard


def source_client(
    *,
    timeout: float | httpx.Timeout = 30.0,
    headers: dict[str, str] | None = None,
    auth: tuple[str, str] | None = None,
    resolver: Resolver | None = None,
    network_backend: httpcore.NetworkBackend | None = None,
) -> SourceClient:
    """The only way to open an HTTP client towards a source (decision I-58).

    ``follow_redirects=False``: a source's redirect must not send Silene,
    or its credentials, elsewhere. ``resolver`` and ``network_backend``
    are for tests.
    """
    guard = DestinationGuard(resolver)
    transport = httpx.HTTPTransport()
    # httpx builds its httpcore pool without a network backend argument:
    # give the pool the guarded one before any connection exists.
    transport._pool._network_backend = GuardedBackend(guard, network_backend)
    client = SourceClient(
        timeout=timeout,
        follow_redirects=False,
        headers=headers,
        auth=auth,
        transport=transport,
    )
    client.egress = guard
    return client


def address_class(client: httpx.Client, host: str) -> AddressClass | None:
    """The class the first resolution of ``host`` fixed in ``client``, if guarded."""
    guard = getattr(client, "egress", None)
    return guard.address_class(host) if isinstance(guard, DestinationGuard) else None
