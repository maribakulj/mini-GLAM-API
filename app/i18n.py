"""Minimal i18n (Sprint 29 + Sprint 30).

The target audience of Silene (Koha, PMB, AtoM, Mnesys, Ligeo
deployments) includes a large francophone user base — we need the
landing page and the admin UI to speak French without pulling a
full Babel / gettext toolchain.

This module ships a tiny in-memory catalogue with two languages
(``en`` default, ``fr``) and a resolver that inspects, in order:

1. ``?lang=`` query parameter (operator intent, always wins);
2. ``silene_lang`` cookie (remembered preference);
3. ``Accept-Language`` request header (browser defaults);
4. ``AppConfig.default_language`` (Sprint 30: deployment-wide pick
   chosen once by the admin in the setup wizard or config screen);
5. ``SILENE_DEFAULT_LANG`` environment variable (ops preset);
6. ``en`` as a last resort.

Strings are accessed by key via :func:`translator` which returns a
callable the Jinja templates (or route handlers) can invoke as
``t("landing.hero.title")``. Unknown keys fall back to English and,
if still missing, return the key itself so the page never crashes on
a typo.
"""

from __future__ import annotations

import logging

from starlette.requests import Request

from app.env import env_str

logger = logging.getLogger("silene.i18n")


DEFAULT_LANG = "en"
SUPPORTED_LANGS: tuple[str, ...] = ("en", "fr")
LANG_COOKIE = "silene_lang"


# ---------------------------------------------------------------------------
# Catalogues
# ---------------------------------------------------------------------------

