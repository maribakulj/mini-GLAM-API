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
