"""Outbound connections to a source: the destination guard (decisions I-58, I-60; SEC-11).

Every HTTP client Silene opens towards a source (a search engine, an
OAI-PMH or SRU server, Omeka S, Koha, AtoM, CollectiveAccess...) comes
from :func:`source_client`. Its transport resolves the host name itself,
at each new TCP connection, checks every address it got, and connects to
a checked address: there is no second resolution between the check and
the connection, so a name cannot pass the check on one address and
connect to another. TLS keeps the original name (SNI and certificate
check). Redirects are never followed. The connect time-out covers the
whole name: its resolution and each of its addresses share it.

The perimeter is declared, never learned (decision I-60). The class a
host is expected to have comes from what the administrator typed or
confirmed, never from a DNS answer (:func:`expected_class`, no DNS):

* a literal address has its own class;
* ``localhost``, ``*.localhost``, a name without a dot (a Docker or
  Compose service, a Windows host: the machine's search domains, held by
  the institution, complete it) and the names reserved for private use,
  never delegated in the public DNS (``.local``, ``.internal``,
  ``.home.arpa``) are **internal**;
* any other name is **public**, unless the administrator confirmed it
  internal (``address_scope: internal``, an intranet with split DNS).

The guard keeps no state. At each new connection:

* an address of class ``refused`` (unspecified, link-local so the cloud
  metadata address 169.254.169.254, ``100.100.100.200``,
  ``192.0.0.0/24``, multicast, broadcast, reserved, ``fd00:ec2::254``)
  refuses the whole answer, even for a host confirmed internal
  (``special_address``). An IPv6 address carrying an IPv4 one (mapped,
  compatible, NAT64 ``64:ff9b::/96`` and ``64:ff9b:1::/48``, 6to4,
  Teredo) has the strictest class of the addresses it leads to;
* expected public, an internal address in the answer refuses it
  (``internal_not_confirmed``): the first resolution of a new client is
  checked as strictly as a later one (DNS rebinding);
* expected internal, only the internal addresses of the answer are
  tried, in the resolver's order; none: refused (``public_not_expected``:
  a public answer would send the source's credentials out of the
  institution).

Before any contact with a source, the console resolves its name only
(:func:`preflight`): a qualified name that leads to an internal address
is asked about once, before any request (so any credential) leaves.

Source clients connect directly: the ``HTTP(S)_PROXY`` variables are
not used for a source, whose destination could not be checked through a
proxy. Clients that reach Silene itself, GitHub's release API or the
local loopback keep ``httpx.Client``: a closed list of functions, checked
by ``tests/security/test_v1_l8m_egress.py`` (``tests/_egress_scan.py``
also sees httpx's module-level helpers, aliases, ``functools.partial``,
``urllib.request`` and ``http.client``). The guarded backend is proven
in use by each new client (:func:`_install`): a new httpcore that moved
it is a ``RuntimeError``, never an unguarded client.
"""

from __future__ import annotations

import concurrent.futures
import ipaddress
import socket
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlsplit

import httpcore
import httpx

from app.connectors.errors import ConnectorError
from app.errors import AppError

AddressClass = Literal["internal", "public"]
# ``refused`` for an address no source may have.
Classification = Literal["refused", "internal", "public"]
# How the administrator declared a source's host (decision I-60).
AddressScope = Literal["auto", "internal"]
ADDRESS_SCOPES: tuple[AddressScope, ...] = ("auto", "internal")
Verdict = Literal["ok", "needs_confirmation", "refused"]
IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
# ``socket.getaddrinfo``-like: (host, port) -> the addresses, as text.
Resolver = Callable[[str, int], list[str]]

# Names reserved for private use, never delegated in the public DNS: a
# closed list (decision I-60; add a suffix only once it is reserved).
PRIVATE_SUFFIXES: tuple[str, ...] = (".localhost", ".local", ".internal", ".home.arpa")

_REFUSED_NETWORKS = tuple(
    ipaddress.ip_network(n)
    for n in (
        "0.0.0.0/8",  # unspecified, "this network"
        "169.254.0.0/16",  # link-local, cloud metadata
        "100.100.100.200/32",  # cloud metadata (Alibaba Cloud)
        "192.0.0.0/24",  # IETF protocol assignments (RFC 6890)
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
        "198.18.0.0/15",  # benchmarking (RFC 2544), never on the internet
        "::1/128",
        "fc00::/7",  # unique local
    )
)
# IPv4 written inside IPv6: mapped (::ffff:a.b.c.d) and compatible (::a.b.c.d).
_IPV4_COMPATIBLE = ipaddress.ip_network("::/96")
# NAT64: the well-known prefix (RFC 6052) and the local-use one (RFC 8215),
# the IPv4 in the last 32 bits (the /96 layout both are deployed with).
_NAT64_NETWORKS = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"))
_RANK: dict[Classification, int] = {"public": 0, "internal": 1, "refused": 2}