# Kept as plain dicts so operators without Python experience can read the
# file and spot missing translations. Key naming convention:
# ``<surface>.<section>.<role>`` (surface ∈ landing / admin / errors).
EN: dict[str, str] = {
    # Landing — hero
    "landing.hero.title": "The heritage API for institutions without an IT team.",
    "landing.hero.lead": (
        "Silene publishes your library, museum or archive catalogue as a "
        "clean, standards-compliant public API — set up through a step-by-step "
        "wizard, no code required. Import from OAI-PMH, LIDO, MARC, MARCXML, "
        "EAD or CSV; expose Dublin Core back out as an OAI-PMH provider; "
        "serve IIIF manifests, search, facets, and structured records on a "
        "fixed public schema."
    ),
    "landing.cta.setup": "Start the setup wizard",
    "landing.cta.console": "Open the admin console",
    # Landing — status card
    "landing.status.heading": "Status",
    "landing.status.service": "Service",
    "landing.status.backend": "Backend",
    "landing.status.online": "online",
    "landing.status.reachable": "reachable",
    "landing.status.unreachable": "unreachable",
    # Landing — cards
    "landing.card.public_api.heading": "Public API",
    "landing.card.oai.heading": "OAI-PMH provider",
    "landing.card.oai.body": (
        "Aggregators (Europeana, Gallica, Isidore, BASE) can harvest this deployment directly:"
    ),
    # Landing — sections
    "landing.who.heading": "Who is Silene for?",
    "landing.who.body": (
        "It is built for the people who actually curate heritage collections "
        "— archivists, librarians, museum registrars — and who do not have a "
        "software engineer on call. You run one binary, open the wizard, fill "
        "a few fields, and your collection is live on the web with all the "
        "right content-negotiation, rate-limiting and audit logging a GLAM "
        "institution needs."
    ),
    "landing.profiles.heading": "Three collection profiles, one public schema",
    "landing.importers.heading": "Nine importers, no custom scripts",
    "landing.importers.schedule": (
        "Every source can be scheduled (hourly / every 6 h / daily / weekly) "
        "so the catalogue refreshes itself — no cron job to maintain."
    ),
    "landing.not.heading": "What Silene is not",
    "landing.next.heading": "Next steps",
    # Landing — nav + footer
    "landing.nav.home": "Home",
    "landing.nav.console": "Open the console",
    "landing.nav.oai": "OAI endpoint",
    "landing.nav.openapi": "OpenAPI",
    "landing.nav.about": "About",
    "landing.footer.tagline": "heritage API for non-technical operators",
    # Landing — /about
    "about.heading": "About Silene",
    "about.intro": (
        "Silene started as a thin façade over Elasticsearch for heritage "
        "institutions. After a full product review it grew into a complete "
        "publication layer that ingests the file and protocol formats every "
        "SIGB, DAMS and archive CMS actually exports, republishes through a "
        "clean public API and an OAI-PMH provider, and lets non-technical "
        "operators drive the whole flow from a browser."
    ),
    "about.principles.heading": "Design principles",
    "about.principles.zero_it": (
        "Zero IT required. Every install decision is a form field in the "
        "admin wizard. No configuration file to edit, no container "
        "orchestration, no cron."
    ),
    "about.principles.boring_deps": (
        "Dependencies stay boring. FastAPI + Pydantic + httpx + stdlib XML / "
        "CSV. No pymarc, no lxml, no openpyxl, no APScheduler, no message "
        "broker — everything in a single Python process."
    ),
    "about.principles.standards": (
        "Standards out of the box. OAI-PMH in and out, IIIF manifest "
        "passthrough, Dublin Core / LIDO / MARC / EAD mappers, Linked Data "
        "search responses. Aggregators can harvest you the day you install."
    ),
    "about.principles.no_lock_in": (
        "No scare tactics, no vendor lock-in. No Apple Developer fee, no "
        "Authenticode cert, no SaaS control plane. You own the binary, the "
        "configuration, the database and the data."
    ),
    "about.fits.heading": "How it fits together",
    "about.links.heading": "Links",
    # Language switcher — always show both labels in their own language
    # so users can find their own without knowing the current one.
    "lang.en": "English",
    "lang.fr": "Français",
    "lang.switch_to": "Switch language",
    # Admin shell (Sprint 30)
    "admin.title": "Silene Admin",
    "admin.signed_in_as": "Signed in as",
    "admin.nav.dashboard": "Dashboard",
    "admin.nav.setup": "Setup wizard",
    "admin.nav.config": "Configuration",
    "admin.nav.mapping": "Mapping",
    "admin.nav.keys": "API keys",
    "admin.nav.imports": "Data imports",
    "admin.nav.usage": "Recent activity",
    "admin.nav.help": "Help",
    "admin.nav.sign_out": "Sign out",
    "admin.nav.sign_out_everywhere": "Sign out everywhere",
    "admin.nav.lang_switch": "Switch language",
    "admin.nav.label": "Administration",
    "admin.skip_to_content": "Skip to content",
    "admin.setup.steps": "Setup steps",
    # Imports dashboard (Sprint 30)
    "imports.page.title": "Data imports",
    "imports.page.help": (
        "Connect your library, museum or archive catalogue to Silene "
        "through an OAI-PMH endpoint or a file. The importer copies the "
        "records into Silene's own store, never into your source; the "
        "public API serves them once the configuration reads that copy."
    ),
    "imports.add.heading": "Add an import source",
    "imports.add.label": "Label",
    "imports.add.label_help": "A human-readable name. Shown in the dashboard and logs.",
    "imports.add.kind": "Importer kind",
    "imports.add.submit": "Add source",
    "imports.add.schedule": "Run schedule",
    "imports.add.schedule.manual": "Manual only (run via the button below)",
    "imports.add.schedule.hourly": "Every hour",
    "imports.add.schedule.6h": "Every 6 hours",
    "imports.add.schedule.daily": "Once a day",
    "imports.add.schedule.weekly": "Once a week",
    "imports.table.label": "Label",
    "imports.table.endpoint": "Endpoint",
    "imports.table.prefix": "Prefix",
    "imports.table.set": "Set",
    "imports.table.profile": "Profile",
    "imports.table.schedule": "Schedule",
    "imports.table.last_run": "Last run",
    "imports.table.next_run": "Next run",
    "imports.table.actions": "Actions",
    "imports.table.run_now": "Run now",
    "imports.table.delete": "Delete",
    "imports.table.empty": "No sources yet. Add one above.",
    # Simple Omeka S assistant (lot L4-d)
    "omeka.title": "Put Silene in front of your Omeka S site",
    "omeka.steps": "Steps",
    "omeka.lead": (
        "Four steps: the address of your site, the information to show, a copy of your "
        "public items, then publication. Silene only reads what your site shows to "
        "every visitor, and never changes anything in it."
    ),
    "omeka.step.address": "1. Address",
    "omeka.step.fields": "2. Information to show",
    "omeka.step.copy": "3. Copy",
    "omeka.step.publish": "4. Publication",
    "omeka.back.setup": "Back to the setup wizard",
    "omeka.back.address": "Back to the address",
    "omeka.back.dashboard": "Back to the dashboard",
    "omeka.resume": "You have already started with this site:",
    "omeka.resume.link": "Continue where you were",
    "omeka.address.label": "Address of your Omeka S site",
    "omeka.address.help": (
        "The address you open in a browser, for example https://collections.example.org"
        " or https://collections.example.org/s/my-site. The address of its API, ending "
        "in /api, works too."
    ),
    "omeka.address.submit": "Check this address",
    "omeka.detected.confirmed": "Your site is recognised as Omeka S.",
    "omeka.detected.probable": (
        "Your site looks like Omeka S, but it does not say which version it runs."
    ),
    "omeka.detected.address": "Site address",
    "omeka.detected.version": "Version",
    "omeka.detected.unknown_version": "unknown",
    "omeka.detected.reads": (
        "Silene will read its public items and their public values only: never a "
        "private item or value, never a media file, never anything behind a password."
    ),
    "omeka.detected.next": "Continue with this site",
    "omeka.fields.title": "Which information should the public see?",
    "omeka.fields.help": (
        "Nothing is shown until you tick it. Every record keeps its identifier and its "
        "type. The public can also search the information you show."
    ),
    "omeka.fields.sampled": "Proposed from {count} public items of your site.",
    "omeka.fields.invalid": "{count} of these items could not be read: they would be set aside.",
    "omeka.fields.show": "Show to the public",
    "omeka.fields.category.profile_verified": "found where Omeka S keeps it",
    "omeka.fields.category.strong_heuristic": "recognised from its values",
    "omeka.fields.undecided": (
        "Silene could not decide where your site keeps the following information (the "
        "Mapping page lets an expert choose):"
    ),
    "omeka.fields.missing": "Not found in your site:",
    "omeka.fields.none": "Silene found no information it can propose to show from your site.",
    "omeka.fields.examples": "Examples from your site",
    "omeka.fields.retry": "Try this step again",
    "omeka.fields.before": "In Omeka S",
    "omeka.fields.after": "In the public API, once shown",
    "omeka.fields.submit": "Save and copy my site",
    "omeka.copy.title": "Copy of your public items",
    "omeka.copy.help": (
        "Silene keeps its own copy of what your site shows to every visitor. The public"
        " API answers from this copy, never from your site, and your site is never "
        "changed."
    ),
    "omeka.copy.none": "No copy has run yet.",
    "omeka.copy.running": "The copy is running.",
    "omeka.copy.refresh": "Show the progress",
    "omeka.copy.done": "The copy is ready.",
    "omeka.copy.outdated": (
        "The information to show changed since the last copy: your site must be copied again."
    ),
    "omeka.copy.paused": (
        "The copy is paused or was interrupted. Resume or cancel it from this page:"
    ),
    "omeka.copy.failed": "The copy did not finish, and nothing was published.",
    "omeka.copy.unactivated": (
        "Your site was read, but the copy could not be put in service, and nothing was "
        "published. Run the copy again."
    ),
    "omeka.copy.reference": "Reference for support",
    "omeka.copy.read": "Items read",
    "omeka.copy.accepted": "Items copied",
    "omeka.copy.excluded": "Items left out",
    "omeka.copy.invalid": "Items set aside (unreadable)",
    "omeka.copy.again": "Run the copy",
    "omeka.copy.next": "Go to publication",
    "omeka.copy.back": "Change the information to show",
    "omeka.publish.title": "Publication",
    "omeka.publish.summary": "{count} items are ready to publish from",
    "omeka.publish.fields": "Information shown:",
    "omeka.publish.access": "Who may use the API?",
    "omeka.publish.private": (
        "Only you, with a key that has preview access. Recommended until you have "
        "checked the results."
    ),
    "omeka.publish.partners": "Partners, each with their own key.",
    "omeka.publish.public": "Everyone, without a key.",
    "omeka.publish.submit": "Publish",
    "omeka.publish.to_copy": "The copy is not ready yet: follow it here.",
    "omeka.published.title": "Your collection is published",
    "omeka.published.status.private": "Published privately: only keys with preview access see it.",
    "omeka.published.status.partners": "Published for partners: every call needs a key.",
    "omeka.published.status.public": "Published for everyone.",
    "omeka.published.try": "Try it:",
    "omeka.published.record": "One record",
    "omeka.published.search": "A search (add your words at the end)",
    "omeka.published.key.private": (
        "To try it, create a key with preview access and send it with each call:"
    ),
    "omeka.published.key.partners": "Each partner needs a key:",
    "omeka.published.local": (
        "Your API works on this computer. It is not reachable from the Internet until "
        "this computer is published on the network."
    ),
    "omeka.published.refresh": (
        "Silene copies your site again at least once a day to keep what is public up to"
        " date; if a copy cannot run in time, publication is suspended rather than out "
        "of date."
    ),
    "omeka.landing.title": "Do you have an Omeka S site?",
    "omeka.landing.body": (
        "A short path puts Silene in front of it: its address, the information to show,"
        " then publication."
    ),
    "omeka.landing.link": "Use the Omeka S assistant",
    "omeka.error.not_omeka_s": (
        "This address does not answer as an Omeka S site. Check it: it is the address "
        "you open in a browser to see your collections."
    ),
    "omeka.error.not_omeka_s.auth_required": (
        "This address asks for a password. Silene only reads what an Omeka S site shows"
        " to every visitor: give the public address of your site."
    ),
    "omeka.error.not_omeka_s.other": (
        "This address answers as {product}, not as Omeka S. The expert setup wizard "
        "handles other kinds of sources."
    ),
    "omeka.error.not_omeka_s.unsupported": (
        "This site runs Omeka S {version}, a version Silene has not been qualified "
        "with: the assistant accepts Omeka S {tested}."
    ),
    "omeka.error.invalid_parameter.address": (
        "This address is not valid. Type it as your browser shows it, without a "
        "password and without anything after a question mark."
    ),
    "omeka.error.invalid_parameter.show": (
        "Choose at least one piece of information to show, among those offered."
    ),
    "omeka.error.invalid_parameter.access": "Choose who may use the API.",
    "omeka.error.publication_in_service": (
        "Silene already publishes a collection. This assistant sets up a first "
        "publication and never replaces the one in service."
    ),
    "omeka.error.publication_suspended": (
        "Publication is suspended (emergency stop). This assistant does not lift a "
        "suspension: once its cause is dealt with, use Resume publication on the dashboard."
    ),
    "omeka.error.other_sources_declared": (
        "Silene already has other sources. This assistant sets up a single Omeka S "
        "site: use the Data imports and Mapping pages instead."
    ),
    "omeka.error.imports_unavailable": (
        "This site is not set up in Silene yet: start again from the address."
    ),
    "omeka.error.not_found": "This site is not set up in Silene: start again from the address.",
    "omeka.error.backend_unavailable": (
        "Your Omeka S site did not answer as expected. Check that it is online, then try again."
    ),
    "omeka.error.bad_gateway": (
        "Your Omeka S site did not answer as expected. Check that it is online, then try again."
    ),
    "omeka.error.source_changed": (
        "Your site changed while Silene read it, so this copy could not be trusted. "
        "Nothing already published was changed: run the copy again."
    ),
    "omeka.error.source_busy": (
        "A copy of this site is already running, or can resume: wait for it, or resume "
        "or cancel it from the Data imports page."
    ),
    "omeka.error.sync_pending": (
        "The copy of your site with the information you chose is not finished yet."
    ),
    "omeka.error.mirror_empty": "Your site shows no public item: there is nothing to publish.",
    "omeka.error.mapping_invalid": (
        "Some of this information cannot be read from your site as proposed: choose again."
    ),
    "omeka.error.visibility_undeclared": (
        "Silene does not know which items are public, so nothing can be copied: start "
        "again from the address."
    ),
    "omeka.error.visibility_stale": (
        "The last copy is too old to prove what is public: run the copy again."
    ),
    "omeka.error.interrupted": (
        "Silene stopped during the copy: resume or cancel it from the Data imports page."
    ),
    "omeka.error.empty_generation": (
        "Your site returned no public item this time: the copy already published is kept."
    ),
    "omeka.error.mirror_full": "Your site holds more items than this installation accepts.",
    "omeka.error.full_only": "An Omeka S site is always copied in full.",
    "omeka.error.cancelled": "The copy was cancelled.",
    "omeka.error.projection_changed": (
        "The information to show changed during the copy: run it again."
    ),
    "omeka.error.conflict": (
        "The configuration changed in the meantime: reload the page and try again."
    ),
    "omeka.error.internal_error": (
        "Something unexpected went wrong, and nothing was published. Try again; if it "
        "persists, the server logs say more."
    ),
    "omeka.field.title": "Title",
    "omeka.field.description": "Description",
    "omeka.field.creators": "Creators",
    "omeka.field.contributors": "Contributors",
    "omeka.field.subjects": "Subjects",
    "omeka.field.keywords": "Keywords",
    "omeka.field.languages": "Languages",
    "omeka.field.date.display": "Date",
    "omeka.field.rights.label": "Rights",
    "omeka.field.collection.label": "Collection",
    "omeka.field.timestamps.updated_at": "Last change in Omeka S",
    "omeka.field.holding_institution.label": "Holding institution",
    # Network assistant (spec V1 §4.2, decision I-13)
    "admin.nav.network": "Network",
    "network.title": "Public address",
    "network.lead": (
        "Tell Silene the address the public will use, and whether a reverse proxy "
        "(Caddy, nginx, Apache) sits in front of it. Silene does not obtain "
        "certificates, open ports or change the firewall: you install the proxy, "
        "with the configuration shown below."
    ),
    "network.state.title": "State",
    "network.state.not_declared": (
        "No public address declared: Silene answers on any address. Fine on a "
        "workstation, not on a server."
    ),
    "network.state.local_only": "Ready locally, external publication not validated.",
    "network.state.external_verified": "Public address checked from this server.",
    "network.state.address": "Public address:",
    "network.warn.http": (
        "This address is not HTTPS: keys and data travel in clear. Use HTTPS on "
        "anything reachable from outside your institution."
    ),
    "network.warn.hsts": (
        "This HTTPS address makes Silene send HSTS for one year: browsers that came "
        "once will refuse this name over plain HTTP until then. Going back to an "
        "http address would lock those returning visitors out for a year."
    ),
    "network.warn.trust_everyone": (
        "Every peer is trusted to tell the client's address (*): only safe if nothing "
        "but the proxy can reach Silene."
    ),
    "network.form.title": "Declaration",
    "network.form.url": "Public address",
    "network.form.url.help": (
        "Scheme and name only, e.g. https://collections.example.org. Links Silene "
        "generates (OAI-PMH, console) use it; other names are refused."
    ),
    "network.form.proxy": "Is there a reverse proxy in front of Silene?",
    "network.form.proxy.yes": "Yes, a reverse proxy forwards requests to Silene (recommended)",
    "network.form.proxy.no": "No, the public reaches Silene directly (HTTP only)",
    "network.form.trusted": "Address of the reverse proxy",
    "network.form.trusted.help": (
        "As Silene sees it: 127.0.0.1 when the proxy runs on this server, or its IP "
        "address or network (10.0.0.0/8). Only these may tell Silene the client's "
        "address and whether HTTPS was used."
    ),
    "network.form.hosts": "Other host names (optional)",
    "network.form.hosts.help": (
        "Further names Silene answers to from anywhere, separated by commas. The "
        "public address is always answered; localhost only from this server itself, "
        "never through a proxy (list it here for a published Docker port)."
    ),
    "network.form.https": (
        "HTTPS: Silene does not serve HTTPS itself. With an https address, the reverse "
        "proxy holds the certificate (Caddy obtains one automatically); Silene then "
        "sends HSTS and keeps its cookies HTTPS-only."
    ),
    "network.form.submit": "Save",
    "network.saved": "Declaration saved and applied. Run the checks below.",
    "network.error.public_base_url": (
        "Enter the public address, e.g. https://collections.example.org."
    ),
    "network.error.trusted_proxies": (
        "Enter the address of the reverse proxy (127.0.0.1 when it runs on this server)."
    ),
    "network.error.allowed_hosts": (
        "The address you are using to reach this console would be refused. Open the "
        "console through the public address or an SSH tunnel (http://127.0.0.1:<port>), "
        "or add this host name to the other host names (a published Docker port does "
        "not count as this server)."
    ),
    "network.error.network": "This declaration is refused by the configuration.",
    "network.error.reason.tls": (
        "The public address is https, but Silene does not terminate TLS: declare the "
        "reverse proxy that does."
    ),
    "network.error.reason.cookie": (
        "The public address is https: the console's session cookie must then be marked secure."
    ),
    "network.error.reason.path": (
        "The public address must not carry a path: Silene is published at the root of its address."
    ),
    "network.error.reason.host": "The host name of the public address is not valid.",
    "network.error.reason.address": (
        "The public address must be an http(s) address such as "
        "https://collections.example.org, without credentials, query or fragment."
    ),
    "network.error.reason.proxies": (
        "An address of the reverse proxy is not an IP address or a network (such as "
        "127.0.0.1 or 10.0.0.0/8); * stands alone."
    ),
    "network.error.reason.hosts": (
        "An extra host name must be a name such as collections.example.org or "
        "*.example.org, without scheme or port."
    ),
    "network.error.upstream": "The listening address must be host:port, e.g. 127.0.0.1:8000.",
    "network.check.title": "Checks",
    "network.check.lead": (
        "Run from this server: name resolution, then a request to "
        "<public address>/v1/livez through the proxy, and what Silene saw of it."
    ),
    "network.check.submit": "Run the checks",
    "network.check.at": "Last run:",
    "network.check.col.check": "Check",
    "network.check.col.result": "Result",
    "network.check.col.detail": "Detail",
    "network.check.address": "Public address declared",
    "network.check.dns": "Name resolves (DNS)",
    "network.check.reach": "Silene answers at the public address",
    "network.check.identity": "The answer comes from this Silene",
    "network.check.forwarded": "Proxy headers seen as expected",
    "network.result.ok": "Passed",
    "network.result.failed": "Failed",
    "network.result.not_run": "Not run",
    "network.reason.not_declared": "No public address is declared.",
    "network.reason.ip_address": "An IP address: no name to resolve.",
    "network.reason.unresolved": "The name does not resolve from this server: check the DNS record.",
    "network.reason.unreachable": (
        "Nothing answers at this address from this server: check the proxy, the "
        "firewall and the port."
    ),
    "network.reason.timeout": "No answer within 5 seconds.",
    "network.reason.tls_failed": (
        "The HTTPS certificate was refused: it is missing, expired or for another name."
    ),
    "network.reason.redirected": (
        "The address redirects elsewhere: declare the final address (often https)."
    ),
    "network.reason.bad_status": "The address answers with an error instead of Silene's liveness.",
    "network.reason.not_this_silene": (
        "Something answers, but not this Silene: the proxy forwards to another "
        "server, or drops Silene's headers."
    ),
    "network.reason.scheme_mismatch": (
        "Silene did not see the declared scheme: the proxy does not send "
        "X-Forwarded-Proto, or its address is not the one declared."
    ),
    "network.reason.proxy_not_trusted": (
        "The request reached Silene from an address that is not the declared proxy."
    ),
    "network.snippets.title": "Reverse proxy configuration",
    "network.snippets.lead": (
        "Copy one of these on the proxy server. Each keeps the console off the "
        "public address: reach it through an SSH tunnel or a VPN."
    ),
    "network.snippets.upstream": "Silene listens on",
    "network.snippets.refresh": "Update",
    "network.snippets.caddy": "Caddy (certificate obtained automatically)",
    "network.snippets.nginx": "nginx",
    "network.snippets.apache": "Apache httpd",
    # Configuration history (lot L6-b, OPS-01, decisions I-31 and I-32)
    "admin.nav.history": "History",
    "admin.nav.maintenance": "Maintenance",
    "history.title": "Configuration history",
    "history.lead": (
        "Each change of the configuration is a revision, kept with its date, its "
        "author and its reason. Going back to a revision writes a new one with its "
        "content: the publication stays as it is now (published, suspended or "
        "unpublished), and a revision that would expose more asks you to confirm it."
    ),
    "history.applied": "Revision {revision} is now active.",
    "history.active": "active",
    "history.reason": "Reason (optional)",
    "history.rollback": "Go back to it",
    "history.rollback.label": "Go back to the content of revision {revision}",
    "history.revisions.title": "Revisions",
    "history.revisions.caption": "Configuration revisions, newest first",
    "history.revisions.none": "No revision yet: the first change of the configuration writes one.",
    "history.revisions.keep": "The last {keep} revisions are kept.",
    "history.col.revision": "Revision",
    "history.col.date": "Date (UTC)",
    "history.col.origin": "Origin",
    "history.col.publication": "Publication",
    "history.col.key": "Key",
    "history.col.reason": "Reason",
    "history.col.action": "Action",
    "history.origin.init": "Initial configuration",
    "history.origin.legacy": "Configuration file of an earlier version",
    "history.origin.seed": "Declared configuration file",
    "history.origin.import": "Import",
    "history.origin.change": "Change",
    "history.origin.rollback": "Back to revision",
    "history.origin.restore": "Restore",
    "history.seed.title": "Declared configuration file",
    "history.seed.short": "the declared file",
    "history.seed.none": "No configuration file is declared for this installation.",
    "history.seed.imported": "The declared configuration file is the one last imported:",
    "history.seed.changed": (
        "The declared configuration file has changed since it was last imported. It is "
        "not applied until you import it:"
    ),
    "history.seed.unreadable": "The declared configuration file cannot be read:",
    "history.seed.import": "Import the declared file",
    "history.confirm.title": "Confirm a wider exposure",
    "history.confirm.lead": (
        "This configuration exposes more than the active one on these points. Apply it "
        "only if that is intended."
    ),
    "history.confirm.pair": "From the active revision {active} to {target}.",
    "history.confirm.submit": "Apply it anyway",
    "history.confirm.cancel": "Cancel",
    "history.axis.access_mode": "Access mode (who may read)",
    "history.axis.scope": "Published collections or visibility",
    "history.axis.fields": "Published fields and their uses",
    "history.axis.anonymous_capabilities": "What anonymous callers may do",
    "history.axis.oai": "OAI-PMH harvesting",
    "history.axis.source": "Source (connector, address, index or credentials)",
    "history.axis.other": "Other settings",
    "history.error.conflict": (
        "The configuration changed meanwhile: check the revisions again and retry."
    ),
    "history.error.seed_not_declared": "No configuration file is declared.",
    "history.error.target_unservable": (
        "This revision cannot be served as the publication is now: suspend or unpublish first."
    ),
    "history.error.revision_unreadable": "This revision is not valid for this version.",
    "history.error.invalid": "The confirmation sent is not valid: try again.",
    "maintenance.title": "Maintenance: backups and restores",
    "maintenance.lead": (
        "A backup holds the configuration revisions, the state (keys as fingerprints, "
        "sources, jobs) and, unless left out, the mirror. It never holds a secret: the "
        "source's credentials are asked again after a restore on another installation."
    ),
    "maintenance.created": "Backup started (job {job}); it appears below once written.",
    "maintenance.verified": "{name}: every part matches its checksum.",
    "maintenance.deleted": "{name} was deleted.",
    "maintenance.unreadable": "unreadable",
    "maintenance.kind.manual": "Manual",
    "maintenance.kind.automatic": "Automatic",
    "maintenance.kind.pre_restore": "before a restore",
    "maintenance.col.name": "Backup",
    "maintenance.col.kind": "Kind",
    "maintenance.col.date": "Date (UTC)",
    "maintenance.col.size": "Size",
    "maintenance.col.actions": "Actions",
    "maintenance.download": "Download",
    "maintenance.download.label": "Download {name}",
    "maintenance.verify": "Verify",
    "maintenance.verify.label": "Verify {name}",
    "maintenance.delete": "Delete",
    "maintenance.delete.label": "Delete {name}",
    "maintenance.restore.action": "Restore",
    "maintenance.restore.label": "Restore {name}",
    "maintenance.backups.title": "Backups",
    "maintenance.backups.caption": "Backups of this installation, newest first",
    "maintenance.backups.none": "No backup yet.",
    "maintenance.backups.directory": (
        "Backups are kept in this folder; to restore an archive made elsewhere, copy it "
        "there (its name starting with manual-):"
    ),
    "maintenance.create.title": "Back up now",
    "maintenance.create.lead": (
        "Silene keeps on serving meanwhile. A manual backup is never deleted by Silene: "
        "download it, keep it elsewhere, and delete it here when you no longer need it."
    ),
    "maintenance.create.label": "A word in its name (optional)",
    "maintenance.create.mirror": "Include the published records (mirror)",
    "maintenance.create.submit": "Back up now",
    "maintenance.restore.title": "Restore",
    "maintenance.restore.none": "No restore is prepared.",
    "maintenance.restore.pending": (
        "The restore of {name} (prepared {date}) is applied when Silene starts again. "
        "The publication will then be suspended until you resume it."
    ),
    "maintenance.restore.undo": "The present state was backed up first: {name}.",
    "maintenance.restore.cancel": "Cancel this restore",
    "maintenance.restore.prepared": (
        "The restore of {name} is ready: it is applied when Silene starts again."
    ),
    "maintenance.restore.cancelled": "The restore was cancelled; nothing was changed.",
    "maintenance.restore.last": "Last restore: {name} on {date} (publication: {status}).",
    "maintenance.restart": "Restart Silene now",
    "maintenance.restart.manual": (
        "Nothing here would start Silene again by itself: stop it, then start it, "
        "with the command of your installation, for example:"
    ),
    "maintenance.restart.manual.cli": "stop it (Ctrl+C), then run",
    "maintenance.restarting.title": "Silene is restarting",
    "maintenance.restarting.lead": (
        "The restore is applied while Silene starts again. Sign in again in a moment: "
        "the sessions of the restored state are those of the backup."
    ),
    "maintenance.restarting.login": "Sign in again",
    "maintenance.failed.lead": (
        "The restore of {name} failed twice and was abandoned on {date}: the previous "
        "state is kept."
    ),
    "maintenance.failed.acknowledge": "I have read this",
    "maintenance.failed.cleared": "The incident was cleared.",
    "maintenance.confirm.restore.title": "Restore this backup?",
    "maintenance.confirm.restore.lead": "Restoring {name} replaces the data of this installation:",
    "maintenance.confirm.restore.replaced": (
        "the configuration, the keys, the sources and the published records become those "
        "of the backup;"
    ),
    "maintenance.confirm.restore.backup": "the present state is backed up first;",
    "maintenance.confirm.restore.suspended": (
        "the publication is suspended after the restore, until you check and resume it;"
    ),
    "maintenance.confirm.restore.next_start": "it is applied when Silene starts again.",
    "maintenance.confirm.restore.credentials": (
        "the source's credentials are not in the backup: enter them again if asked."
    ),
    "maintenance.confirm.restore.submit": "Prepare the restore",
    "maintenance.confirm.delete.title": "Delete this backup?",
    "maintenance.confirm.delete.lead": "{name} will be deleted for good.",
    "maintenance.confirm.delete.submit": "Delete it",
    "maintenance.confirm.cancel": "Cancel",
    "maintenance.retention.title": "Retention and disk space",
    "maintenance.retention.rule": (
        "The last {keep} automatic backups are kept. Manual backups are kept until you delete them."
    ),
    "maintenance.indicator.backups.manual_count": (
        "More than 10 manual backups: download the oldest, then delete them here."
    ),
    "maintenance.indicator.backups.free_space": (
        "The free disk space is smaller than the largest backup: free some space."
    ),
    "maintenance.indicator.backups.pre_migration_space": (
        "Not enough free disk space for the backup taken before an update: the next "
        "update would be refused. Free some space."
    ),
    "maintenance.error.backup_not_found": "This backup does not exist.",
    "maintenance.error.backup_invalid": (
        "This backup is damaged or not a Silene backup: it cannot be used."
    ),
    "maintenance.error.backup_insufficient_space": (
        "Not enough free disk space for a backup: nothing was written."
    ),
    "maintenance.error.restore_insufficient_space": (
        "Not enough free disk space to prepare this restore: nothing was changed."
    ),
    "maintenance.error.restore_pending": (
        "A restore is already prepared: cancel it, or restart Silene to apply it."
    ),
    "maintenance.error.backup_in_use": (
        "This backup is the way back from the restore prepared: cancel the restore first."
    ),
    "maintenance.error.restart_unavailable": (
        "Nothing would start Silene again here: stop it, then start it yourself."
    ),
    "credentials.missing.title": "Credentials to re-enter",
    "credentials.missing.lead": (
        "The source's credentials are not on this installation (a backup never holds "
        "them): enter them again before publishing from this source."
    ),
    "credentials.missing.action": "Enter the credentials again",
}

