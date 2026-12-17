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

from urllib.parse import urlsplit, urlunsplit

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


def public_location(location: str, *, scheme: str, host_header: str, public_base_url: str) -> str:
    """``location`` moved onto the declared address when built on the request's ``Host``.

    Starlette builds the redirect of a trailing slash on the ``Host``
    header, and a reverse proxy may pass that header without the port
    (nginx's ``$host``): the link must be built on
    ``network.public_base_url`` instead (L8-n, TST-20). A relative
    location, or one towards another origin, is left as it is.
    """
    parts = urlsplit(location)
    if parts.scheme != scheme or parts.netloc.lower() != host_header.strip().lower():
        return location
    return public_base_url + urlunsplit(("", "", parts.path or "/", parts.query, parts.fragment))