class DestinationRefused(ConnectorError):
    """The source's address is outside its declared perimeter (decisions I-58, I-60).

    ``unavailable`` of reason ``destination_refused``: a public caller
    gets the plain ``503 backend_unavailable`` (5xx carry no detail); the
    administration sees the reason (``why``) and the class, never a
    credential.
    """

    def __init__(self, why: str, address_class: str) -> None:
        super().__init__(
            "unavailable",
            "The source's address is refused",
            {"reason": "destination_refused", "why": why, "address_class": address_class},
        )


def _embedded_ipv4(address: IPAddress) -> list[ipaddress.IPv4Address]:
    """The IPv4 addresses ``address`` leads to: mapped, compatible, NAT64, 6to4, Teredo."""
    if not isinstance(address, ipaddress.IPv6Address):
        return []
    found: list[ipaddress.IPv4Address] = []
    if address.ipv4_mapped is not None:
        found.append(address.ipv4_mapped)
    elif address in _IPV4_COMPATIBLE and int(address) > 1:
        found.append(ipaddress.IPv4Address(int(address) & 0xFFFFFFFF))
    if any(address in network for network in _NAT64_NETWORKS):
        found.append(ipaddress.IPv4Address(int(address) & 0xFFFFFFFF))
    if address.sixtofour is not None:
        found.append(address.sixtofour)
    if address.teredo is not None:
        # The relay (server) and the client the packets reach.
        found.extend(address.teredo)
    return found


def _classify_one(ip: IPAddress) -> Classification:
    if any(ip in network for network in _REFUSED_NETWORKS):
        return "refused"
    if any(ip in network for network in _INTERNAL_NETWORKS):
        return "internal"
    return "public"


def classify(address: str) -> Classification:
    """``refused``, ``internal`` or ``public`` for one address.

    An IPv6 address that carries an IPv4 one (mapped, compatible, NAT64,
    6to4, Teredo) has the strictest class of the addresses it leads to.
    """
    ip: IPAddress = ipaddress.ip_address(address.split("%", 1)[0])
    classes = [_classify_one(ip), *(_classify_one(inner) for inner in _embedded_ipv4(ip))]
    return max(classes, key=_RANK.__getitem__)


def _host_key(host: str) -> str:
    """``host`` as compared: lower case, without IPv6 brackets."""
    return host.strip().strip("[]").lower()


def literal_address(host: str) -> str | None:
    """``host`` as an address when it is one, else ``None``."""
    text = _host_key(host)
    try:
        ipaddress.ip_address(text.split("%", 1)[0])
    except ValueError:
        return None
    return text


def private_name(host: str) -> bool:
    """A name internal by itself: ``localhost``, no dot, a reserved private suffix.

    A name written absolute (a final dot) skips the search domains: it
    is not taken as a name without a dot.
    """
    name = _host_key(host)
    absolute = name.endswith(".")
    name = name.rstrip(".")
    if not name:
        return False
    if name == "localhost" or name.endswith(PRIVATE_SUFFIXES):
        return True
    return "." not in name and not absolute


def expected_class(host: str, address_scope: AddressScope = "auto") -> Classification:
    """The class ``host`` must resolve to, from its name alone (decision I-60).

    No DNS: a literal address has its class; a private name is internal;
    any other name is internal only once confirmed (``address_scope:
    internal``), public otherwise.
    """
    literal = literal_address(host)
    if literal is not None:
        return classify(literal)
    if private_name(host):
        return "internal"
    return "internal" if address_scope == "internal" else "public"


def scope_of(value: object) -> AddressScope:
    """A declared scope as stored or sent: ``internal`` only when said so."""
    return "internal" if value == "internal" else "auto"


def host_of(url: str) -> str:
    """The host of ``url`` as compared (``""`` without one)."""
    try:
        return _host_key(urlsplit(url).hostname or "")
    except ValueError:
        return ""


@dataclass(frozen=True)
class Perimeter:
    """The hosts the administrator confirmed internal, for one client (I-60).

    Any other host (a link a source returned towards another host
    included) has the class its name gives (:func:`expected_class`).
    """

    internal: frozenset[str] = frozenset()

    @classmethod
    def of(cls, url: str | None, address_scope: str = "auto") -> Perimeter:
        """The perimeter of a source at ``url`` declared ``address_scope``."""
        if address_scope not in ADDRESS_SCOPES:
            raise ValueError(f"address_scope must be one of {', '.join(ADDRESS_SCOPES)}")
        if address_scope != "internal" or not url:
            return cls()
        host = host_of(url)
        return cls(frozenset({host})) if host else cls()

    def expected(self, host: str) -> Classification:
        confirmed = _host_key(host).rstrip(".") in {h.rstrip(".") for h in self.internal}
        return expected_class(host, "internal" if confirmed else "auto")