FR: dict[str, str] = {
    "landing.hero.title": "L'API patrimoniale pour les institutions sans équipe informatique.",
    "landing.hero.lead": (
        "Silene publie le catalogue de votre bibliothèque, musée ou service "
        "d'archives sous forme d'API publique propre et standardisée — "
        "configurée via un assistant pas à pas, sans code. Importez depuis "
        "OAI-PMH, LIDO, MARC, MARCXML, EAD ou CSV ; réexposez du Dublin Core "
        "via un fournisseur OAI-PMH ; servez des manifestes IIIF, de la "
        "recherche, des facettes et des enregistrements structurés sur un "
        "schéma public stable."
    ),
    "landing.cta.setup": "Lancer l'assistant de configuration",
    "landing.cta.console": "Ouvrir la console d'administration",
    "landing.status.heading": "État du service",
    "landing.status.service": "Service",
    "landing.status.backend": "Backend",
    "landing.status.online": "en ligne",
    "landing.status.reachable": "joignable",
    "landing.status.unreachable": "injoignable",
    "landing.card.public_api.heading": "API publique",
    "landing.card.oai.heading": "Fournisseur OAI-PMH",
    "landing.card.oai.body": (
        "Les agrégateurs (Europeana, Gallica, Isidore, BASE) peuvent "
        "moissonner directement cette installation :"
    ),
    "landing.who.heading": "À qui s'adresse Silene ?",
    "landing.who.body": (
        "Il est conçu pour les personnes qui gèrent les collections "
        "patrimoniales — archivistes, bibliothécaires, régisseurs d'œuvres — "
        "et qui n'ont pas d'informaticien sous la main. Vous lancez un "
        "binaire, ouvrez l'assistant, remplissez quelques champs, et votre "
        "collection est en ligne avec la négociation de contenu, la limitation "
        "de débit et la journalisation d'audit dont une institution GLAM a "
        "besoin."
    ),
    "landing.profiles.heading": "Trois profils de collection, un schéma public",
    "landing.importers.heading": "Neuf importeurs, aucun script à écrire",
    "landing.importers.schedule": (
        "Chaque source peut être planifiée (toutes les heures, 6 h, "
        "quotidien, hebdomadaire) pour que le catalogue se rafraîchisse "
        "tout seul — sans cron à maintenir."
    ),
    "landing.not.heading": "Ce que Silene n'est pas",
    "landing.next.heading": "Étapes suivantes",
    "landing.nav.home": "Accueil",
    "landing.nav.console": "Console d'administration",
    "landing.nav.oai": "Endpoint OAI",
    "landing.nav.openapi": "OpenAPI",
    "landing.nav.about": "À propos",
    "landing.footer.tagline": "API patrimoniale pour opérateurs non techniques",
    "about.heading": "À propos de Silene",
    "about.intro": (
        "Silene a commencé comme une fine façade au-dessus d'Elasticsearch "
        "pour les institutions patrimoniales. Après une revue produit "
        "complète, il est devenu une couche de publication complète qui "
        "ingère les formats de fichiers et protocoles que tout SIGB, DAMS "
        "ou CMS d'archives exporte réellement, les republie par une API "
        "publique propre et un fournisseur OAI-PMH, et laisse des opérateurs non "
        "techniques piloter l'ensemble depuis un navigateur."
    ),
    "about.principles.heading": "Principes de conception",
    "about.principles.zero_it": (
        "Aucune compétence informatique requise. Chaque choix d'installation "
        "est un champ de formulaire dans l'assistant. Pas de fichier de "
        "configuration à éditer, "
        "pas d'orchestration de conteneurs, pas de cron à écrire."
    ),
    "about.principles.boring_deps": (
        "Des dépendances ennuyeuses. FastAPI + Pydantic + httpx + XML / CSV "
        "de la bibliothèque standard. Pas de pymarc, pas de lxml, pas "
        "d'openpyxl, pas d'APScheduler, pas de courtier de messages — tout "
        "dans un seul processus Python."
    ),
    "about.principles.standards": (
        "Les standards par défaut. OAI-PMH en entrée et en sortie, "
        "redirection IIIF, mappeurs Dublin Core / LIDO / MARC / EAD, "
        "réponses en données liées. Les agrégateurs peuvent vous moissonner dès "
        "l'installation."
    ),
    "about.principles.no_lock_in": (
        "Ni pièges, ni enfermement propriétaire. Pas de frais Apple "
        "Developer, pas de certificat Authenticode, pas de plan de contrôle "
        "SaaS. Vous possédez le binaire, la configuration, la base et les données."
    ),
    "about.fits.heading": "Comment ça s'articule",
    "about.links.heading": "Liens",
    "lang.en": "English",
    "lang.fr": "Français",
    "lang.switch_to": "Changer de langue",
    # Admin shell (Sprint 30)
    "admin.title": "Console Silene",
    "admin.signed_in_as": "Connecté en tant que",
    "admin.nav.dashboard": "Tableau de bord",
    "admin.nav.setup": "Assistant de configuration",
    "admin.nav.config": "Configuration",
    "admin.nav.mapping": "Mapping",
    "admin.nav.keys": "Clés d'API",
    "admin.nav.imports": "Imports de données",
    "admin.nav.usage": "Activité récente",
    "admin.nav.help": "Aide",
    "admin.nav.sign_out": "Se déconnecter",
    "admin.nav.sign_out_everywhere": "Déconnecter toutes les sessions",
    "admin.nav.lang_switch": "Changer de langue",
    "admin.nav.label": "Administration",
    "admin.skip_to_content": "Aller au contenu",
    "admin.setup.steps": "Étapes de la configuration",
    # Imports dashboard (Sprint 30)
    "imports.page.title": "Imports de données",
    "imports.page.help": (
        "Connectez le catalogue de votre bibliothèque, musée ou service "
        "d'archives à Silene par un point d'accès OAI-PMH ou un fichier. "
        "L'importeur copie les notices dans la base propre à Silene, "
        "jamais dans votre source ; l'API publique les sert dès que la "
        "configuration lit cette copie."
    ),
    "imports.add.heading": "Ajouter une source d'import",
    "imports.add.label": "Libellé",
    "imports.add.label_help": "Un nom lisible. Affiché dans le tableau de bord et les journaux.",
    "imports.add.kind": "Type d'importeur",
    "imports.add.submit": "Ajouter la source",
    "imports.add.schedule": "Planification",
    "imports.add.schedule.manual": "Manuel (lancer via le bouton ci-dessous)",
    "imports.add.schedule.hourly": "Toutes les heures",
    "imports.add.schedule.6h": "Toutes les 6 heures",
    "imports.add.schedule.daily": "Une fois par jour",
    "imports.add.schedule.weekly": "Une fois par semaine",
    "imports.table.label": "Libellé",
    "imports.table.endpoint": "Endpoint",
    "imports.table.prefix": "Préfixe",
    "imports.table.set": "Ensemble",
    "imports.table.profile": "Profil",
    "imports.table.schedule": "Planification",
    "imports.table.last_run": "Dernier lancement",
    "imports.table.next_run": "Prochain lancement",
    "imports.table.actions": "Actions",
    "imports.table.run_now": "Lancer maintenant",
    "imports.table.delete": "Supprimer",
    "imports.table.empty": "Aucune source pour l'instant. Ajoutez-en une ci-dessus.",
    # Simple Omeka S assistant (lot L4-d)
    "omeka.title": "Placer Silene devant votre site Omeka S",
    "omeka.steps": "Étapes",
    "omeka.lead": (
        "Quatre étapes : l'adresse de votre site, les informations à afficher, une "
        "copie de vos items publics, puis la publication. Silene ne lit que ce que "
        "votre site montre à tout visiteur et n'y change jamais rien."
    ),
    "omeka.step.address": "1. Adresse",
    "omeka.step.fields": "2. Informations à afficher",
    "omeka.step.copy": "3. Copie",
    "omeka.step.publish": "4. Publication",
    "omeka.back.setup": "Retour à l'assistant de configuration",
    "omeka.back.address": "Retour à l'adresse",
    "omeka.back.dashboard": "Retour au tableau de bord",
    "omeka.resume": "Vous avez déjà commencé avec ce site :",
    "omeka.resume.link": "Reprendre là où vous en étiez",
    "omeka.address.label": "Adresse de votre site Omeka S",
    "omeka.address.help": (
        "L'adresse que vous ouvrez dans un navigateur, par exemple "
        "https://collections.example.org ou https://collections.example.org/s/mon-site."
        " L'adresse de son API, qui se termine par /api, convient aussi."
    ),
    "omeka.address.submit": "Vérifier cette adresse",
    "omeka.detected.confirmed": "Votre site est reconnu comme Omeka S.",
    "omeka.detected.probable": "Votre site ressemble à Omeka S, mais il n'indique pas sa version.",
    "omeka.detected.address": "Adresse du site",
    "omeka.detected.version": "Version",
    "omeka.detected.unknown_version": "inconnue",
    "omeka.detected.reads": (
        "Silene lira ses items publics et leurs valeurs publiques seulement : jamais un"
        " item ou une valeur privés, jamais un fichier média, jamais rien qui demande "
        "un mot de passe."
    ),
    "omeka.detected.next": "Continuer avec ce site",
    "omeka.fields.title": "Quelles informations le public doit-il voir ?",
    "omeka.fields.help": (
        "Rien n'est affiché tant que vous ne l'avez pas coché. Chaque notice garde son "
        "identifiant et son type. Le public peut aussi chercher dans les informations "
        "affichées."
    ),
    "omeka.fields.sampled": "Proposé à partir de {count} items publics de votre site.",
    "omeka.fields.invalid": "{count} de ces items n'ont pas pu être lus : ils seraient écartés.",
    "omeka.fields.show": "Afficher au public",
    "omeka.fields.category.profile_verified": "trouvée là où Omeka S la range",
    "omeka.fields.category.strong_heuristic": "reconnue d'après ses valeurs",
    "omeka.fields.undecided": (
        "Silene n'a pas pu décider où votre site range les informations suivantes (la "
        "page Mapping permet à un expert de choisir) :"
    ),
    "omeka.fields.missing": "Absent de votre site :",
    "omeka.fields.none": (
        "Silene n'a trouvé dans votre site aucune information qu'il puisse proposer d'afficher."
    ),
    "omeka.fields.examples": "Exemples tirés de votre site",
    "omeka.fields.retry": "Recommencer cette étape",
    "omeka.fields.before": "Dans Omeka S",
    "omeka.fields.after": "Dans l'API publique, une fois affichée",
    "omeka.fields.submit": "Enregistrer et copier mon site",
    "omeka.copy.title": "Copie de vos items publics",
    "omeka.copy.help": (
        "Silene garde sa propre copie de ce que votre site montre à tout visiteur. "
        "L'API publique répond à partir de cette copie, jamais depuis votre site, qui "
        "n'est jamais modifié."
    ),
    "omeka.copy.none": "Aucune copie n'a encore eu lieu.",
    "omeka.copy.running": "La copie est en cours.",
    "omeka.copy.refresh": "Voir l'avancement",
    "omeka.copy.done": "La copie est prête.",
    "omeka.copy.outdated": (
        "Les informations à afficher ont changé depuis la dernière copie : votre site "
        "doit être copié à nouveau."
    ),
    "omeka.copy.paused": (
        "La copie est en pause ou a été interrompue. Reprenez-la ou annulez-la depuis cette page :"
    ),
    "omeka.copy.failed": "La copie n'a pas abouti, et rien n'a été publié.",
    "omeka.copy.unactivated": (
        "Votre site a été lu, mais la copie n'a pas pu être mise en service, et rien "
        "n'a été publié. Relancez la copie."
    ),
    "omeka.copy.reference": "Référence pour l'assistance",
    "omeka.copy.read": "Items lus",
    "omeka.copy.accepted": "Items copiés",
    "omeka.copy.excluded": "Items laissés de côté",
    "omeka.copy.invalid": "Items écartés (illisibles)",
    "omeka.copy.again": "Lancer la copie",
    "omeka.copy.next": "Passer à la publication",
    "omeka.copy.back": "Changer les informations à afficher",
    "omeka.publish.title": "Publication",
    "omeka.publish.summary": "{count} items sont prêts à être publiés depuis",
    "omeka.publish.fields": "Informations affichées :",
    "omeka.publish.access": "Qui peut utiliser l'API ?",
    "omeka.publish.private": (
        "Vous seul, avec une clé qui a l'accès en aperçu. Recommandé tant que vous "
        "n'avez pas vérifié les résultats."
    ),
    "omeka.publish.partners": "Des partenaires, chacun avec sa clé.",
    "omeka.publish.public": "Tout le monde, sans clé.",
    "omeka.publish.submit": "Publier",
    "omeka.publish.to_copy": "La copie n'est pas encore prête : suivez-la ici.",
    "omeka.published.title": "Votre collection est publiée",
    "omeka.published.status.private": (
        "Publiée en privé : seules les clés avec l'accès en aperçu la voient."
    ),
    "omeka.published.status.partners": (
        "Publiée pour des partenaires : chaque appel demande une clé."
    ),
    "omeka.published.status.public": "Publiée pour tout le monde.",
    "omeka.published.try": "Essayez-la :",
    "omeka.published.record": "Une notice",
    "omeka.published.search": "Une recherche (ajoutez vos mots à la fin)",
    "omeka.published.key.private": (
        "Pour l'essayer, créez une clé avec l'accès en aperçu et envoyez-la avec chaque appel :"
    ),
    "omeka.published.key.partners": "Chaque partenaire a besoin d'une clé :",
    "omeka.published.local": (
        "Votre API fonctionne sur cet ordinateur. Elle n'est pas encore accessible depuis Internet."
    ),
    "omeka.published.refresh": (
        "Silene copie à nouveau votre site au moins une fois par jour pour que ce qui "
        "est public reste à jour ; si une copie ne peut pas avoir lieu à temps, la "
        "publication est suspendue plutôt que périmée."
    ),
    "omeka.landing.title": "Vous avez un site Omeka S ?",
    "omeka.landing.body": (
        "Un parcours court place Silene devant lui : son adresse, les informations à "
        "afficher, puis la publication."
    ),
    "omeka.landing.link": "Utiliser l'assistant Omeka S",
    "omeka.error.not_omeka_s": (
        "Cette adresse ne répond pas comme un site Omeka S. Vérifiez-la : c'est "
        "l'adresse que vous ouvrez dans un navigateur pour voir vos collections."
    ),
    "omeka.error.not_omeka_s.auth_required": (
        "Cette adresse demande un mot de passe. Silene ne lit que ce qu'un site Omeka S"
        " montre à tout visiteur : donnez l'adresse publique de votre site."
    ),
    "omeka.error.not_omeka_s.other": (
        "Cette adresse répond comme {product}, pas comme Omeka S. L'assistant de "
        "configuration expert traite les autres sortes de sources."
    ),
    "omeka.error.not_omeka_s.unsupported": (
        "Ce site fonctionne avec Omeka S {version}, une version sur laquelle Silene "
        "n'a pas été qualifié : l'assistant accepte Omeka S {tested}."
    ),
    "omeka.error.invalid_parameter.address": (
        "Cette adresse n'est pas valide. Tapez-la comme votre navigateur l'affiche, "
        "sans mot de passe et sans rien après un point d'interrogation."
    ),
    "omeka.error.invalid_parameter.show": (
        "Choisissez au moins une information à afficher, parmi celles proposées."
    ),
    "omeka.error.invalid_parameter.access": "Choisissez qui peut utiliser l'API.",
    "omeka.error.publication_in_service": (
        "Silene publie déjà une collection. Cet assistant prépare une première "
        "publication et ne remplace jamais celle qui est en service."
    ),
    "omeka.error.publication_suspended": (
        "La publication est suspendue (arrêt d'urgence). Cet assistant ne lève pas une "
        "suspension : une fois sa cause traitée, reprenez la publication depuis le "
        "tableau de bord (Resume publication)."
    ),
    "omeka.error.other_sources_declared": (
        "Silene a déjà d'autres sources. Cet assistant installe un seul site Omeka S : "
        "utilisez plutôt les pages Imports de données et Mapping."
    ),
    "omeka.error.imports_unavailable": (
        "Ce site n'est pas encore installé dans Silene : recommencez depuis l'adresse."
    ),
    "omeka.error.not_found": (
        "Ce site n'est pas installé dans Silene : recommencez depuis l'adresse."
    ),
    "omeka.error.backend_unavailable": (
        "Votre site Omeka S n'a pas répondu comme prévu. Vérifiez qu'il est en ligne, "
        "puis réessayez."
    ),
    "omeka.error.bad_gateway": (
        "Votre site Omeka S n'a pas répondu comme prévu. Vérifiez qu'il est en ligne, "
        "puis réessayez."
    ),
    "omeka.error.source_changed": (
        "Votre site a changé pendant que Silene le lisait : cette copie n'est pas "
        "fiable. Rien de ce qui est déjà publié n'a changé : relancez la copie."
    ),
    "omeka.error.source_busy": (
        "Une copie de ce site est déjà en cours, ou peut reprendre : attendez-la, ou "
        "reprenez-la ou annulez-la depuis la page Imports de données."
    ),
    "omeka.error.sync_pending": (
        "La copie de votre site avec les informations choisies n'est pas encore terminée."
    ),
    "omeka.error.mirror_empty": "Votre site ne montre aucun item public : il n'y a rien à publier.",
    "omeka.error.mapping_invalid": (
        "Certaines de ces informations ne peuvent pas être lues sur votre site comme "
        "proposé : choisissez à nouveau."
    ),
    "omeka.error.visibility_undeclared": (
        "Silene ne sait pas quels items sont publics, donc rien ne peut être copié : "
        "recommencez depuis l'adresse."
    ),
    "omeka.error.visibility_stale": (
        "La dernière copie est trop ancienne pour prouver ce qui est public : relancez la copie."
    ),
    "omeka.error.interrupted": (
        "Silene s'est arrêté pendant la copie : reprenez-la ou annulez-la depuis la "
        "page Imports de données."
    ),
    "omeka.error.empty_generation": (
        "Votre site n'a renvoyé aucun item public cette fois : la copie déjà publiée est gardée."
    ),
    "omeka.error.mirror_full": (
        "Votre site contient plus d'items que cette installation n'en accepte."
    ),
    "omeka.error.full_only": "Un site Omeka S est toujours copié en entier.",
    "omeka.error.cancelled": "La copie a été annulée.",
    "omeka.error.projection_changed": (
        "Les informations à afficher ont changé pendant la copie : relancez-la."
    ),
    "omeka.error.conflict": (
        "La configuration a changé entre-temps : rechargez la page et réessayez."
    ),
    "omeka.error.internal_error": (
        "Une erreur inattendue s'est produite, et rien n'a été publié. Réessayez ; si "
        "elle persiste, les journaux du serveur en disent plus."
    ),
    "omeka.field.title": "Titre",
    "omeka.field.description": "Description",
    "omeka.field.creators": "Créateurs",
    "omeka.field.contributors": "Contributeurs",
    "omeka.field.subjects": "Sujets",
    "omeka.field.keywords": "Mots-clés",
    "omeka.field.languages": "Langues",
    "omeka.field.date.display": "Date",
    "omeka.field.rights.label": "Droits",
    "omeka.field.collection.label": "Collection",
    "omeka.field.timestamps.updated_at": "Dernière modification dans Omeka S",
    "omeka.field.holding_institution.label": "Institution de conservation",
    # Assistant réseau (spec V1 §4.2, décision I-13)
    "admin.nav.network": "Réseau",
    "network.title": "Adresse publique",
    "network.lead": (
        "Indiquez à Silene l'adresse qu'utilisera le public, et si un proxy inverse "
        "(Caddy, nginx, Apache) est placé devant lui. Silene n'obtient pas de "
        "certificat, n'ouvre pas de port et ne modifie pas le pare-feu : vous "
        "installez le proxy, avec la configuration proposée plus bas."
    ),
    "network.state.title": "État",
    "network.state.not_declared": (
        "Aucune adresse publique déclarée : Silene répond sur n'importe quelle "
        "adresse. Acceptable sur un poste, pas sur un serveur."
    ),
    "network.state.local_only": "Prêt localement, publication externe non validée.",
    "network.state.external_verified": "Adresse publique vérifiée depuis ce serveur.",
    "network.state.address": "Adresse publique :",
    "network.warn.http": (
        "Cette adresse n'est pas en HTTPS : clés et données circulent en clair. "
        "Utilisez HTTPS pour tout ce qui est joignable hors de l'établissement."
    ),
    "network.warn.hsts": (
        "Avec cette adresse HTTPS, Silene envoie HSTS pour un an : les navigateurs "
        "déjà venus refuseront ce nom en HTTP simple jusque-là. Revenir à une adresse "
        "http bloquerait ces visiteurs pendant un an."
    ),
    "network.warn.trust_everyone": (
        "Tous les pairs peuvent indiquer l'adresse du client (*) : sûr seulement si "
        "rien d'autre que le proxy ne peut joindre Silene."
    ),
    "network.form.title": "Déclaration",
    "network.form.url": "Adresse publique",
    "network.form.url.help": (
        "Schéma et nom seulement, par exemple https://collections.example.org. Les "
        "liens produits par Silene (OAI-PMH, console) l'utilisent ; les autres noms "
        "sont refusés."
    ),
    "network.form.proxy": "Un proxy inverse est-il placé devant Silene ?",
    "network.form.proxy.yes": "Oui, un proxy inverse transmet les requêtes à Silene (recommandé)",
    "network.form.proxy.no": "Non, le public joint Silene directement (HTTP seulement)",
    "network.form.trusted": "Adresse du proxy inverse",
    "network.form.trusted.help": (
        "Telle que Silene la voit : 127.0.0.1 si le proxy tourne sur ce serveur, "
        "sinon son adresse IP ou son réseau (10.0.0.0/8). Seuls ces pairs peuvent "
        "indiquer à Silene l'adresse du client et l'usage de HTTPS."
    ),
    "network.form.hosts": "Autres noms d'hôte (facultatif)",
    "network.form.hosts.help": (
        "Noms supplémentaires auxquels Silene répond de partout, séparés par des "
        "virgules. L'adresse publique est toujours acceptée ; localhost seulement "
        "depuis ce serveur, jamais à travers un proxy (listez-le ici pour un port "
        "Docker publié)."
    ),
    "network.form.https": (
        "HTTPS : Silene ne sert pas HTTPS lui-même. Avec une adresse https, le proxy "
        "inverse porte le certificat (Caddy en obtient un automatiquement) ; Silene "
        "envoie alors HSTS et réserve ses cookies à HTTPS."
    ),
    "network.form.submit": "Enregistrer",
    "network.saved": "Déclaration enregistrée et appliquée. Lancez les vérifications ci-dessous.",
    "network.error.public_base_url": (
        "Saisissez l'adresse publique, par exemple https://collections.example.org."
    ),
    "network.error.trusted_proxies": (
        "Saisissez l'adresse du proxy inverse (127.0.0.1 s'il tourne sur ce serveur)."
    ),
    "network.error.allowed_hosts": (
        "L'adresse par laquelle vous joignez cette console serait refusée. Ouvrez la "
        "console par l'adresse publique ou par un tunnel SSH (http://127.0.0.1:<port>), "
        "ou ajoutez ce nom aux autres noms d'hôte (un port Docker publié ne compte pas "
        "comme ce serveur)."
    ),
    "network.error.network": "Cette déclaration est refusée par la configuration.",
    "network.error.reason.tls": (
        "L'adresse publique est en https, mais Silene ne termine pas TLS : déclarez le "
        "proxy inverse qui s'en charge."
    ),
    "network.error.reason.cookie": (
        "L'adresse publique est en https : le cookie de session de la console doit alors "
        "être marqué sécurisé."
    ),
    "network.error.reason.path": (
        "L'adresse publique ne doit pas comporter de chemin : Silene est publié à la racine "
        "de son adresse."
    ),
    "network.error.reason.host": "Le nom d'hôte de l'adresse publique n'est pas valide.",
    "network.error.reason.address": (
        "L'adresse publique doit être une adresse http(s) comme "
        "https://collections.example.org, sans identifiants, requête ni fragment."
    ),
    "network.error.reason.proxies": (
        "Une adresse du proxy inverse n'est ni une adresse IP ni un réseau (comme 127.0.0.1 "
        "ou 10.0.0.0/8) ; * s'emploie seul."
    ),
    "network.error.reason.hosts": (
        "Un nom d'hôte supplémentaire doit être un nom comme collections.example.org ou "
        "*.example.org, sans protocole ni port."
    ),
    "network.error.upstream": "L'adresse d'écoute doit être hôte:port, par exemple 127.0.0.1:8000.",
    "network.check.title": "Vérifications",
    "network.check.lead": (
        "Depuis ce serveur : résolution du nom, puis une requête vers "
        "<adresse publique>/v1/livez à travers le proxy, et ce que Silene en a vu."
    ),
    "network.check.submit": "Lancer les vérifications",
    "network.check.at": "Dernier passage :",
    "network.check.col.check": "Vérification",
    "network.check.col.result": "Résultat",
    "network.check.col.detail": "Détail",
    "network.check.address": "Adresse publique déclarée",
    "network.check.dns": "Le nom se résout (DNS)",
    "network.check.reach": "Silene répond à l'adresse publique",
    "network.check.identity": "La réponse vient de ce Silene",
    "network.check.forwarded": "En-têtes du proxy vus comme attendu",
    "network.result.ok": "Réussie",
    "network.result.failed": "Échouée",
    "network.result.not_run": "Non exécutée",
    "network.reason.not_declared": "Aucune adresse publique n'est déclarée.",
    "network.reason.ip_address": "Une adresse IP : aucun nom à résoudre.",
    "network.reason.unresolved": (
        "Le nom ne se résout pas depuis ce serveur : vérifiez l'enregistrement DNS."
    ),
    "network.reason.unreachable": (
        "Rien ne répond à cette adresse depuis ce serveur : vérifiez le proxy, le "
        "pare-feu et le port."
    ),
    "network.reason.timeout": "Pas de réponse en 5 secondes.",
    "network.reason.tls_failed": (
        "Le certificat HTTPS est refusé : absent, expiré ou établi pour un autre nom."
    ),
    "network.reason.redirected": (
        "L'adresse redirige ailleurs : déclarez l'adresse finale (souvent en https)."
    ),
    "network.reason.bad_status": (
        "L'adresse répond par une erreur au lieu de la sonde de vie de Silene."
    ),
    "network.reason.not_this_silene": (
        "Quelque chose répond, mais pas ce Silene : le proxy transmet à un autre "
        "serveur, ou supprime les en-têtes de Silene."
    ),
    "network.reason.scheme_mismatch": (
        "Silene n'a pas vu le schéma déclaré : le proxy n'envoie pas "
        "X-Forwarded-Proto, ou son adresse n'est pas celle déclarée."
    ),
    "network.reason.proxy_not_trusted": (
        "La requête est arrivée à Silene depuis une adresse qui n'est pas le proxy déclaré."
    ),
    "network.snippets.title": "Configuration du proxy inverse",
    "network.snippets.lead": (
        "Copiez l'une de ces configurations sur le serveur du proxy. Chacune tient la "
        "console hors de l'adresse publique : joignez-la par un tunnel SSH ou un VPN."
    ),
    "network.snippets.upstream": "Silene écoute sur",
    "network.snippets.refresh": "Mettre à jour",
    "network.snippets.caddy": "Caddy (certificat obtenu automatiquement)",
    "network.snippets.nginx": "nginx",
    "network.snippets.apache": "Apache httpd",
    "admin.nav.history": "Historique",
    "admin.nav.maintenance": "Maintenance",
    "history.title": "Historique de la configuration",
    "history.lead": (
        "Chaque changement de la configuration est une révision, gardée avec sa date, "
        "son auteur et son motif. Revenir à une révision en écrit une nouvelle avec son "
        "contenu : la publication reste dans son état actuel (publiée, suspendue ou "
        "dépubliée), et une révision qui exposerait davantage demande votre confirmation."
    ),
    "history.applied": "La révision {revision} est maintenant active.",
    "history.active": "active",
    "history.reason": "Motif (facultatif)",
    "history.rollback": "Y revenir",
    "history.rollback.label": "Revenir au contenu de la révision {revision}",
    "history.revisions.title": "Révisions",
    "history.revisions.caption": "Révisions de la configuration, la plus récente en premier",
    "history.revisions.none": (
        "Aucune révision pour l'instant : le premier changement de la configuration en écrit une."
    ),
    "history.revisions.keep": "Les {keep} dernières révisions sont gardées.",
    "history.col.revision": "Révision",
    "history.col.date": "Date (UTC)",
    "history.col.origin": "Origine",
    "history.col.publication": "Publication",
    "history.col.key": "Clé",
    "history.col.reason": "Motif",
    "history.col.action": "Action",
    "history.origin.init": "Configuration initiale",
    "history.origin.legacy": "Fichier de configuration d'une version antérieure",
    "history.origin.seed": "Fichier de configuration déclaré",
    "history.origin.import": "Import",
    "history.origin.change": "Changement",
    "history.origin.rollback": "Retour à la révision",
    "history.origin.restore": "Restauration",
    "history.seed.title": "Fichier de configuration déclaré",
    "history.seed.short": "le fichier déclaré",
    "history.seed.none": "Aucun fichier de configuration n'est déclaré pour cette installation.",
    "history.seed.imported": "Le fichier de configuration déclaré est celui importé en dernier :",
    "history.seed.changed": (
        "Le fichier de configuration déclaré a changé depuis son dernier import. Il "
        "n'est pas appliqué tant que vous ne l'importez pas :"
    ),
    "history.seed.unreadable": "Le fichier de configuration déclaré ne peut pas être lu :",
    "history.seed.import": "Importer le fichier déclaré",
    "history.confirm.title": "Confirmer une exposition plus large",
    "history.confirm.lead": (
        "Cette configuration expose davantage que l'active sur ces points. Ne "
        "l'appliquez que si c'est voulu."
    ),
    "history.confirm.pair": "De la révision active {active} vers {target}.",
    "history.confirm.submit": "L'appliquer quand même",
    "history.confirm.cancel": "Annuler",
    "history.axis.access_mode": "Mode d'accès (qui peut lire)",
    "history.axis.scope": "Collections publiées ou visibilité",
    "history.axis.fields": "Champs publiés et leurs usages",
    "history.axis.anonymous_capabilities": "Ce que peuvent faire les appels anonymes",
    "history.axis.oai": "Moissonnage OAI-PMH",
    "history.axis.source": "Source (connecteur, adresse, index ou identifiants)",
    "history.axis.other": "Autres réglages",
    "history.error.conflict": (
        "La configuration a changé entre-temps : vérifiez de nouveau les révisions et réessayez."
    ),
    "history.error.seed_not_declared": "Aucun fichier de configuration n'est déclaré.",
    "history.error.target_unservable": (
        "Cette révision ne peut pas être servie dans l'état actuel de la publication : "
        "suspendez ou dépubliez d'abord."
    ),
    "history.error.revision_unreadable": "Cette révision n'est pas valable pour cette version.",
    "history.error.invalid": "La confirmation envoyée n'est pas valable : réessayez.",
    "maintenance.title": "Maintenance : sauvegardes et restaurations",
    "maintenance.lead": (
        "Une sauvegarde contient les révisions de la configuration, l'état (clés sous "
        "forme d'empreintes, sources, tâches) et, sauf si vous l'excluez, le miroir. Elle "
        "ne contient jamais de secret : les identifiants de la source sont redemandés "
        "après une restauration sur une autre installation."
    ),
    "maintenance.created": (
        "Sauvegarde lancée (tâche {job}) ; elle apparaît ci-dessous une fois écrite."
    ),
    "maintenance.verified": "{name} : chaque partie correspond à sa somme de contrôle.",
    "maintenance.deleted": "{name} a été supprimée.",
    "maintenance.unreadable": "illisible",
    "maintenance.kind.manual": "Manuelle",
    "maintenance.kind.automatic": "Automatique",
    "maintenance.kind.pre_restore": "avant une restauration",
    "maintenance.col.name": "Sauvegarde",
    "maintenance.col.kind": "Type",
    "maintenance.col.date": "Date (UTC)",
    "maintenance.col.size": "Taille",
    "maintenance.col.actions": "Actions",
    "maintenance.download": "Télécharger",
    "maintenance.download.label": "Télécharger {name}",
    "maintenance.verify": "Vérifier",
    "maintenance.verify.label": "Vérifier {name}",
    "maintenance.delete": "Supprimer",
    "maintenance.delete.label": "Supprimer {name}",
    "maintenance.restore.action": "Restaurer",
    "maintenance.restore.label": "Restaurer {name}",
    "maintenance.backups.title": "Sauvegardes",
    "maintenance.backups.caption": "Sauvegardes de cette installation, la plus récente en premier",
    "maintenance.backups.none": "Aucune sauvegarde pour l'instant.",
    "maintenance.backups.directory": (
        "Les sauvegardes sont gardées dans ce dossier ; pour restaurer une archive faite "
        "ailleurs, copiez-la ici (son nom commençant par manual-) :"
    ),
    "maintenance.create.title": "Sauvegarder maintenant",
    "maintenance.create.lead": (
        "Silene continue de servir pendant ce temps. Silene ne supprime jamais une "
        "sauvegarde manuelle : téléchargez-la, gardez-la ailleurs, et supprimez-la ici "
        "quand vous n'en avez plus besoin."
    ),
    "maintenance.create.label": "Un mot dans son nom (facultatif)",
    "maintenance.create.mirror": "Inclure les notices publiées (miroir)",
    "maintenance.create.submit": "Sauvegarder maintenant",
    "maintenance.restore.title": "Restauration",
    "maintenance.restore.none": "Aucune restauration n'est préparée.",
    "maintenance.restore.pending": (
        "La restauration de {name} (préparée le {date}) s'applique au prochain démarrage "
        "de Silene. La publication sera alors suspendue jusqu'à ce que vous la repreniez."
    ),
    "maintenance.restore.undo": "L'état actuel a d'abord été sauvegardé : {name}.",
    "maintenance.restore.cancel": "Annuler cette restauration",
    "maintenance.restore.prepared": (
        "La restauration de {name} est prête : elle s'applique au prochain démarrage de Silene."
    ),
    "maintenance.restore.cancelled": "La restauration a été annulée ; rien n'a changé.",
    "maintenance.restore.last": (
        "Dernière restauration : {name} le {date} (publication : {status})."
    ),
    "maintenance.restart": "Redémarrer Silene maintenant",
    "maintenance.restart.manual": (
        "Rien ici ne relancerait Silene de lui-même : arrêtez-le puis relancez-le, avec la "
        "commande de votre installation, par exemple :"
    ),
    "maintenance.restart.manual.cli": "arrêtez-le (Ctrl+C), puis lancez",
    "maintenance.restarting.title": "Silene redémarre",
    "maintenance.restarting.lead": (
        "La restauration s'applique pendant le redémarrage. Reconnectez-vous dans un "
        "instant : les sessions de l'état restauré sont celles de la sauvegarde."
    ),
    "maintenance.restarting.login": "Se reconnecter",
    "maintenance.failed.lead": (
        "La restauration de {name} a échoué deux fois et a été abandonnée le {date} : "
        "l'état antérieur est conservé."
    ),
    "maintenance.failed.acknowledge": "J'en ai pris connaissance",
    "maintenance.failed.cleared": "L'incident a été effacé.",
    "maintenance.confirm.restore.title": "Restaurer cette sauvegarde ?",
    "maintenance.confirm.restore.lead": (
        "Restaurer {name} remplace les données de cette installation :"
    ),
    "maintenance.confirm.restore.replaced": (
        "la configuration, les clés, les sources et les notices publiées deviennent celles "
        "de la sauvegarde ;"
    ),
    "maintenance.confirm.restore.backup": "l'état actuel est d'abord sauvegardé ;",
    "maintenance.confirm.restore.suspended": (
        "la publication est suspendue après la restauration, jusqu'à ce que vous la "
        "vérifiiez et la repreniez ;"
    ),
    "maintenance.confirm.restore.next_start": "elle s'applique au prochain démarrage de Silene.",
    "maintenance.confirm.restore.credentials": (
        "les identifiants de la source ne sont pas dans la sauvegarde : ressaisissez-les "
        "si on vous les demande."
    ),
    "maintenance.confirm.restore.submit": "Préparer la restauration",
    "maintenance.confirm.delete.title": "Supprimer cette sauvegarde ?",
    "maintenance.confirm.delete.lead": "{name} sera supprimée définitivement.",
    "maintenance.confirm.delete.submit": "La supprimer",
    "maintenance.confirm.cancel": "Annuler",
    "maintenance.retention.title": "Conservation et place sur le disque",
    "maintenance.retention.rule": (
        "Les {keep} dernières sauvegardes automatiques sont gardées. Les sauvegardes "
        "manuelles sont gardées jusqu'à ce que vous les supprimiez."
    ),
    "maintenance.indicator.backups.manual_count": (
        "Plus de 10 sauvegardes manuelles : téléchargez les plus anciennes, puis supprimez-les ici."
    ),
    "maintenance.indicator.backups.free_space": (
        "La place libre sur le disque est inférieure à la plus grosse sauvegarde : "
        "libérez de la place."
    ),
    "maintenance.indicator.backups.pre_migration_space": (
        "Pas assez de place libre pour la sauvegarde prise avant une mise à jour : la "
        "prochaine mise à jour serait refusée. Libérez de la place."
    ),
    "maintenance.error.backup_not_found": "Cette sauvegarde n'existe pas.",
    "maintenance.error.backup_invalid": (
        "Cette sauvegarde est abîmée ou n'est pas une sauvegarde Silene : elle ne peut pas servir."
    ),
    "maintenance.error.backup_insufficient_space": (
        "Pas assez de place libre pour une sauvegarde : rien n'a été écrit."
    ),
    "maintenance.error.restore_insufficient_space": (
        "Pas assez de place libre pour préparer cette restauration : rien n'a changé."
    ),
    "maintenance.error.restore_pending": (
        "Une restauration est déjà préparée : annulez-la, ou redémarrez Silene pour l'appliquer."
    ),
    "maintenance.error.backup_in_use": (
        "Cette sauvegarde est le retour en arrière de la restauration préparée : annulez "
        "d'abord la restauration."
    ),
    "maintenance.error.restart_unavailable": (
        "Rien ici ne relancerait Silene : arrêtez-le puis relancez-le vous-même."
    ),
    "credentials.missing.title": "Identifiants à ressaisir",
    "credentials.missing.lead": (
        "Les identifiants de la source ne sont pas sur cette installation (une sauvegarde "
        "ne les contient jamais) : ressaisissez-les avant de publier depuis cette source."
    ),
    "credentials.missing.action": "Ressaisir les identifiants",
}


