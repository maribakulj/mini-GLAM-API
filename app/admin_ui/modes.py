"""Simple mode and expert mode of the console (spec V1 §5.1, decision I-36, lot L6-e).

The simple mode speaks the language of the collection: no ``index``,
``keyword``, ``DSL``, ``env var``, ``JSON`` or ``YAML``. The expert mode
keeps the advanced configuration, and is the only place of the technical
vocabulary: the expert configuration (the generic wizard for
Elasticsearch, OpenSearch and Solr), the configuration form, its history,
the field correspondence, the data imports form and the raw activity.

Each page belongs to one mode by its path; the navigation shows the two
groups apart, and every expert page says so at its top.
"""

from __future__ import annotations

from typing import NamedTuple

# Words the simple mode never shows (spec V1 §5.1, plan L6-e).
BANNED_SIMPLE_WORDS: tuple[str, ...] = ("index", "keyword", "DSL", "env var", "JSON", "YAML")

# The steps of the generic wizard: the expert configuration.
EXPERT_WIZARD_PATHS: tuple[str, ...] = (
    "/admin/ui/setup/backend",
    "/admin/ui/setup/discover",
    "/admin/ui/setup/source",
    "/admin/ui/setup/mapping",
    "/admin/ui/setup/security",
    "/admin/ui/setup/exposure",
    "/admin/ui/setup/keys",
    "/admin/ui/setup/test",
    "/admin/ui/setup/done",
    "/admin/ui/setup/publish",
    "/admin/ui/setup/start",
    "/admin/ui/setup/reset",
)

# The screens of the simple assistant (spec V1 §5.2, lot L6-f).
SIMPLE_SETUP_PATHS: tuple[str, ...] = (
    "/admin/ui/setup/welcome",
    "/admin/ui/setup/connect",
    "/admin/ui/setup/support-sheet",
    "/admin/ui/setup/support-sheet.txt",
    "/admin/ui/setup/sources",
)

EXPERT_PATHS: tuple[str, ...] = (
    *EXPERT_WIZARD_PATHS,
    "/admin/ui/config",
    "/admin/ui/mapping",
    "/admin/ui/imports",
    "/admin/ui/usage",
    "/admin/ui/help/expert",
)


class NavLink(NamedTuple):
    href: str
    key: str
    # Paths whose pages belong to this entry's section (``aria-current="true"``).
    section: tuple[str, ...] = ()


SIMPLE_NAV: tuple[NavLink, ...] = (
    NavLink("/admin/ui", "admin.nav.dashboard"),
    NavLink("/admin/ui/setup", "admin.nav.setup", SIMPLE_SETUP_PATHS),
    NavLink("/admin/ui/network", "admin.nav.network", ("/admin/ui/network",)),
    NavLink("/admin/ui/keys", "admin.nav.keys", ("/admin/ui/keys",)),
    NavLink("/admin/ui/maintenance", "admin.nav.maintenance", ("/admin/ui/maintenance",)),
    NavLink("/admin/ui/retire", "admin.nav.retire", ("/admin/ui/retire",)),
    NavLink("/admin/ui/help", "admin.nav.help"),
)

EXPERT_NAV: tuple[NavLink, ...] = (
    NavLink("/admin/ui/setup/backend", "admin.nav.expert_setup", EXPERT_WIZARD_PATHS),
    NavLink("/admin/ui/config", "admin.nav.config"),
    NavLink("/admin/ui/config/history", "admin.nav.history"),
    NavLink("/admin/ui/mapping", "admin.nav.mapping", ("/admin/ui/mapping",)),
    NavLink("/admin/ui/imports", "admin.nav.imports", ("/admin/ui/imports",)),
    NavLink("/admin/ui/usage", "admin.nav.usage", ("/admin/ui/usage",)),
    NavLink("/admin/ui/help/expert", "admin.nav.expert_help"),
)


def is_expert(path: str) -> bool:
    """Whether the page at ``path`` belongs to the expert mode."""
    return any(path == p or path.startswith(p + "/") for p in EXPERT_PATHS)


def nav_current(link: NavLink, path: str) -> str | None:
    """``aria-current`` of ``link`` on the page at ``path``: ``page``, ``true`` or none."""
    if path == link.href:
        return "page"
    if any(path == p or path.startswith(p + "/") for p in link.section):
        return "true"
    return None
