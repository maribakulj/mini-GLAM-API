"""Reverse-proxy configurations for the declared address (decision I-13).

Silene does not terminate TLS: Caddy (automatic ACME certificate), nginx
or Apache httpd does, and forwards to Silene on the loopback. Each
snippet:

* answers on the declared host name only;
* replaces ``X-Forwarded-For`` with the client it sees (nginx, Caddy) or
  appends to it (Apache, read right to left by Silene), and sends
  ``X-Forwarded-Proto``;
* keeps the console (``/admin``) off the public address: reach it through
  an SSH tunnel or a VPN (spec V1 §4.2).

Silene never installs or runs these: the operator copies them.
"""

from __future__ import annotations

import re

from app.network.address import public_host, public_scheme

DEFAULT_UPSTREAM = "127.0.0.1:8000"
_UPSTREAM_RE = re.compile(r"^(\[[0-9a-fA-F:]+\]|[A-Za-z0-9.-]+):(\d{1,5})$")


def check_upstream(value: str) -> str:
    """``host:port`` Silene listens on, as the proxy reaches it."""
    text = value.strip() or DEFAULT_UPSTREAM
    match = _UPSTREAM_RE.match(text)
    if not match or not 0 < int(match.group(2)) < 65536:
        raise ValueError("upstream must be host:port, e.g. 127.0.0.1:8000")
    return text


def nginx(base_url: str, upstream: str) -> str:
    host = public_host(base_url)
    origin = base_url.rstrip("/")
    https = public_scheme(base_url) == "https"
    listen = (
        "    listen 443 ssl;\n"
        "    listen [::]:443 ssl;\n"
        "    # Your institution's certificate (or one from certbot).\n"
        f"    ssl_certificate     /etc/ssl/certs/{host}.pem;\n"
        f"    ssl_certificate_key /etc/ssl/private/{host}.key;\n"
        if https
        else "    listen 80;\n    listen [::]:80;\n"
    )
    redirect = (
        "server {\n"
        "    listen 80;\n"
        "    listen [::]:80;\n"
        f"    server_name {host};\n"
        "    # The declared origin, never a name the client sent.\n"
        f"    return 301 {origin}$request_uri;\n"
        "}\n\n"
        if https
        else ""
    )
    return (
        f"{redirect}server {{\n{listen}"
        f"    server_name {host};\n\n"
        "    # The console stays off the public address (SSH tunnel or VPN).\n"
        "    location ^~ /admin { return 404; }\n\n"
        "    location / {\n"
        f"        proxy_pass http://{upstream};\n"
        "        # The Host as the client sent it, port included ($host drops it).\n"
        "        proxy_set_header Host $http_host;\n"
        "        # Replace, never append: what the client sent proves nothing.\n"
        "        proxy_set_header X-Forwarded-For $remote_addr;\n"
        "        proxy_set_header X-Forwarded-Proto $scheme;\n"
        '        proxy_set_header Forwarded "";\n'
        '        proxy_set_header X-Forwarded-Host "";\n'
        "    }\n"
        "}\n"
    )


def caddy(base_url: str, upstream: str) -> str:
    host = public_host(base_url)
    https = public_scheme(base_url) == "https"
    site = host if https else f"http://{host}"
    tls = (
        "    # Certificate obtained and renewed automatically (ACME). For your\n"
        "    # institution's certificate instead:  tls /path/cert.pem /path/key.pem\n"
        if https
        else ""
    )
    return (
        f"{site} {{\n{tls}"
        "    # The console stays off the public address (SSH tunnel or VPN).\n"
        "    @console path /admin /admin/* /admin-static/*\n"
        "    respond @console 404\n\n"
        "    # Caddy sets X-Forwarded-For and X-Forwarded-Proto itself and\n"
        "    # ignores the client's own (no trusted_proxies in Caddy).\n"
        f"    reverse_proxy {upstream}\n"
        "}\n"
    )


def apache(base_url: str, upstream: str) -> str:
    host = public_host(base_url)
    origin = base_url.rstrip("/")
    https = public_scheme(base_url) == "https"
    proto = "https" if https else "http"
    tls = (
        "    SSLEngine on\n"
        "    # Your institution's certificate (or one from certbot).\n"
        f"    SSLCertificateFile    /etc/ssl/certs/{host}.pem\n"
        f"    SSLCertificateKeyFile /etc/ssl/private/{host}.key\n"
        if https
        else ""
    )
    redirect = (
        "<VirtualHost *:80>\n"
        f"    ServerName {host}\n"
        f"    Redirect permanent / {origin}/\n"
        "</VirtualHost>\n\n"
        if https
        else ""
    )
    return (
        "# Modules: proxy, proxy_http, headers" + (", ssl" if https else "") + "\n"
        f"{redirect}<VirtualHost *:{443 if https else 80}>\n"
        f"    ServerName {host}\n{tls}"
        "    ProxyPreserveHost On\n"
        "    # mod_proxy appends the client to X-Forwarded-For; Silene reads it\n"
        "    # right to left, so a forged value sent by the client is ignored.\n"
        f'    RequestHeader set X-Forwarded-Proto "{proto}"\n'
        "    RequestHeader unset Forwarded\n"
        "    # The console stays off the public address (SSH tunnel or VPN).\n"
        '    <LocationMatch "^/admin">\n'
        "        Require all denied\n"
        "    </LocationMatch>\n"
        f"    ProxyPass        / http://{upstream}/\n"
        f"    ProxyPassReverse / http://{upstream}/\n"
        "</VirtualHost>\n"
    )


def render_all(base_url: str, upstream: str) -> dict[str, str]:
    return {
        "caddy": caddy(base_url, upstream),
        "nginx": nginx(base_url, upstream),
        "apache": apache(base_url, upstream),
    }