def system_resolver(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    found: list[str] = []
    for info in infos:
        text = str(info[4][0])
        if text not in found:
            found.append(text)
    return found


def _admitted(expected: Classification, addresses: list[str]) -> list[str]:
    """The addresses a connection may use, or :class:`DestinationRefused`."""
    classes = [classify(a) for a in addresses]
    if expected == "refused" or "refused" in classes:
        raise DestinationRefused("special_address", "refused")
    if expected == "public":
        if "internal" in classes:
            raise DestinationRefused("internal_not_confirmed", "internal")
        return addresses
    internal = [a for a, c in zip(addresses, classes, strict=True) if c == "internal"]
    if not internal:
        raise DestinationRefused("public_not_expected", "public")
    return internal


class DestinationGuard:
    """The addresses a connection may use, for a declared perimeter; no state."""

    def __init__(self, perimeter: Perimeter, resolver: Resolver | None = None) -> None:
        self.perimeter = perimeter
        self._resolver = resolver or system_resolver

    def address_class(self, host: str) -> Classification:
        """The class ``host`` is expected to have (never learned from DNS)."""
        return self.perimeter.expected(host)

    def checked(self, host: str, port: int, timeout: float | None = None) -> list[str]:
        """The addresses of ``host`` a connection may use, or :class:`DestinationRefused`.

        With a ``timeout``, the resolution waits at most that long
        (:func:`_resolve_within`).
        """
        expected = self.perimeter.expected(host)
        if expected == "refused":
            # A refused literal is never resolved, nor connected to.
            raise DestinationRefused("special_address", "refused")
        try:
            addresses = _resolve_within(self._resolver, host, port, timeout)
        except OSError as exc:
            raise httpcore.ConnectError(f"name resolution failed: {exc}") from exc
        if not addresses:
            raise httpcore.ConnectError("name resolution returned no address")
        return _admitted(expected, addresses)


# ``getaddrinfo`` takes no time-out: it runs on these threads, and the
# connection waits for it no longer than its connect time-out. A resolution
# given up on ends by itself (the system resolver's own time-outs); the
# pool's size bounds how many can be left running.
_RESOLVERS = concurrent.futures.ThreadPoolExecutor(
    max_workers=16, thread_name_prefix="silene-resolve"
)


def _resolve_within(resolver: Resolver, host: str, port: int, timeout: float | None) -> list[str]:
    """``resolver(host, port)``, waited for at most ``timeout`` seconds (F11)."""
    if timeout is None:
        return resolver(host, port)
    if timeout <= 0:
        raise httpcore.ConnectTimeout("name resolution timed out: no time left")
    future = _RESOLVERS.submit(resolver, host, port)
    try:
        return future.result(timeout=timeout)
    except concurrent.futures.TimeoutError:
        future.cancel()  # still queued: never runs
        raise httpcore.ConnectTimeout(f"name resolution timed out after {timeout:.1f} s") from None


def _default_port(url: str) -> int:
    parts = urlsplit(url)
    return parts.port or (443 if parts.scheme == "https" else 80)


def preflight(
    url: str, address_scope: AddressScope = "auto", *, resolver: Resolver | None = None
) -> Verdict:
    """Resolve the name of ``url`` only, before any contact (decision I-60).

    No TCP connection, so no request and no credential: ``ok``,
    ``needs_confirmation`` (a qualified name, not confirmed, that leads to
    an internal address: the administrator is asked once) or ``refused``
    (a special address, or a host confirmed internal whose answer holds
    no internal address). A name that does not resolve is ``ok`` here:
    the connection fails then, as unreachable, and the guard still checks
    every connection.
    """
    host = host_of(url)
    if not host:
        return "ok"
    expected = expected_class(host, address_scope)
    if expected == "refused":
        return "refused"
    try:
        addresses = (resolver or system_resolver)(host, _default_port(url))
    except (OSError, UnicodeError):
        return "ok"
    if not addresses:
        return "ok"
    try:
        _admitted(expected, addresses)
    except DestinationRefused as exc:
        why = exc.details["why"]
        return "needs_confirmation" if why == "internal_not_confirmed" else "refused"
    return "ok"


def preflight_why(verdict: Verdict, url: str, address_scope: AddressScope = "auto") -> str:
    """The ``why`` a refusal of :func:`preflight` names, for its message."""
    if verdict == "needs_confirmation":
        return "internal_not_confirmed"
    if expected_class(host_of(url), address_scope) == "internal":
        return "public_not_expected"
    return "special_address"


_PERIMETER_MESSAGES = {
    "internal_not_confirmed": (
        "This address leads to a machine of the internal network: confirm that it is "
        "your server (address_scope: internal), or correct the address"
    ),
    "public_not_expected": (
        "This address was declared on the internal network, but its name leads to a "
        "public address: Silene does not connect to it"
    ),
    "special_address": (
        "This address is a reserved one (link-local, cloud metadata...): Silene never "
        "connects to it"
    ),
}


def perimeter_error(
    verdict: Verdict, url: str, address_scope: AddressScope = "auto", *, field: str
) -> AppError:
    """``400 invalid_parameter`` for a :func:`preflight` that is not ``ok``."""
    why = preflight_why(verdict, url, address_scope)
    return AppError(
        "invalid_parameter", _PERIMETER_MESSAGES[why], {"field": field, "why": why}, 400
    )


def require_declared(
    url: str,
    address_scope: AddressScope = "auto",
    *,
    field: str = "address_scope",
    resolver: Resolver | None = None,
) -> None:
    """The check at the saving of a source (console form, API): :func:`preflight`.

    Where no question can be asked, a qualified name leading to the
    internal network must come confirmed (``address_scope: internal``).
    """
    verdict = preflight(url, address_scope, resolver=resolver)
    if verdict != "ok":
        raise perimeter_error(verdict, url, address_scope, field=field)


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
        """A connection to the first checked address of ``host`` that answers.

        ``timeout`` is the connect time-out of the whole name (F11): its
        resolution and every address share it. Each address gets what is
        left divided by the addresses still to try, so one that fails at
        once leaves its time to the next, and the last gets all that is
        left.
        """
        deadline = None if timeout is None else time.monotonic() + timeout
        addresses = self.guard.checked(host, port, timeout)
        last: Exception | None = None
        for index, address in enumerate(addresses):
            share: float | None = None
            if deadline is not None:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise httpcore.ConnectTimeout(f"no time left to connect to {host}")
                share = left / (len(addresses) - index)
            try:
                return self._inner.connect_tcp(
                    address,
                    port,
                    timeout=share,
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


_GUARD_PROBE_ORIGIN = httpcore.Origin(b"https", b"guard-check.invalid", 443)


def _install(transport: httpx.HTTPTransport, backend: GuardedBackend) -> None:
    """Give ``transport``'s pool the guarded backend, and prove it is used.

    httpx builds its httpcore pool without a network backend argument, so
    the pool's attribute is replaced before any connection exists. A new
    httpcore that renamed it would leave the guard unused without a word:
    the attribute must be there before, and a connection the pool builds
    (no socket is opened) must carry the guarded backend after. Else
    :class:`RuntimeError`, never an unguarded client.
    """
    pool = getattr(transport, "_pool", None)
    if pool is None or "_network_backend" not in vars(pool):
        raise RuntimeError(
            "httpx/httpcore changed: the destination guard cannot be installed "
            "(no _network_backend on the connection pool)"
        )
    pool._network_backend = backend
    connection = pool.create_connection(_GUARD_PROBE_ORIGIN)
    if getattr(connection, "_network_backend", None) is not backend:
        raise RuntimeError(
            "httpx/httpcore changed: the destination guard is not used by the "
            "connections of the pool"
        )


def source_client(
    *,
    perimeter: Perimeter,
    timeout: float | httpx.Timeout = 30.0,
    headers: dict[str, str] | None = None,
    auth: tuple[str, str] | None = None,
    resolver: Resolver | None = None,
    network_backend: httpcore.NetworkBackend | None = None,
) -> SourceClient:
    """The only way to open an HTTP client towards a source (decisions I-58, I-60).

    ``perimeter`` is required: no caller can forget what its source was
    declared. ``follow_redirects=False``: a source's redirect must not
    send Silene, or its credentials, elsewhere. ``resolver`` and
    ``network_backend`` are for tests.
    """
    guard = DestinationGuard(perimeter, resolver)
    transport = httpx.HTTPTransport()
    _install(transport, GuardedBackend(guard, network_backend))
    client = SourceClient(
        timeout=timeout,
        follow_redirects=False,
        headers=headers,
        auth=auth,
        transport=transport,
    )
    client.egress = guard
    return client


def address_class(client: httpx.Client, host: str) -> Classification | None:
    """The class ``host`` is expected to have in ``client``, if guarded (I-60)."""
    guard = getattr(client, "egress", None)
    return guard.address_class(host) if isinstance(guard, DestinationGuard) else None