def _merge(catalogue: dict[str, str], extra: dict[str, str]) -> None:
    clash = sorted(set(catalogue) & set(extra))
    if clash:
        raise RuntimeError(f"i18n keys defined twice: {clash}")
    catalogue.update(extra)


def _load_surfaces() -> None:
    """Catalogues kept beside their surface (lots L6-d, L6-e).

    The dashboard; the error catalogue (``errors.<code>``, decision I-35);
    the console's pages; the expert configuration; the public home page.
    """
    from app.admin_ui.messages import console, errors, expert
    from app.dashboard import messages as dashboard
    from app.landing import messages as landing

    for surface in (dashboard, errors, console, expert, landing):
        _merge(EN, surface.EN)
        _merge(FR, surface.FR)


_load_surfaces()

_CATALOGUES: dict[str, dict[str, str]] = {"en": EN, "fr": FR}


def _coerce_lang(raw: str | None) -> str | None:
    if not raw:
        return None
    head = raw.split(",", 1)[0].strip().lower()
    if not head:
        return None
    # Accept-Language values look like "fr-CA;q=0.8" — split on "-" / ";".
    head = head.split(";", 1)[0]
    head = head.split("-", 1)[0]
    if head in SUPPORTED_LANGS:
        return head
    return None


def _config_default_lang() -> str | None:
    """Return ``AppConfig.default_language`` when set, else ``None``.

    Imported lazily so :mod:`app.i18n` stays free of the container
    dependency at import time (critical: ``container`` itself pulls
    config, which pulls Pydantic models that haven't finished loading
    when i18n is imported for the first time).
    """

    try:
        from app.dependencies import container

        raw = container.config_manager.config.default_language
    except Exception:
        return None
    return _coerce_lang(raw)


