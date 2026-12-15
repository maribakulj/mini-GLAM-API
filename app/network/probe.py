"""Checks of the network assistant (spec V1 §4.2, decision I-13).

Run on the operator's request from the server itself:

1. ``address``: a public address is declared;
2. ``dns``: its host name resolves (an IP address needs no resolution);
3. ``reach``: ``GET <public address>/v1/livez`` answers 200;
4. ``identity``: the answer comes from this Silene: the request carries a
   short-lived signed token, and only this installation (same signing
   key) answers with what it saw;
5. ``forwarded``: what Silene saw matches the declaration: the declared
   scheme (a proxy terminating TLS must send ``X-Forwarded-Proto``), and,
   behind a proxy, a request that reached Silene from a trusted proxy.

A check that cannot run after an earlier failure is reported as not run,
never as passed. Any failure leaves the installation "ready locally,
external publication not validated".
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import secrets
import socket
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from functools import cache
from pathlib import Path
from typing import Any

import httpx

from app.config.models import NetworkConfig
from app.network.address import public_host, public_scheme

PROBE_HEADER = "x-silene-probe"
SEEN_HEADER = "X-Silene-Probe-Seen"
TOKEN_TTL_SECONDS = 60
HTTP_TIMEOUT_SECONDS = 5.0
REPORT_FILE = "network_check.json"

CHECKS = ("address", "dns", "reach", "identity", "forwarded")


@cache
def _key() -> bytes:
    from app.runtime_paths import resolve_csrf_signing_key

    # Same secret as the console's CSRF tokens (shared by every worker and,
    # with SILENE_CSRF_SIGNING_KEY, by every node), derived for this use.
    return hmac.new(resolve_csrf_signing_key(), b"silene-network-probe", hashlib.sha256).digest()


def _sign(payload: str) -> str:
    return hmac.new(_key(), payload.encode(), hashlib.sha256).hexdigest()


def mint(now: float | None = None) -> str:
    expires = int((now if now is not None else time.time()) + TOKEN_TTL_SECONDS)
    payload = f"{expires}.{secrets.token_hex(8)}"
    return f"{payload}.{_sign(payload)}"


def verify(token: str, now: float | None = None) -> bool:
    parts = token.strip().split(".")
    if len(parts) != 3 or not parts[0].isdigit():
        return False
    payload = f"{parts[0]}.{parts[1]}"
    if not hmac.compare_digest(_sign(payload), parts[2]):
        return False
    return int(parts[0]) >= (now if now is not None else time.time())


def describe(*, scheme: str, via_trusted_proxy: bool) -> str:
    return f"scheme={scheme}; via-trusted-proxy={'yes' if via_trusted_proxy else 'no'}"


def parse_seen(value: str) -> dict[str, str]:
    seen: dict[str, str] = {}
    for item in value.split(";"):
        key, _, val = item.strip().partition("=")
        if key:
            seen[key] = val
    return seen


@dataclass
class Check:
    name: str
    status: str  # "ok" | "failed" | "not_run"
    reason: str = ""
    detail: dict[str, str] = field(default_factory=dict)


@dataclass
class NetworkReport:
    public_base_url: str | None
    checked_at: str
    checks: list[Check]

    @property
    def ok(self) -> bool:
        return all(c.status == "ok" for c in self.checks)

    def as_dict(self) -> dict[str, Any]:
        return {**asdict(self), "ok": self.ok}


Resolver = Callable[[str], list[str]]
Fetch = Callable[[str, dict[str, str]], httpx.Response]


def resolve(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    return list(dict.fromkeys(str(info[4][0]) for info in infos))


def fetch(url: str, headers: dict[str, str]) -> httpx.Response:
    # No environment proxy: the check is about the route from this server
    # to its own public address. TLS is verified as a client would.
    with httpx.Client(
        timeout=HTTP_TIMEOUT_SECONDS, follow_redirects=False, trust_env=False
    ) as client:
        return client.get(url, headers=headers)


def _failure_reason(exc: Exception) -> str:
    text = str(exc).lower()
    if isinstance(exc, httpx.TimeoutException):
        return "timeout"
    if "certificate" in text or "ssl" in text or "tls" in text:
        return "tls_failed"
    return "unreachable"


def run_checks(
    network: NetworkConfig,
    *,
    resolver: Resolver | None = None,
    fetcher: Fetch | None = None,
) -> NetworkReport:
    resolver = resolver or resolve
    fetcher = fetcher or fetch
    checks: list[Check] = []
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    base = network.public_base_url

    def skip_rest() -> NetworkReport:
        done = {c.name for c in checks}
        checks.extend(Check(n, "not_run") for n in CHECKS if n not in done)
        return NetworkReport(base, now, checks)

    if not base:
        checks.append(Check("address", "failed", "not_declared"))
        return skip_rest()
    checks.append(Check("address", "ok", detail={"url": base}))

    host = public_host(base)
    try:
        ipaddress.ip_address(host)
        checks.append(Check("dns", "ok", "ip_address"))
    except ValueError:
        try:
            addresses = resolver(host)
        except OSError:
            addresses = []
        if not addresses:
            checks.append(Check("dns", "failed", "unresolved", {"host": host}))
            return skip_rest()
        checks.append(Check("dns", "ok", detail={"addresses": ", ".join(addresses[:5])}))

    url = f"{base}/v1/livez"
    try:
        response = fetcher(url, {PROBE_HEADER: mint()})
    except Exception as exc:  # every transport failure is a result, never a crash
        checks.append(Check("reach", "failed", _failure_reason(exc), {"url": url}))
        return skip_rest()
    if response.status_code != 200:
        reason = "redirected" if 300 <= response.status_code < 400 else "bad_status"
        checks.append(
            Check("reach", "failed", reason, {"url": url, "status": str(response.status_code)})
        )
        return skip_rest()
    checks.append(Check("reach", "ok", detail={"url": url}))

    seen_header = response.headers.get(SEEN_HEADER)
    if not seen_header:
        checks.append(Check("identity", "failed", "not_this_silene"))
        return skip_rest()
    checks.append(Check("identity", "ok"))

    seen = parse_seen(seen_header)
    declared = public_scheme(base)
    if seen.get("scheme") != declared:
        checks.append(
            Check(
                "forwarded",
                "failed",
                "scheme_mismatch",
                {"declared": declared, "seen": seen.get("scheme", "?")},
            )
        )
    elif network.trusted_proxies and seen.get("via-trusted-proxy") != "yes":
        checks.append(Check("forwarded", "failed", "proxy_not_trusted"))
    else:
        checks.append(Check("forwarded", "ok", detail={"scheme": declared}))
    return NetworkReport(base, now, checks)


def save_report(path: Path, report: NetworkReport) -> None:
    from app.runtime_paths import write_private_file

    tmp = path.with_name(path.name + ".tmp")
    write_private_file(tmp, json.dumps(report.as_dict(), indent=2))
    tmp.replace(path)


def load_report(path: Path, public_base_url: str | None) -> dict[str, Any] | None:
    """The last report, if it was made for the address declared now."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("public_base_url") != public_base_url:
        return None
    return data
