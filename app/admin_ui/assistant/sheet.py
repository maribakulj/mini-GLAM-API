"""The support sheet (spec V1 §5.3, INS-13).

When screen 1 cannot go on (software not recognised, a password asked,
a version not tested, software without a simple path), the operator gets
a sheet for the person who runs the source: the software recognised and
its probable version, the interface to enable and the minimal access to
grant, from the registry's profile (its preferred interface and the
credentials it asks), and the address to send back. In the operator's
language, as a printable page and as a text file.

Never a secret: the address is the one detection normalised (no user,
password, query string or fragment, cut again here), and nothing of the
configuration, the keys or the environment is read.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from urllib.parse import urlsplit, urlunsplit

from app.admin_ui.assistant.state import Found

PROTOCOLS = (
    "es_rest",
    "solr_rest",
    "oai_pmh",
    "sru",
    "rest_json",
    "graphql",
    "file",
    "sqlite_fts5",
)
CREDENTIALS = ("anonymous_preferred", "anonymous_only", "basic_or_bearer", "none")
# Profiles whose interface needs more than the protocol's text: how to
# turn it on in that software, and what not to use instead.
PRODUCT_INTERFACES = frozenset({"koha"})
REASONS = (
    "unknown",
    "auth_required",
    "unsupported_version",
    "not_supported",
    "expert",
    "expert_sru",
    "unsafe_version",
    "version_unknown",
)


@dataclass(frozen=True)
class Sheet:
    """What the sheet says: each ``*_key`` names a text of the catalogue."""

    address: str
    product: str | None
    version: str | None
    reason: str
    interface_key: str
    access_key: str
    tested: str | None
    silene_version: str
    day: str


def clean_address(address: str) -> str:
    """``address`` without user, password, query or fragment (belt and braces)."""
    try:
        parts = urlsplit(address)
    except ValueError:
        return ""
    host = parts.hostname or ""
    if not host or parts.scheme not in {"http", "https"}:
        return ""
    try:
        port = parts.port
    except ValueError:
        port = None
    netloc = f"[{host}]" if ":" in host else host
    if port is not None:
        netloc = f"{netloc}:{port}"
    return urlunsplit((parts.scheme, netloc, parts.path, "", ""))


def _reason(found: Found) -> str:
    if found.route == "expert":
        return "expert_sru" if found.product == "sru" else "expert"
    return found.reason if found.reason in REASONS else "unknown"


def build(found: Found, *, today: date | None = None) -> Sheet:
    """The sheet for what screen 1 found."""
    from app import __version__
    from app.connectors.registry import load_registry

    entry = load_registry().get(found.product or "")
    protocol = credentials = "unknown"
    tested: str | None = None
    label: str | None = None
    if entry is not None:
        interface = entry.interfaces[0]
        protocol = interface.protocol if interface.protocol in PROTOCOLS else "unknown"
        if entry.id in PRODUCT_INTERFACES:
            # Koha: how to enable OAI-PMH, and why not SRU (I-41).
            protocol = entry.id
        credentials = interface.credentials if interface.credentials in CREDENTIALS else "unknown"
        lines = sorted({v.line for v in entry.qualification.tested_versions})
        tested = ", ".join(lines) or None
        label = entry.label
    elif found.reason == "auth_required":
        credentials = "anonymous_preferred"
    return Sheet(
        address=clean_address(found.address),
        product=label,
        version=found.version,
        reason=_reason(found),
        interface_key=f"assistant.sheet.interface.{protocol}",
        access_key=f"assistant.sheet.access.{credentials}",
        tested=tested,
        silene_version=__version__,
        day=(today or date.today()).isoformat(),
    )


def text(sheet: Sheet, t: Callable[[str], str]) -> str:
    """The sheet as a plain text file, in the language of ``t``."""
    unknown = t("assistant.sheet.unknown")
    lines = [
        t("assistant.sheet.title"),
        "=" * len(t("assistant.sheet.title")),
        "",
        t("assistant.sheet.lead"),
        "",
        f"{t('assistant.sheet.why')}: {t('assistant.sheet.reason.' + sheet.reason)}",
        f"{t('assistant.sheet.address')}: {sheet.address or unknown}",
        f"{t('assistant.sheet.software')}: {sheet.product or unknown}",
        f"{t('assistant.sheet.version')}: {sheet.version or unknown}",
    ]
    if sheet.tested:
        lines.append(f"{t('assistant.sheet.tested')}: {sheet.tested}")
    lines += [
        "",
        f"{t('assistant.sheet.interface')}:",
        f"  {t(sheet.interface_key)}",
        "",
        f"{t('assistant.sheet.access')}:",
        f"  {t(sheet.access_key)}",
        "",
        f"{t('assistant.sheet.ask')}:",
        f"  {t('assistant.sheet.ask.body')}",
        "",
        f"{t('assistant.sheet.never')}",
        "",
        f"{t('assistant.system.version_value').replace('{version}', sheet.silene_version)} - {sheet.day}",
        "",
    ]
    return "\n".join(lines)