def resolve_lang(request: Request | None) -> str:
    """Pick the best supported language for a request.

    ``request`` may be ``None`` (unit-test context); the resolver then
    falls through to the config → env default → English.
    """

    if request is not None:
        q = (request.query_params.get("lang") or "").strip().lower()
        coerced = _coerce_lang(q)
        if coerced:
            return coerced
        cookie = request.cookies.get(LANG_COOKIE, "")
        coerced = _coerce_lang(cookie)
        if coerced:
            return coerced
        header = request.headers.get("accept-language", "")
        coerced = _coerce_lang(header)
        if coerced:
            return coerced
    cfg_lang = _config_default_lang()
    if cfg_lang:
        return cfg_lang
    env = (env_str("DEFAULT_LANG", "") or "").strip().lower()
    coerced = _coerce_lang(env)
    return coerced or DEFAULT_LANG


class Translator:
    """``t(key)`` bound to one language; ``t.lang`` says which.

    Missing keys fall back to the English catalogue, then to the raw
    key: a typo never 500s the page.
    """

    def __init__(self, lang: str) -> None:
        self.lang = lang if lang in _CATALOGUES else DEFAULT_LANG
        self._catalogue = _CATALOGUES[self.lang]

    def __call__(self, key: str) -> str:
        if key in self._catalogue:
            return self._catalogue[key]
        if key in EN:
            logger.debug("i18n_missing_key", extra={"lang": self.lang, "key": key})
            return EN[key]
        logger.warning("i18n_unknown_key", extra={"lang": self.lang, "key": key})
        return key


def translator(lang: str) -> Translator:
    """Return a callable ``t(key)`` bound to ``lang`` (English when unknown)."""
    return Translator(lang)
