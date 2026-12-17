"""The origin generated links are built on (spec V1 §4.2).

Never an arbitrary ``Host`` header:

1. the declared ``network.public_base_url``;
2. else, when ``network.allowed_hosts`` is set, the request's ``Host``,
   which the edge middleware has already checked against it;
3. else the address of the socket that accepted the request (a
   workstation install: ``http://127.0.0.1:<port>``), not what the client
   claims.
"""

from __future__ import annotations

from urllib.parse import unquote, urlsplit, urlunsplit

from starlette.requests import Request

from app.config.models import NetworkConfig


def public_origin(request: Request, network: NetworkConfig) -> str:
    if network.public_base_url:
        return network.public_base_url
    scheme = str(request.scope.get("scheme") or "http")
    host_header = request.headers.get("host")
    if network.effective_allowed_hosts() and host_header:
        return f"{scheme}://{host_header.strip().lower()}"
    server = request.scope.get("server")
    if not server:
        return f"{scheme}://localhost"
    host, port = str(server[0]), server[1]
    netloc = f"[{host}]" if ":" in host else host
    default = 443 if scheme == "https" else 80
    if port is not None and int(port) != default:
        netloc = f"{netloc}:{int(port)}"
    return f"{scheme}://{netloc}"


def public_location(
    location: str,
    *,
    status: int,
    scheme: str,
    host_header: str,
    path: str,
    query: str,
    public_base_url: str,
) -> str:
    """``location`` moved onto the declared address when it is the slash redirect.

    Starlette's router answers a path with (or without) a trailing slash by
    a 307 to the same URL with the slash removed (or added), built on the
    ``Host`` header, and a reverse proxy may pass that header without the
    port (nginx's ``$host``): that one link is built on
    ``network.public_base_url`` instead (L8-n, TST-20). Every other
    ``Location`` is left as it is, even one on the request's host: a
    record's IIIF manifest may live there, and it is not Silene's to move.
    """
    if status != 307:
        return location
    parts = urlsplit(location)
    if parts.scheme != scheme or parts.netloc.lower() != host_header.strip().lower():
        return location
    toggled = path.rstrip("/") if path.endswith("/") else path + "/"
    if (
        not toggled
        or unquote(parts.path) != toggled
        or unquote(parts.query) != unquote(query)
        or parts.fragment
    ):
        return location
    return public_base_url + urlunsplit(("", "", parts.path, parts.query, ""))
