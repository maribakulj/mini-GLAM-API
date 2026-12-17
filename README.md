# Silene

**A plug-and-play, safely-exposed public API for the collections of small heritage institutions (GLAM: Galleries, Libraries, Archives, Museums).**

Silene exists for a simple reason: small GLAM institutions have *data* — an Omeka S site, an OAI-PMH repository, a spreadsheet export, an Elasticsearch, OpenSearch or Solr index — but rarely a software team. They still deserve to publish a clean, stable, secured public API on top of that data, without hiring a developer and without rewriting the backend they already run.

Silene is the middle layer that makes this possible. It sits between the public and the existing backend, learns how to read it through **standard configuration menus** (no code, no custom query DSL to learn), and exposes a normalized, safe API in front of it.

### What it does today

1. **Normalize** — turn heterogeneous backend records into a stable public `Record` schema via a configuration-driven mapper (no code required, just a YAML or an admin-UI form).
2. **Protect** — publish nothing until an administrator says what is public: a publication policy (status, visibility predicate, collections, per-field approved uses, key capabilities) is compiled into every backend request; never expose the raw backend query DSL, enforce a configurable `SecurityProfile` (page size, pagination depth, facet buckets), and rate-limit callers.
3. **Observe** — emit structured JSON logs and Prometheus metrics, persist an auditable usage log, and surface backend health.

> Silene does not replace your source search engine, ILS, DAMS, or portal. It is a **normalizing, protective facade** that plugs on top of what you already run, and that can later serve as the base for an MCP connector (see SPECS §4).

> **"But I don't have anything yet."** If your institution does not
> already run a SIGB / DAMS / archive CMS, Silene is *not* the right
> answer by itself — it is a publication layer, not a content
> management system. The usual low-cost pairing is to install
> [Omeka S](https://omeka.org/s/) (free, open-source, widely used for
> small heritage collections) and point the Silene *setup assistant*
> at it: Silene reads Omeka S through its REST API (lot L4), copies the
> records into its own store and publishes only what you approve.
> Omeka handles the CMS + storage side; Silene handles the public API
> + aggregator-facing OAI-PMH + IIIF passthrough. No additional dev
> needed.

### Who it is for

- **Small archives, libraries, museums, galleries** that host their own data but do not have IT or software-engineering staff on hand.
- **Librarians, archivists, documentalists, curators** who need to expose their holdings to a portal, a partner, or an aggregator, and want to do so *safely* without improvising a custom API.
- **Consortiums and aggregators** that need a predictable, stable contract regardless of which backend each member institution happens to run.

You should **not** need to write Python, a query DSL, or a REST spec to deploy it. If you can edit a settings form, you can run Silene.

A public **landing page** (Sprint 28) lives at `/` and introduces Silene
to first-time visitors — three collection profiles (library / museum /
archive), nine importers, the outbound OAI-PMH provider, and a
*Start the setup wizard* CTA. `/about` explains design principles
and positioning. Both pages render without JavaScript and degrade
gracefully when the backend is offline.

**Bilingual by default (Sprint 29).** The landing page and `/about`
render in English or French depending on a `?lang=fr` / `?lang=en`
query parameter, a `silene_lang` cookie, or the browser's
`Accept-Language` header. A `SILENE_DEFAULT_LANG=fr` environment
variable lets a francophone deployment (Koha / PMB / AtoM / Mnesys /
Ligeo) boot directly in French. Since lot L6-e the whole admin console
is in both languages too: every page goes through one catalogue (EN and
FR, the same keys, checked by a static test), dates and numbers follow
the language (`15 Dec 2026, 14:05 UTC` / `15 déc. 2026, 14:05 UTC`,
`12,345` / `12 345`), and the API keeps its English messages and stable
codes (decision I-35).

### Current delivery

Silene ships as a FastAPI service with a web-based admin UI at
``/admin/*`` and a guided setup wizard. The three milestones that were
roadmap in early sprints are now in the codebase:

1. **Admin UI setup wizard** — 7 screens (backend, source, mapping,
   access, fields, keys, live test) at ``/admin/ui/setup``. Stable.
2. **Desktop previews** — *aperçu d'évaluation technique, non signé /
   technical-evaluation preview, unsigned* (decision D-6): a Windows x64
   MSI (per user) and a macOS arm64 ``.pkg``, built by Briefcase with
   ``pywebview`` and their own Python runtime. Not the installation path
   for a collection: ``silene run``, the server archive or Docker are.
   Being unsigned, they trigger SmartScreen and Gatekeeper warnings; bypass
   them only knowingly, for a file checked against the release's
   ``SHA256SUMS`` ([INSTALL.md](./INSTALL.md#desktop-bundle-technical-evaluation-preview-unsigned),
   [docs/first-launch.md](./docs/first-launch.md)). Each release run, and
   each pull request touching the desktop app (``desktop-package.yml``),
   installs them on a clean runner, runs ``silene selfcheck`` with no
   Python on the ``PATH``, launches them headless and reaches the setup
   assistant, then opens the real window on the one-time link
   (``--webview-check``, decision I-28) before uninstalling, which keeps
   the data; then they install it again and erase the data from Silene
   (*Remove Silene*, decision I-38) before the last uninstall. No Linux
   desktop package: a Linux workstation uses the server archive in user
   mode (decision I-26). Signing
   (SignPath for Windows, Developer ID for macOS) happens in dedicated
   jobs after a maintainer's approval, inactive until the accounts exist
   ([docs/signing.md](./docs/signing.md)).
3. **First-run UX** — ``silene start`` generates the admin key, opens
   the wizard via a one-time token, and persists runtime data under the
   OS-native user directory.
4. **Linux server archive** (lot L7-a, decision D-6) —
   ``silene-server-<version>-linux-<x86_64|aarch64>.tar.gz`` with a
   ``SHA256SUMS`` file: its own Python runtime, frozen dependencies, a
   hardened systemd unit and ``install.sh``, which asks before every
   change, creates the ``silene`` account, ``/opt/silene/<version>`` and
   ``/var/lib/silene``, installs offline, upgrades beside the installed
   version and rolls back by switching ``/opt/silene/current``. Declared
   for Ubuntu 22.04 and 24.04, Debian 12 and Rocky Linux 9; built and
   tested by the ``server-archive`` workflow, released with its SBOM and
   a keyless signature by ``release.yml``. See [INSTALL.md](./INSTALL.md),
   *Linux server*. The same archive is the **Linux workstation** path
   (decision I-26): extracted by an ordinary user, ``bin/silene start``
   serves on loopback with the data in ``~/.local/share/silene``, without
   root, Python or any write outside the home directory, tested on the
   same four systems ([INSTALL.md](./INSTALL.md), *Linux workstation*).
5. **Release chain** (lots L7-c, L7-e) — on a pushed ``v<version>`` tag,
   the only publishing path, ``release.yml`` reruns lint, tests, the
   real-backend suites and docker-e2e on the image it built, tests the
   upgrade from the previous release's verified image and archive
   (TST-19), then, once a maintainer approved the protected ``release``
   environment, publishes the OCI image ``ghcr.io/maribakulj/silene``
   (``linux/amd64`` and ``linux/arm64``, built natively), the server
   archives, CycloneDX SBOMs, ``SHA256SUMS``, SLSA provenance and cosign
   keyless signatures, as a draft release verified before it is
   published. A failed run is resumed with *Re-run failed jobs*, which
   never rewrites a published version. Pull requests and manual runs are
   dry runs (nothing pushed, signed or published); ``make release-dry-run``
   does the same locally. No release has been published yet: see
   [INSTALL.md](./INSTALL.md), *Verifying a release*.

Release artifacts (one set per version: the files are listed in
``SHA256SUMS``, the image is signed by digest; each ships the Apache-2.0
``LICENSE``, decision I-27):

| Artifact | For | Declared, tested in CI on |
| --- | --- | --- |
| ``ghcr.io/maribakulj/silene:<version>`` (OCI image) | servers, Docker, Kubernetes | ``linux/amd64``, ``linux/arm64`` |
| ``silene-server-<version>-linux-<arch>.tar.gz`` | Linux server (``install.sh``, systemd) and **Linux workstation** (user mode, ``bin/silene start``) | Ubuntu 22.04 and 24.04, Debian 12, Rocky Linux 9; x86_64, aarch64 |
| ``silene_api-<version>-py3-none-any.whl``, sdist | ``pip install`` | Python 3.10 to 3.13 |
| ``silene-<version>-preview-windows-x64.msi`` | Windows workstation, unsigned preview | ``windows-2025`` |
| ``silene-<version>-preview-macos-arm64.pkg`` | macOS workstation, unsigned preview | ``macos-15`` (Apple silicon) |

**Maturity honesty.** Silene is past prototype but not yet packaged as
a shrink-wrapped appliance: the Python / Docker install path is
solid, the OAI-PMH provider, OpenAPI public schema, bounded pagination,
sort / date / include_fields query parameters, and secret redaction
in admin endpoints all have regression tests. Tracking the real
feature-by-feature state lives in [CHANGELOG.md](./CHANGELOG.md); read
that before making purchasing or deployment decisions. The delivery
dossier of spec V1 §18, [docs/livraison-v1.md](./docs/livraison-v1.md)
(in French), says condition by condition what is proven, what is partial
and what waits for people (user panel, real corpora, independent
security audit, signing): V1 is not done, and releases stay
`1.0.0-rc.N`.

### Scope boundary: publication, not transformation

Silene is a **publication runtime**: it serves a public API over an
existing index, runs an admin UI, schedules imports, caches responses,
tracks usage. It is *not* a semantic transformation engine. Advanced
format conversion (rich LIDO / EAD / MARC mapping, Linked Art JSON-LD,
CIDOC CRM alignment, patrimonial date normalisation, agent fusion)
will be delegated to an **optional external document compiler** — a
separate project communicating with Silene via a CLI subprocess or HTTP
sidecar, never an in-process dependency. The built-in LIDO / EAD /
MARC importers in ``app/importers/`` stay at their current
"extract flat fields" level as a zero-dependency fallback; they are
in maintenance and do not grow new field coverage.

The rationale and the full list of what stays in Python vs. what
moves to the compiler lives in
[docs/adr-002-compiler-separation.md](./docs/adr-002-compiler-separation.md).
This is the contract contributors should read before adding semantic
features to ``app/schemas/``, ``app/mappers/`` or ``app/importers/``.

**Guides in English and French (lot L8-c).** The user-facing guides —
Silene in ten minutes, operating Silene, using the public API,
compatibility, troubleshooting, privacy, glossary and error catalogue —
exist page for page in both languages under
[docs/guide/README.md](./docs/guide/README.md) (*guides en français et en
anglais*). The glossary and the error catalogue are generated from the
console's own catalogue; a test keeps the two languages in step. This
README, INSTALL and SECURITY stay the English reference.

---

## Table of contents

- [Feature overview](#feature-overview)
- [Architecture](#architecture)
- [Requirements](#requirements)
- [Quickstart](#quickstart)
- [Operator CLI](#operator-cli)
- [Configuration](#configuration)
  - [Backend types](#backend-types)
- [Security model](#security-model)
- [Observability](#observability)
- [Public API](#public-api)
- [Admin API](#admin-api)
- [Admin web UI](#admin-web-ui)
- [Runtime paths & environment](#runtime-paths--environment)
- [Development](#development)
- [Project layout](#project-layout)
- [Scope & roadmap](#scope--roadmap)
- [License](#license)

---

## Feature overview

| Area | What you get |
| --- | --- |
| **Public API** | `GET /v1/search`, `/v1/records/{id}`, `/v1/facets`, `/v1/suggest`, `/v1/collections`, `/v1/schema`, `/v1/auth/whoami`, `/v1/livez`, `/v1/readyz`, `/v1/openapi.json` |
| **Response formats** | JSON default; `?format=csv` on `/v1/search`; JSON-LD via `Accept: application/ld+json` or `?format=jsonld` |
| **Pagination** | `page` + `page_size`, always bounded by `max_depth` (no cursor, no deep-pagination bypass). Exhaustive traversal is only offered to harvesters through OAI-PMH resumption tokens. |
| **Query policy** | Unknown-param rejection, filters/facets/sorts/`include_fields` limited to the uses each field is approved for, hard caps on `q`/filter/`include_fields`, strict boolean parsing |
| **Mapping** | 9 modes (`direct`, `constant`, `split_list`, `first_non_empty`, `template`, `nested_object`, `date_parser`, `boolean_cast`, `url_passthrough`) with dispatch-dict handlers |
| **Caching** | `Cache-Control` + `Vary: Accept` + **weak** `ETag` (`W/"…"`), a digest of the exact representation sent (body + media type). Every request, conditional or not, queries the backend; `If-None-Match` → `304` only when the freshly rendered body is unchanged, so writes made outside Silene (another indexer, a reindex) are always seen on revalidation. The `304` saves bandwidth, not backend load (`docs/decisions-phase2.md`, DP-3). `*` is never honoured. The ETag also carries the publication revision, so a policy change invalidates every cached copy. `public` only for an anonymous request while the publication is `public`; `private` for any request carrying a key (its capabilities may be what allowed the answer) and for `partners`/`private` publications. |
| **Security profiles** | Ship with `prudent` and `standard`; add your own via config |
| **Publication** | `unpublished` (fresh install: every public route answers `503 unpublished` without calling the backend) / `private` (keys with `preview`) / `partners` (any partner key) / `public` (anonymous callers get `anonymous_capabilities`) / `suspended` (emergency cut, one click) |
| **Keys** | Admin keys never reach the public API; partner keys carry capabilities (`search`, `csv`, `oai`, `preview`) and an optional per-key quota, both editable on the admin *API keys* page (the wizard's first key gets `preview` when it publishes privately); an invalid key is always a `401`, `/v1/auth/whoami` included; optional HMAC pepper for stored hashes (`SILENE_API_KEY_PEPPER`) |
| **Rate limiting** | Per-subject limiter for public traffic (in-memory by default, Redis opt-in via `SILENE_RATE_LIMIT_REDIS_URL`); dedicated per-IP limiter on `/admin/login` |
| **Security headers** | `X-Content-Type-Options`, `Referrer-Policy`, `X-Frame-Options` + CSP on `/admin`, HSTS when the declared public address is https, `Host` checked against it (`400 invalid_host`), CORS off by default; `/docs` hidden in production |
| **Admin UI** | Jinja2 autoescape, CSRF double-submit on every POST, rotate + revoke + sign-out-everywhere flows |
| **Admin API** | Config CRUD, validation, test-query + `/admin/v1/debug/translate` (DSL preview), paginated `/admin/v1/usage`, `/admin/v1/storage/stats` |
| **Observability** | Prometheus `/metrics` (always auth-gated: admin key or `SILENE_METRICS_TOKEN`), structured JSON logs with `request_id` / `key_id` / `trace_id` / `span_id` / `latency_ms`; opt-in OpenTelemetry via `SILENE_OTEL_ENDPOINT` |
| **Storage** | SQLite state DB with hot-path indexes; versioned migrations (`silene migrate`); background retention purge. The mirror store (`data/mirror.sqlite3`, SQLite FTS5, lot L3) is the only place Silene writes records |
| **Backends** | Elasticsearch 7.17 and 8.15, OpenSearch 1.3 and 2.19, Apache Solr 9.11 and 10.1 (the versions the CI matrix runs against; others are untested) via `backend.type` (see [Backend types](#backend-types)); `BackendAdapter` Protocol for adding new backends (see `docs/backends.md`). |

---

## Architecture

Silene reads from one source per installation (`backend.type`): a
search engine it queries live and never writes to, or its own store,
filled by imports and synchronisations (decisions D-1, D-2).

```
                 Public caller (portal, partner, aggregator)
                                    │ HTTPS
┌───────────────────────────────────▼─────────────────────────────────────┐
│                         FastAPI application                             │
│                                                                         │
│  Public API /v1/*  ──▶  QueryPolicyEngine  ──▶  BackendAdapter          │
│  OAI-PMH /v1/oai        (publication policy,     (typed errors,         │
│        │                 SecurityProfile)         version gate)         │
│        └──▶ SchemaMapper (public Record)              │                 │
│                                                       │                 │
│  Admin API /admin/v1/*  ──▶ configuration, keys,      │                 │
│  Admin UI  /admin/*         sessions, usage, quotas   │                 │
│  (wizard, Omeka S           (SQLite state DB)         │                 │
│   assistant, imports)  ──▶ importers and sync jobs    │                 │
│                                       │               │                 │
└───────────────────────────────────────┼───────────────┼─────────────────┘
                     writes (only here) │               │ reads (one source,
                                        ▼               ▼  `backend.type`)
           ┌──────────────────────────────┐   ┌───────────────────────────┐
           │ Silene's own store           │   │ Elasticsearch 7.17 / 8.15 │
           │ SQLite FTS5, type `mirror`   │   │ OpenSearch 1.3 / 2.19     │
           │ fed by Omeka S REST, OAI-PMH,│   │ Apache Solr 9.11 / 10.1   │
           │ CSV, MARC, LIDO, EAD files   │   │ read-only, never written  │
           └──────────────────────────────┘   └───────────────────────────┘
             (also read by the adapter when `backend.type: mirror`)

Cross-cutting: security headers • CORS • rate limit • structured logs
(structlog) • Prometheus /metrics
```

---

## Requirements

- **Python 3.10+** (3.12 recommended).
- Read-only access to an Elasticsearch (**7.17** or **8.15**) or OpenSearch (**1.3** or **2.19**) cluster, or to an Apache Solr (**9.11** or **10.1**) core or collection, for real queries; these are the versions tested in CI. The full, generated matrix (tested versions, closed supported ranges, interfaces, visibility) is [docs/compatibility.md](./docs/compatibility.md). Silene never writes to it (decision D-2).
- POSIX filesystem for the SQLite state DB and the bootstrap admin key sidecar file (0600 perms).

The test suite runs fully offline with an in-memory fake adapter and `httpx.MockTransport` — no backend is required to develop or CI.

---

## Quickstart

```bash
# 1. Install (creates a virtualenv via scripts/setup.sh).
./scripts/setup.sh

# 2. Initialize config + state DB + bootstrap admin key.
silene init

# 3. Start the service with auto-reload.
silene run --reload
```

Open:

- **Liveness / readiness**: http://127.0.0.1:8000/v1/livez and http://127.0.0.1:8000/v1/readyz
- **Metrics**: http://127.0.0.1:8000/metrics (admin key or `SILENE_METRICS_TOKEN` bearer)
- **Admin UI**: http://127.0.0.1:8000/admin/login
- **OpenAPI**: http://127.0.0.1:8000/v1/openapi.json

The first `silene init` on a fresh machine will either honour `SILENE_BOOTSTRAP_ADMIN_KEY` or generate a random admin key and store it at `data/bootstrap_admin.key` with `0600` permissions. **Copy that key now** — it is needed to log into the admin UI and to authenticate admin API calls.

---

## Operator CLI

`silene` is a small wrapper around uvicorn that exposes the usual operator workflows:

| Command | Purpose |
| --- | --- |
| `silene init [--force]` | Write configuration revision 1 (the legacy `config/silene.yaml`, else the seed, else the defaults) + state DB + bootstrap admin key; `--force` writes a new revision with the defaults; refused while a server runs on the home (`config_service_running`) |
| `silene run [--host H] [--port P] [--reload]` | Start the service (default `127.0.0.1:8000`). A restore prepared from the console is switched in first, before any database opens; exit 75 after "restart now" (decision I-33) |
| `silene check-config` | Validate the on-disk config (cross-field rules included) |
| `silene check-backend` | Probe the configured backend: its health, product and version (fails on an unsupported version) |
| `silene print-paths` | Show effective config (active revision) / state-db / bootstrap-key paths |
| `silene config status [--json]` | Active configuration revision, seed declared and whether it changed since its last import, legacy file left aside |
| `silene config revisions [--json]` | The revisions kept, newest first (`*` marks the active one) |
| `silene config rollback N [--confirm-widening A:T] [--reason R] [--json]` | Revision n+1 with the content of revision N. Service stopped (refused while a server runs on the home: use the API or the History page). Exit 3 when it would expose more (`--confirm-widening` with the pair the refusal names), 4 refused |
| `silene config import [FILE] [--confirm-widening A:T] [--reason R] [--json]` | Revision n+1 with the content of the seed (or FILE). Service stopped; exit codes as for `rollback` |
| `silene selfcheck --json` | Check what the mirror store needs: SQLite 3.37+ with FTS5, a local (not network-shared) `SILENE_HOME`, a free instance lock; exit 1 otherwise |
| `silene update migrate [--label L] [--json]` | Back up (`SILENE_HOME/backups/auto-*.silene-backup`), then migrate the state database and mirror store; restore the backup on failure (decision I-12). `silene run`/`start` do the same at start. Service stopped |
| `silene backup create [--label L] [--without-mirror] [--json]` | A manual backup now (`SILENE_HOME/backups/manual-*.silene-backup`), the service running or not (hot copies through SQLite's backup API). Refused, before anything is written, when the disk lacks room (`backup_insufficient_space`). Never deleted by Silene (decision I-34) |
| `silene backup list [--json]` | The backups, newest first, with the retention advice (more than 10 manual backups, free space below the largest one, the pre-migration backup that would no longer fit) |
| `silene backup verify NAME\|PATH [--json]` | Every member against its SHA-256; a changed byte, a member the manifest does not list or a newer format is refused |
| `silene backup restore [NAME\|PATH] [--cancel] [--json]` | Service stopped: back up the present state (`auto-pre-restore-*`), then switch the archive in, in one journalled step. Service running: prepare it (checked, staged), applied at the next start. Either way the publication is suspended by a new configuration revision written in that switch (`restored_from_backup`, decisions I-19, I-33). The backend credentials carry over only from an archive of this installation, not uploaded, to a backend of the same origin; otherwise they are to re-enter. `--cancel` drops a prepared restore. Exit 2 refused (nothing changed), 1 abandoned (the previous state kept) |
| `silene backup delete NAME [--json]` | Delete a backup (refused for the pre-restore backup of a prepared restore) |
| `silene update restore --backup PATH [--json] [--rollback]` | `silene backup restore` with the service stopped, for `install.sh` and `update apply`. `--rollback` (the automatic rollback of `update apply`, its own backup) takes no pre-restore backup and writes no suspension |
| `silene update mark-restored --archive NAME [--json]` | Suspend the publication by a new configuration revision after a restore made by other means (`install.sh --rollback` from a pre-upgrade copy; decisions I-19, I-33) |
| `silene update capabilities [--json]` | The update contract this version speaks (`silene-update`, version 3), read by `install.sh` before it hands an upgrade over; reads no data |
| `silene update apply --new VERSION [...]` | Server archive upgrade, run as root by `install.sh --upgrade`: stop, migrate as the service user, switch `/opt/silene/current`, install the new systemd unit once the migration succeeded, check `/v1/livez`, roll back on failure (exit 0 updated, 1 migration failed, 2 rolled back, 3 needs a human, 4 refused). See INSTALL.md |

Equivalent `make` targets (`make setup`, `make init`, `make dev` for the auto-reload loop, `make run` for a production-style local start, `make check-config`, `make check-backend`, `make print-paths`, `make test`) are provided for convenience.

---

## Configuration

The configuration is a YAML document kept as **immutable revisions**
under `SILENE_HOME/config/revisions/<n>/` (the YAML and a manifest: date,
admin key, reason, digest, publication revision); `config/active.json`
names the active one (decisions I-31, I-32). A fully annotated example
ships in `examples/config.yaml`.

- **Revision 1.** At the first start (or `silene init`), an existing
  `config/silene.yaml` (an installation older than the revisions) becomes
  revision 1 and is renamed `config/silene.yaml.imported`; otherwise the
  **seed** named by `SILENE_CONFIG_SEED` does (imported unpublished:
  publishing stays an explicit, checked action); otherwise the defaults.
  A backup is taken first when there is data (I-12).
- **Every change** (admin API, console, wizard, suspension) writes revision
  n+1: staged in a temporary directory, renamed, then the pointer is
  replaced (`os.replace`). A crash leaves the old revision or the new one,
  whole, with the secrets it cites (`secrets/backend_password.<n>`, never
  overwritten); the next start removes what an interrupted write left.
  20 revisions are kept; a secret goes when no kept revision cites it.
  Files are `0600`, directories `0700`, symbolic links refused (the seed
  may be one: a Kubernetes ConfigMap is).
- **The seed only creates revision 1.** A later edit of it is reported
  (dashboard, `silene config status`, `GET /admin/v1/config/revisions`,
  a `config_seed_changed` log line at start) and applied only when an
  operator imports it: `silene config import`, `POST
  /admin/v1/config/import` or the *History* page. A restart never
  undoes a suspension or an unpublication made in the console.
- **Rollback** writes revision n+1 with the content of revision k (config
  and secrets together), through the same checks as any change; the
  publication revision only moves forward and the active service state
  is kept (unpublished stays unpublished, suspended stays suspended with
  its reason; the access mode of k applies at resume). A rollback or an
  import that exposes more than the active configuration (access mode,
  scope, field x use, anonymous capabilities, OAI, source, or any field
  not reviewed as neutral) answers `409 rollback_widens` /
  `409 import_widens` with the axes, until it is confirmed for that exact
  pair (active revision, target); a change landed meanwhile makes the
  confirmation a `409 conflict`. A rollback or an import never moves the
  state database: the active `storage.sqlite_path` is kept, with a
  warning when the target named another (decision I-39); move it through
  the expert configuration or `SILENE_STATE_DB_PATH`, and restore a
  backup to get earlier keys back.
- Each request answers under one revision (DP-12); each job records the
  revision it was submitted under, and a synchronisation caught by a
  revision it cannot serve (another backend, another projection) stops.

### Top-level sections

```yaml
backend:          # Where to talk to the search engine
storage:          # Where the SQLite state DB lives
schema_profile:   # library | museum | archive | custom (default: library)
security_profile: # Name of the profile applied to public requests
profiles:         # Declared profiles (prudent, standard, your-own…)
auth:             # Admin bootstrap, cookie hardening, session TTL
cors:             # off | allowlist | wide_open
cache:            # Public response TTL + kill-switch
rate_limit:       # Public + admin-login limits
network:          # Public address, trusted reverse proxies, allowed Host names
publication:      # What is public, to whom, and how each field may be used
mapping:          # Public field → backend source rules
query_fields:     # Public filter/sort/facet names → backend fields, date
                  # fields, pagination tiebreaker
imports:          # enabled: false — the only write path (see Security model)
oai:              # enabled: false — opt-in OAI-PMH provider
```

### Backend types

`backend.type` names what Silene reads; Silene never writes to it
(decision D-2).

| `backend.type` | `backend.url` | `backend.index` |
| --- | --- | --- |
| `elasticsearch` | the cluster, `https://es.internal:9200` | an index or alias |
| `opensearch` | the cluster, `https://os.internal:9200` | an index or alias |
| `solr` | the Solr server **without** `/solr`, `http://localhost:8983` | a core (standalone) or a collection or alias (SolrCloud) |
| `mirror` | none | none: Silene's own store, filled by imports |

**Load sent to the source** (direct mode: `elasticsearch`, `opensearch`,
`solr`; decision I-53, spec V1 SEC-13). A `mirror` block refuses these
settings (no source to protect).

| Setting | Default | Bounds | Meaning |
| --- | --- | --- | --- |
| `backend.timeout_seconds` | 15 | > 0, ≤ 600 | Longest one attempt waits, cut to what is left of the deadline |
| `backend.max_retries` | 2 | 0–10 | Retries of a connection refused or broken, a 5xx or a 429; a read or write time-out is never retried (the source may still be working) |
| `backend.retry_deadline_seconds` | 30 | > 0, ≤ 600 | Budget of one call, retries included: no attempt starts once it is spent (`503 backend_unavailable`) and no backoff sleeps past it. Within an attempt each wait is cut to what was left when it started: a place in the connection pool; the name's resolution and the connection, all its addresses together; sending; each read. The waits add up, and a source that keeps sending slowly can make a call outlast the budget: the bound is on each wait, not on the transfer. Waiting for a place under `max_concurrent_requests` adds at most one second. `retry_backoff_seconds` (0.2) and `retry_backoff_cap_seconds` (5) are bounded 0–60 |
| `backend.address_scope` | `auto` | `auto`, `internal` | The network of the source (decision I-60): `auto` takes it from the name (internal for `localhost`, a name without a dot, `.local`, `.internal`, `.home.arpa`; public otherwise), `internal` confirms an intranet server reached by a qualified name. Set by the wizard's question, the console's *Internal network server (intranet)* box or the dashboard; neutral for the widening check |
| `backend.max_concurrent_requests` | 5 | 1–50 | Calls at the source at once, **per process**; a call that finds no place within 1 s answers `503 backend_saturated` with `Retry-After: 1`, without touching the source. With several workers the effective ceiling is workers × this value: logged at start (`source_concurrency_ceiling`) and shown in `GET /admin/v1/status` (`backend.concurrency`) |
| `backend.circuit_breaker.failure_threshold` | 5 | 1–100 | Consecutive failures (transport, time-out, 5xx or 429 after retries; never a 4xx) that open the breaker. Read time-outs open it only when the series holds time-outs of two public callers at least, or a hard failure (decision I-61): one caller with a costly search slows itself down, never closes the source to everyone |
| `backend.circuit_breaker.open_seconds` | 30 | 1–600 | While open, every call answers `503 backend_unavailable` at once with `Retry-After` (the seconds left) and `/v1/readyz` is not ready, without a request to the source; then one trial call: success closes, failure opens again |

Every read goes through the ceiling and the breaker: search, record,
facets, direct OAI-PMH, `/v1/readyz`, the console's previews. A preview
that reads the server the public surfaces read (the publication check,
"check the source now", the wizard's probes of that server) waits for a
place among the live adapter's: under public load it may get
`backend_saturated`, the public quota being the first barrier. A probe
of a candidate on another server keeps its own ceiling. A new
configuration revision builds a new adapter, its breaker closed.
Metrics: `silene_backend_inflight`, `silene_backend_circuit_open` (the
live adapter's only: a probe never moves them),
`silene_backend_refusals_total{reason}`.

**Share of each public caller** (decision I-61, spec V1 §9.2; direct and
mirror mode). The subject of a public request is its key
(`key:<key_id>`, from any address), else its address (`ip:<address>`,
the one a declared proxy forwarded, IPv6 grouped by /64), else
`anonymous`: one subject for the quota and the share alike.

| Setting | Default | Bounds | Meaning |
| --- | --- | --- | --- |
| `rate_limit.public_max_inflight` | 2 | 1–20 | Public requests one subject has open at once, **per process**; past it, `429 concurrency_exceeded` with `Retry-After: 1` at once, without touching the source (the refusal still counts for the quota). In direct mode at most `max(1, backend.max_concurrent_requests - 1)`: one caller always leaves a place to the others. Covers every gated `/v1/*` route, not `/v1/livez`, `/v1/readyz` nor the console. With several workers the effective share is workers × this value |

Three subjects or more (several IPv4 addresses, several /64) can still
fill the ceiling, and two can still open the breaker with time-outs: a
distributed attack is for an application firewall in front of Silene,
outside V1. Metric: `silene_public_concurrency_refusals_total`.

#### Solr

Lots L2-S-a and L2-S-b (decision D-7): Solr 9.x and 10.x, standalone or
SolrCloud, **certified** in the registry on 9.11.0 and 10.1.0 (the CI
integration jobs *Integration (Solr 9.11)* and *(Solr 10.1)*), with the
closed supported ranges `9.11 ≤ v < 10` and `10.1 ≤ v < 11` (a tested
minor up to the next major: Solr removes deprecated APIs only at a
major). A Solr in a range is **level B**, like Elasticsearch and
OpenSearch (the software that fills the core is unknown, decision I-2);
outside (8.x, 9.10, 10.0, 11) it is C, and an account refused on
`/solr/admin/info/system` is D (the version cannot be checked).

- **Detection.** `/solr/admin/info/system` only, by its whole shape:
  `responseHeader.status` 0, `mode` `std` or `solrcloud`, and a `lucene`
  block with `solr-spec-version` (the version) and
  `lucene-spec-version`. A search answer, a core list, the admin page,
  an error or another product's Lucene keys are not Solr.
- **Wizard.** Step 1 offers *Apache Solr (9.x or 10.x)*; the address is
  the server without `/solr` (`http://localhost:8983`): one ending in
  `/solr` is refused with the corrected address, and an API key is
  refused (basic or bearer). *Test the connection* reads the system
  information once and records the registry evidence; step 2 asks for the
  core or collection and, left empty, *Scan the engine* lists the cores
  (one is picked for you). *Detect an engine* probes `localhost:8983` at
  `/solr/admin/info/system`, within the same budget as detection.
- **Checks before publication.** Sorts and facets need docValues, or an
  indexed, uninvertible field that is not tokenized text (without an
  error, Solr facets a field with neither as empty, and a tokenized text
  field by its words, one bucket per token); filters and the visibility
  predicate need a field Solr matches exactly (not tokenized). A sort,
  the tie-breaker or the OAI datestamp on a **multi-valued** field is
  refused: Solr 9 and 10 would order records by the smallest (ascending)
  or largest (descending) value, silently. The check also runs one
  scoped `rows=0` search: a publication scope with more values than
  Solr's `maxBooleanClauses` (1024 terms per query by default, every
  collection value and visibility value counting) is refused before
  publishing (`scope_too_large`).

- **What Silene sends.** Searches are `POST` to the core's `/select`
  with the parameters in a form body (`application/x-www-form-urlencoded`;
  a `GET` would put them in a request line Jetty caps at 8 KiB). Probes
  are `GET`: the schema API (`/schema/uniquekey`, `/schema/fields`,
  `/schema/fieldtypes`), `/admin/luke`, and the server's
  `/solr/admin/info/system`, `/solr/admin/cores` (standalone) or
  `/solr/admin/collections` (SolrCloud), read actions only. Never
  `/update` nor a request that changes a core; Solr's `read` permission
  covers `/select` whatever the method. A
  protected Solr needs `backend.auth.mode` `basic` or `bearer`
  (`api_key` is refused) and an account that may read these paths.
- **Queries.** Silene fixes `defType=edismax`, `qf` (the sources of the
  fields published for `search`), `q.op=AND`, `mm=100%`, `uf=-*` and
  `expandMacros=false` (Solr would otherwise rewrite `${name}` in any
  value) on every query; no Solr parameter is taken from the public. The user text
  is escaped word by word: Lucene operators, quotes, wildcards, `{!` and
  `field:` reach Solr as plain words (a phrase search is not supported).
  Without text the query is `*:*`. Publication scope, filters and flags
  are `fq` clauses with the `term` parser, one value per clause; date
  filters are ranges built by Silene; facets use the JSON Facet API
  (in the `json` parameter);
  every sort ends on the tie-breaker.
- **Depth.** Solr has no `max_result_window`: Silene applies its own,
  10 000 (`SolrAdapter.MAX_RESULT_WINDOW`), reported as `max_depth` and
  checked before a request leaves (`400 unsupported_operation`). The
  profile's `max_depth` stays the public limit. A search larger than Solr
  accepts (a form body over `formdataUploadLimitInKB`, 2 MiB by default,
  or more terms than `maxBooleanClauses`) is a `400
  unsupported_operation` with a neutral message, not a source failure;
  the public input limits stay far below the first, and the check
  before publication catches a scope over the second.
- **Suggestions.** On an untokenized field (a `string`), the whole value
  starts with the prefix as typed, spaces included and case-sensitive
  (the `prefix` parser, literal), as `match_phrase_prefix` on an
  Elasticsearch `keyword`. On tokenized text, every word of the prefix
  is required and the last one is a prefix, but unlike Elasticsearch's
  phrase prefix the words need not be adjacent nor in order.
- **OAI-PMH positions.** A `cursorMark` encodes the sort values of a
  record (datestamp, tie-breaker, uniqueKey): it must fit a resumption
  token (1200 characters, enough for one identifier of about 850
  bytes). Two long values (a tie-breaker apart from the uniqueKey, both
  long URIs) can exceed it: the harvest then fails with `500
  invalid_configuration` naming the cause; use the uniqueKey as
  tie-breaker. Lengths are data, not schema, so this is not checked
  before publishing.
- **Fuzzing (L2-S-c).** A seeded corpus of hostile inputs (TST-11,
  SEC-12) checks every request sent to a mocked Solr
  (`tests/security/test_v1_l2s_fuzz.py`) and runs against the real
  engines with private canary records (`tests/real_backend/test_fuzz.py`;
  on Solr, `debug=query` shows how Solr parsed each input).
- **Identifiers.** A record is looked up by the source of the public
  `id`, then by the schema's uniqueKey for a document without that field.
  The schema needs a uniqueKey: the harvest sorts on it, and without one
  the source declares no enumeration.
- **OAI-PMH.** The harvest pages with `cursorMark` on (datestamp,
  tie-breaker, uniqueKey), never with a deep `start`; a resumption
  token carries the cursor.

### Publication

A fresh install publishes nothing: every public route answers
`503 unpublished` without calling the backend, until an administrator
publishes from the setup wizard or the `publication` block.

```yaml
publication:
  status: public          # unpublished | private | partners | public | suspended
  scope:
    visibility:           # how Silene tells public records from the others
      strategy: field_predicate     # or verified_public_surface (+ evidence)
      field: visibility             # a keyword field of the index
      values: [public]
    collections:          # D-3: an alias/index, or a predicate on a field
      - id: maps
        label: Maps
        predicate: {field: fonds, values: [cartes]}
  fields:                 # one line per public field: its approved uses
    title: {display: true, search: true, sort: true, suggest: true}
    type: {display: true, filter: true, facet: true}
    description: {display: true, search: true}
  anonymous_capabilities: [search]   # csv, oai and preview are opt-in
```

- **Status.** `private` serves keys holding the `preview` capability,
  `partners` any partner key, `public` anonymous callers too (limited to
  `anonymous_capabilities`). `suspended` cuts every surface at once
  (`503 publication_suspended`); resuming restores the previous status.
  Any serving status needs a declared visibility.
- **One policy per request (DP-12).** Each public request reads the
  configuration, policy, adapter and mapper of the snapshot taken when it
  started. A change that may restrict publication (the publication block,
  a key suspended, revoked, rotated or narrowed) moves a publication
  epoch; a request that started before it answers `503
  publication_changed` with `Retry-After: 1` instead of a body built
  under the old policy. A replaced backend connection is closed once its
  requests finish, and at the latest 30 s after the change.
- **Aliases over several indices (DP-10).** When `backend.index` is an
  alias or pattern covering several indices, the publication check warns
  (never blocks): identifier uniqueness across indices cannot be
  verified, and an index lacking the identifier field is named. An
  account without `view_index_metadata` gets "not verified". Public
  requests never read alias metadata.
- **Support level (A-D).** Publishing measures the source: who answers
  (version, product), what it can do, and whether visibility is proven,
  against the connector registry. **A** is a certified application
  profile on a tested version; **B** ("compatible under conditions") a
  certified engine or protocol, or a supported but untested version:
  Elasticsearch and OpenSearch cap at B, since the software that fills
  the index is unknown. **C** (experimental connector, version outside
  the supported range, missing capability) is refused with `400
  support_level_refused` unless `publication.level_override` acknowledges
  it (`reason`, `acknowledged_at`; it moves the revision and shows in the
  dashboard's Security zone, where an expert enters it: a reason of 10 to
  1000 characters and a confirmation, offered only once a check measured
  level C; also `POST /admin/v1/support-level/acknowledgement`). The server stamps an accepted
  acknowledgement with `source`, a digest of the backend type, URL, index,
  version and the C reasons: another source or other reasons need a new
  acknowledgement (submit it without `source`). **D** (no usable
  connector, access refused, no visibility proof) is never published; a
  serving publication found at D by *Check the source now* (or `POST
  /admin/v1/support-level/check`) is suspended with its reason. An
  unreachable source changes nothing.
- **Least-privilege engine accounts.** The cluster root needs the
  `monitor` privilege. An account with only `read` and
  `view_index_metadata` on the index gets 403 there, which is not a
  refusal: Silene reads the indices' `index.version.created` instead,
  which proves the product and a lower bound on the version, and grades
  the source B with "cluster version not verified" (C if that bound is
  past every supported range). A 401, or a refusal on the index itself,
  is D. `monitor` stays optional on Elasticsearch (it opens the whole
  cluster state); on OpenSearch the single action `cluster:monitor/main`
  is recommended.
- **Scope.** The visibility predicate, and the collection predicates when
  `?collection=` narrows a request, are compiled into **every** backend
  request: search, facets, suggestions, record lookups, OAI-PMH lists,
  `GetRecord` and `Identify`. A record outside the scope is a plain `404`,
  identical to a missing one, and counts nowhere. Only the publication
  policy can issue the scope objects the adapters accept.
- **Fields.** A mapped field is used only for what it is approved for:
  `display` (records, JSON-LD, CSV, schema, suggestions), `search`,
  `filter`, `facet`, `sort` (`<field>_asc`/`_desc`) and `suggest` (one
  field). Every use but `display` requires `display`: a field that is not
  published would otherwise leak through facet buckets, counts or order.
  A field the wizard discovers starts with no use. An unapproved use —
  including `q=` when no field is approved for search — is refused
  (`400 forbidden`) and never reaches the backend. The sources of an
  approved field (all `sources` of `first_non_empty`, the
  `allowed_fields` of a `template`) count as that field.
- **Revision.** Every change of the block bumps `publication.revision`
  (server-managed: a submitted value is ignored). ETags and OAI-PMH
  resumption tokens carry it, so a policy change invalidates them.
- **One apply path.** `PUT /admin/v1/config`, config import, the settings
  form and the wizard all go through the same service: a configuration
  that serves records is first checked against the index (`_field_caps`),
  and a blocking problem refuses it (`400 capability_check_failed`, the
  live configuration is unchanged). The swap is a compare-and-swap: a
  change prepared while another one landed (an emergency suspension,
  say) is refused with `409 conflict` and must be redone.

`query_fields` is how public names reach the backend. Map a text field to
its keyword sub-field (`title: title.keyword`) to sort and facet on it with
Elasticsearch 8. Every sort ends with `query_fields.tiebreaker`, a unique
keyword field, so pagination is stable. Elasticsearch 8 refuses to sort on
`_id`, so the tiebreaker defaults to the backend field mapped to `id`
(or `id`) and must be a `keyword` field in your index.

The `schema_profile` knob (Sprint 23 + 26) widens the public Record
shape when the deployment needs it:
- `museum` adds `museum: { inventory_number, artist, medium, dimensions,
  acquisition_date, current_location }` and enables the IIIF passthrough
  at `/v1/manifest/{id}` when `links.iiif_manifest` is mapped.
- `archive` adds `archive: { unit_id, unit_level, extent, repository,
  scope_content, access_conditions, parent_id }` — populated by EAD
  imports (Sprint 26) or by any backend that can surface those fields.
- `library` keeps the lean shape (`id, type, title, description,
  creators`).
- `custom` disables the auto-suggest hints for operators who want to
  drive every mapping rule by hand.

Mapping keys may use a dotted form (`museum.inventory_number`,
`archive.scope_content`, `links.iiif_manifest`) to feed the sub-blocks;
an empty sub-block is dropped from the response so a library deployment
never sees a stray `museum: {}` or `archive: {}`.

### Security profile

Profiles tune every public-request enforcement point at once:

```yaml
profiles:
  prudent:
    allow_empty_query: false
    page_size_default: 20
    page_size_max: 50
    max_facets: 3
    max_buckets_per_facet: 20
    max_depth: 2000
```

The engine rejects any request that would violate the active profile with a typed error (`invalid_parameter`, `forbidden`, `unsupported_operation`, `missing_parameter`).

### Mapping modes

| Mode | What it does |
| --- | --- |
| `direct` | `doc[source]` as-is |
| `constant` | Emits a fixed string |
| `split_list` | `doc[source].split(separator)` with trimming |
| `first_non_empty` | First truthy value across `sources` |
| `template` | `string.Template.safe_substitute(doc)` |
| `nested_object` | Pass-through if the source is an object |
| `date_parser` | Keeps the source text in `display`; fills `start`/`end`/`sort` only for a sure reading: `1850` → 1850-01-01…1850-12-31, `1850-03` → the month, an ISO-8601 date or datetime → that day. `ca. 1700` or `1850?` keep their text, no bounds. Mapped to `date` it fills the whole object, to `date.start`/`date.end` that slot |
| `boolean_cast` | Python truthiness of the source value |
| `url_passthrough` | Keeps the value only if it is a clean `http(s)://host/...` URL (no credentials, whitespace or control characters). Every `links.*` field gets the same check whatever its mode |

### Cross-field validation

The config is validated by Pydantic + custom `model_validator`s that check:

- `security_profile` exists in `profiles`.
- A serving `publication.status` has a declared visibility; at most one field is approved for `suggest`, and it is displayed too.
- `cors.mode` ∈ {`off`, `allowlist`, `wide_open`}.
- Every field named in `publication.fields` is mapped, every approved use has a backend field, and `query_fields.fields` translates only names an approved use needs.
- Any `required`/`recommended` mapping rule declares at least one of `source`, `sources`, `constant`, or `template`.

Invalid configs fail `silene check-config` fast with a structured error.

---

## Security model

Silene was hardened against a full audit; the highlights that matter most in production:

- **Bootstrap admin key** is never the legacy `admin-change-me`. If no key is provided via env or config, a random token is generated (dev only) and persisted at `data/bootstrap_admin.key` with `0600` perms. In production (`SILENE_ENV=production`) the service refuses to start if no explicit key is available.
- **Secrets never leak to YAML.** `ConfigManager.save()` strips `auth.bootstrap_admin_key` before writing; in-memory config keeps the secret.
- **Usage log never stores the raw API key.** The audit middleware resolves `x-api-key` to the public `key_id` label; anonymous or invalid-key traffic falls back to the client host.
- **Admin session cookie** defaults to `Secure=true` + `SameSite=strict` (SEC-14), with a configurable TTL (default 12 h) enforced at the DB level and purged on read. One exception (decision I-28): on the desktop launcher's own loopback server, a request from the machine itself (loopback `Host` and peer, no relay header), with no public address declared and `SameSite` `strict` or `lax`, gets the cookie without `Secure` (still `HttpOnly`), because WebKit may drop a `Secure` cookie on `http://127.0.0.1`. Only the launcher's in-memory flag enables it, never a variable or a configuration key; `silene run`, `silene start`, the server archive and the image always send `Secure`.
- **Brute-force guard on `/admin/login`** — a dedicated per-IP rate limiter runs **before** credential verification (default 10 attempts / 5 min).
- **SSRF hardening** — every client towards a source (engine, OAI-PMH, SRU, Omeka S, Koha, AtoM, CollectiveAccess; detection and the assistant included) comes from `app.network.egress.source_client` (decision I-58, SEC-11; a static test keeps every other client of `app/` to a closed list of nine functions, none towards a source, and each new source client proves its connections use the guard): redirects are never followed, and at each new connection the host name is resolved, every address checked, and a checked address connected to (no second resolution). Link-local (cloud metadata `169.254.169.254`, `fe80::/10`), other cloud metadata (`100.100.100.200`, `fd00:ec2::254`), the IETF protocol block `192.0.0.0/24`, unspecified, multicast, broadcast and reserved addresses are always refused; an IPv6 address that carries an IPv4 one (mapped, compatible, NAT64 `64:ff9b::/96` and `64:ff9b:1::/48`, 6to4, Teredo) has the strictest class of the addresses it leads to, and the benchmarking range `198.18.0.0/15` is internal; the network of a source is declared, never learned (decision I-60): `localhost`, `*.localhost`, a name without a dot (Docker, Compose, Kubernetes services) and the suffixes `.local`, `.internal`, `.home.arpa` are internal by their name, a literal address by its own class, and any other name is public unless the operator ticks *Internal network server (intranet)* (`backend.address_scope: internal`, or `address_scope` on an import source). A public name that resolves to an internal address is refused (`internal_not_confirmed`: DNS rebinding, or an intranet name not yet confirmed), a confirmed internal name that resolves to a public address too (`public_not_expected`); the guard keeps no state, so the answer is the same in every client and after every restart. The wizard, the assistant and the console ask once when a qualified name resolves internal, before anything is sent; the dashboard offers the confirmation for a live source. A refusal is `503 backend_unavailable` (reason `destination_refused` on admin surfaces only). Source clients connect directly: `HTTP(S)_PROXY` is not used for a source, whose destination could not be checked through a proxy. TLS is verified with the system's trust store (or `SSL_CERT_FILE`): an untrusted certificate fails the handshake before any credential is sent.
- **Bounded load on the source** (decisions I-53, I-61) — at most `backend.max_concurrent_requests` calls at once per process, at most `rate_limit.public_max_inflight` requests at once per public caller, a circuit breaker after consecutive failures (time-outs of one caller alone never open it), no retry after a read time-out, a global budget per call, and no costly query operator (see *Backend types*).
- **Security headers** — `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY` + CSP on `/admin`, HSTS (`max-age=31536000`) when `network.public_base_url` is https and the request arrived over https (decision I-18).
- **Host and forwarded headers** — once `network.public_base_url` is declared, any other `Host` (beyond `network.allowed_hosts`) gets `400 invalid_host` and links are built on the declared address, never on `Host`; `localhost`, `127.0.0.1` and `::1` pass only from a loopback TCP peer without any relay header, `Via` included (decision I-17); `X-Forwarded-For`/`-Proto` are believed only from `network.trusted_proxies` (IP addresses or networks), `Forwarded` never. The block was called `proxy` before decision I-16; a `proxy:` key is refused at load.
- **CORS off by default** (`cors.mode: off`); enable via `allowlist` (explicit origins) or `wide_open` (`*`, credentials disabled).
- **Admin UI is autoescaped Jinja2.** `templates.env.autoescape = True` is asserted explicitly, and no route builds HTML via string concatenation.
- **Key labels are regex-validated** (`^[a-zA-Z0-9_.-]{1,64}$`) at creation and on status-action routes.
- **Key roles.** Every API key is `public` (default) or `admin`. Only `admin` keys reach `/admin/*`, the admin UI login and `/metrics`; a partner key can never administer the service, and an admin key is refused (`403`) on the public API: it is not a partner key.
- **Read-only, always.** Silene never writes to the engine it reads (decision D-2): imports write only to its own store, which a `backend: {type: mirror}` instance reads instead of an engine (decision I-15); against an engine, *Run now* and uploads answer `409 imports_unavailable`.
- **No outbound call by default.** The update check (GitHub release API) is off until an operator turns it on in the dashboard's *Maintenance* card (`maintenance.release_check`, decision D-8); it then sends `User-Agent: Silene` with no version or instance identifier, once a day.
- **`/metrics` is always protected** (decision DP-11): the admin key, or the `SILENE_METRICS_TOKEN` bearer token for a scraper.
- **Nothing is published by default.** A fresh install answers `503 unpublished` on every public route without calling the backend; publishing needs a declared visibility, and its predicate is compiled into every backend request (see *Publication*).
- **OAI-PMH is opt-in** (`oai.enabled: false`) and, once on, needs the `oai` capability, serves the publication scope only and shares the public rate limit.
- **Record ids cannot escape the index.** An id is always sent as one percent-encoded path segment of `/{index}/_doc/`, ids with control characters or over 512 characters are refused with `400`, and the public responses never name the backend, its version or its index.
- **Backend credentials stay bound to their origin.** Changing `backend.url` to a new host drops stored credentials instead of sending them there. `password_env`/`token_env` may only name variables starting with `SILENE_BACKEND_` (or listed in `SILENE_SECRET_ENV_ALLOWLIST` at startup). Secrets typed in the wizard are written to `SILENE_HOME/secrets/` with mode `0600` and referenced by `password_file`/`token_file`, never stored in the YAML. While the wizard is in progress they stay out of the `setup_drafts` table too: a per-admin `0600` sidecar holds them; it is deleted when the draft is reset or published, and swept by the purge loop once the draft expires (24 h).
- **State files are private.** The SQLite DB (with its `-wal`/`-shm` journals) and key sidecars are created `0600` under `SILENE_HOME`.
- **Logs carry no secrets.** URL userinfo (backend, Redis) and one-time sign-in tokens are scrubbed from structlog lines and from uvicorn's access log; httpx/httpcore are kept at `WARNING`. `silene start` says where the admin key is instead of printing it, and the desktop launcher never writes the one-time link to `launcher.log`.
- **Admin responses are never cached** (`Cache-Control: no-store` on `/admin/*`), and `/metrics` compares its bearer token in constant time.
- **Published links are checked.** Every link slot of a record — each `links.*` value (whether mapped field by field or as a whole `links` object), `rights.uri` and the URL keys of `media` items — keeps only an absolute `http(s)` URL with a host, no credentials (`user@host`), no whitespace or control characters; anything else becomes `null`. `/v1/manifest/{id}` redirects only to such a URL.
- **CSV export cannot carry formulas.** A cell starting with `=`, `+`, `-`, `@`, a tab or a carriage return is prefixed with `'`.
- **The backend type is checked.** `detect()` refuses a URL whose root has no version number, and an OpenSearch behind `type: elasticsearch` (or the reverse).
- **No locked dependency with a published advisory.** `requirements.txt` and `requirements-dev.txt` are scanned by `pip-audit --strict` on every pull request, on `main`, before every release and every night (`.github/workflows/audit.yml`, decision I-55): any advisory fails, whatever its severity; an exception needs a decision naming it (see `SECURITY.md`).
- **Every `503` carries `Retry-After`.**
- **One request id per request.** It is generated (or validated from `X-Request-ID`) once, returned in the `X-Request-ID` header, and is the same in error bodies, logs and the usage log. Unhandled errors return a JSON `500 internal_error` with that id and no stack trace.

---

## Observability

### Prometheus metrics

`GET /metrics` returns the standard Prometheus exposition format from a dedicated registry. Series exposed:

| Metric | Type | Labels | Meaning |
| --- | --- | --- | --- |
| `silene_requests_total` | Counter | `endpoint`, `method`, `status` | Every HTTP response |
| `silene_request_duration_seconds` | Histogram | `endpoint`, `method` | Request latency (buckets 5 ms → 10 s) |
| `silene_backend_errors_total` | Counter | `error_code` | Incremented on every backend failure |
| `silene_backend_inflight` | Gauge | — | Calls at the source holding a place of `backend.max_concurrent_requests` (per process) |
| `silene_backend_circuit_open` | Gauge | — | 1 while the breaker towards the source refuses calls, else 0 |
| `silene_backend_refusals_total` | Counter | `reason` (`saturated`/`circuit_open`) | Calls refused without touching the source |
| `silene_public_concurrency_refusals_total` | Counter | — | Public requests refused `429 concurrency_exceeded`: their caller held `rate_limit.public_max_inflight` already (no caller label) |
| `silene_rate_limit_hits_total` | Counter | `scope` (`public`/`admin`) | Incremented on every `429` |
| `silene_rate_limit_redis_errors_total` | Counter | `scope` | Redis rate-limit backend unreachable: the limiter lets the request through (fails open), so alert on it |
| `silene_usage_persist_errors_total` | Counter | — | Usage events that could not be written to SQLite |

### Structured logs

`structlog` is configured at import time to emit newline-delimited JSON to stderr. Every request produces one `"event": "request"` line with `request_id`, `method`, `path`, `status_code`, `latency_ms`, and the resolved `key_id` (never the secret). Stdlib loggers routed through the root logger (`httpx`, `httpcore`) share the same renderer; uvicorn keeps its own access-log format. Every path strips URL credentials (`scheme://user:pass@host` → `scheme://***@host`) and one-time sign-in tokens (`/admin/setup-otp/***`).

Control the level via `SILENE_LOG_LEVEL=DEBUG|INFO|WARNING|ERROR` (default `INFO`).

### Usage log

Every HTTP response is also persisted in `usage_events` with `latency_ms`, `status_code`, `api_key_id`, and `subject`. The admin UI renders the last 100 rows at `/admin/ui/usage`; the admin API exposes paginated access at `GET /admin/v1/usage?limit=&offset=`.

---

## Public API

All responses are JSON. Errors follow SPECS §19:

```json
{
  "error": {
    "code": "invalid_parameter",
    "message": "page_size exceeds policy",
    "details": {"max": 50, "requested": 200},
    "request_id": "…"
  }
}
```

| Method & path | Purpose |
| --- | --- |
| `GET /v1/livez` | Liveness: the process answers (no backend call) |
| `GET /v1/readyz` | Readiness, anonymous: `{"status":"ready"}` or `503` + `Retry-After` while the configured index cannot answer a search (other indices of the cluster do not count; cached 5 s) or the publication is not published yet or suspended (decision I-59). Detail on `/admin/v1/status` |
| `GET /v1/search` | Full-text search with filters, sort, facets, `include_fields` |
| `GET /v1/records/{id}` | Single record by identifier |
| `GET /v1/facets` | Facet counts only (aggregations via `size=0`) |
| `GET /v1/collections` | Collections the service exposes |
| `GET /v1/schema` | Active public schema + allowlists, minus what the source cannot serve (`unavailable` names the missing capabilities) |
| `GET /v1/suggest` | Autocomplete over a title-like field (SPECS §12.2) |
| `GET /v1/openapi.json` | This instance's OpenAPI 3 schema for a caller who passes the publication gate (status, key, `search` capability): the search, facet and suggestion parameters its publication approves; a route or parameter whose capability the source lacks is left out (CON-06) and answers `400 unsupported_operation`. Anyone else gets the generic document, built without calling the backend. Every public operation declares its errors (`4XX`, `5XX`, and `429` with `Retry-After`) with the error envelope `ErrorResponse`, and the media types it really sends: CSV and JSON-LD for a search, JSON-LD for a record, `text/xml` for `/v1/oai` and its plain-text `503`, a `302` for a manifest; an independent validator checks the document and real answers, media type included, in CI (decision I-57) |
| `GET /v1/manifest/{id}` | 302 redirect to the record's IIIF manifest (museum profile) |
| `GET /v1/oai` | OAI-PMH 2.0 provider (Sprint 27) |

> **OAI-PMH provider (Sprint 27)** — Silene now re-exposes its own indexed
> content as an OAI-PMH endpoint so aggregators (Europeana, Gallica,
> Isidore, BASE, OpenAIRE, CollEx) can harvest from it. **Off by
> default**: set `oai.enabled: true`. It then needs the `oai` capability
> (a harvester key, or `oai` in `anonymous_capabilities`), serves only the
> publication scope, and follows the public rate
> limit. Dublin Core (`oai_dc`) metadataPrefix, the six verbs, `from`/`until`
> (UTC, `YYYY-MM-DD` or `YYYY-MM-DDThh:mm:ssZ`) and resumption tokens for
> paging. On Silene's own store (`backend: {type: mirror}`, decision
> I-15) records and deletions are listed by commit datestamp
> (`deletedRecord=persistent`), sets are the published collections,
> deletions appear in every list (sets included), a list waits up to
> 5 s for a synchronisation still committing (then `503`), and the
> whole endpoint answers `503` + `Retry-After` while the store must not
> serve; `oai.datestamp_field` and `oai.direct_completeness_acknowledged`
> then do not apply. On an engine, sets are not supported
> (`noSetHierarchy`) and the provider needs a backend
> date field (`oai.datestamp_field`, or a direct `timestamps.updated_at`
> mapping): `from`/`until` become a range query on it, records are
> listed in datestamp order, and a harvest's upper bound is frozen at its
> first request, so a record modified mid-harvest is never listed twice
> and is picked up by the next incremental harvest
> (`docs/decisions-phase2.md`, DP-1). Records without that date are not
> harvested (DP-2). Enabling it also requires `oai.repository_identifier`
> (a domain-like name, used in `oai:<repository_identifier>:<id>`
> identifiers) and `oai.admin_email`; `oai.repository_name` defaults to
> `collection.label`. `<baseURL>` is
> `network.public_base_url` + `/v1/oai` (there is no `oai.base_url`,
> decision I-16); never an unchecked `Host` header. Resumption tokens are HMAC-signed, expire after
> 24 h (`expirationDate`) and only resume the list, verb and sort they
> were issued for. Try
> `GET /v1/oai?verb=Identify` or
> `GET /v1/oai?verb=ListRecords&metadataPrefix=oai_dc`.

> **OAI-PMH in direct mode (decision DP-9).** Over Elasticsearch or
> OpenSearch read directly, an incremental harvest (`from=` the previous
> `responseDate`) is complete only if **your indexer stamps each record at
> the moment it becomes searchable** (or refreshes the index before
> stamping). A record written with an older datestamp after a harvest
> passed that date is never listed by the next incremental harvest, and
> Silene cannot detect it. No safety margin is applied: a margin would
> guarantee a gap for harvesters that resume at `responseDate`. Enabling
> the provider therefore requires `oai.direct_completeness_acknowledged:
> true`. The local mirror (a later version) will not need it: its
> datestamps are Silene's own commit times.

> **IIIF passthrough (Sprint 23)** — when the museum schema profile maps
> `links.iiif_manifest` to a backend field, `GET /v1/manifest/{id}` returns
> a `302` redirect to the upstream manifest URL the institution already
> hosts. Silene never proxies, parses or re-serves the manifest itself,
> so it stays out of the IIIF hosting business while keeping the
> `/v1/manifest/{id}` URI shape that IIIF clients expect. Returns `404`
> when the record is missing or has no manifest URL.

### Example — search

```bash
curl -s 'http://127.0.0.1:8000/v1/search?q=henri+matisse&facet=type&page=1&page_size=20' | jq
```

### Example — conditional GET (304 round-trip)

```bash
etag=$(curl -s -D - 'http://127.0.0.1:8000/v1/search?q=x' -o /dev/null | awk -F': ' '/^etag:/ {print $2}' | tr -d '\r')
curl -s -o /dev/null -w '%{http_code}\n' \
     -H "If-None-Match: $etag" \
     'http://127.0.0.1:8000/v1/search?q=x'
# → 304
```

### Allowed query parameters

`q`, `page`, `page_size`, `sort`, `facet` (repeatable), `include_fields`, `type`, `collection`, `language`, `institution`, `subject`, `date_from`, `date_to`, `has_digital`, `has_iiif`. Any other key returns `400 invalid_parameter`.

`q` is searched as words. On Elasticsearch and OpenSearch, `+`, `|`, `-`, quotes (phrase) and parentheses keep their meaning; `*` (prefix), `~` (fuzziness, proximity) are text since decision I-61, as on Solr, where every character is text (D-7).

---

## Admin API

All admin routes require `x-api-key: <admin-key>`.

| Method & path | Purpose |
| --- | --- |
| `POST /admin/v1/setup/detect` | Probe backend and return its version |
| `POST /admin/v1/setup/scan-fields` | Return the backend index mapping |
| `POST /admin/v1/setup/create-config` | Replace the current config with a validated payload |
| `GET  /admin/v1/config` | Read the current config (secrets redacted) |
| `PUT  /admin/v1/config` | Persist a full config replacement, checked against the index when it serves records; returns the non-blocking `warnings` |
| `POST /admin/v1/config/validate` | Dry-run validation |
| `POST /admin/v1/test-query` | Translate a query to backend DSL without running it |
| `GET  /admin/v1/usage?limit=&offset=` | Paginated usage events |
| `GET  /admin/v1/status` | Backend + mapping health aggregate |
| `GET  /admin/v1/keys` | List every API key (never returns the raw secret) |
| `POST /admin/v1/keys` | Create a key. Returns the raw secret **once** |
| `GET  /admin/v1/keys/{key_id}` | Fetch a single key's public record |
| `PATCH /admin/v1/keys/{key_id}` | `{"action": "activate\|suspend\|revoke\|rotate"}` |
| `DELETE /admin/v1/keys/{key_id}` | Soft-delete: revoke + invalidate sessions |
| `PUT  /admin/v1/keys/{key_id}/access` | `{"capabilities": [...], "quota": n\|null}` |
| `GET  /admin/v1/publication` | Status, revision, resume status and active configuration revision |
| `GET  /admin/v1/config/revisions` | Configuration revisions kept (newest first), the active one, the seed's state (`changed` since its last import) |
| `GET  /admin/v1/config/revisions/{n}` | One revision: manifest and configuration, secrets masked |
| `POST /admin/v1/config/revisions/{n}/rollback` | Revision n+1 with the content of n; body `{"reason", "confirm": {"active", "target"}}`; `409 rollback_widens` (axes, pair to confirm), `409 conflict`, `409 target_unservable` |
| `POST /admin/v1/config/import` | Revision n+1 with the content of the declared seed (`SILENE_CONFIG_SEED`, never a path from the request); `409 import_widens`, `409 seed_not_declared` |
| `GET  /admin/v1/backups` | Backups (newest first), retention rule and indicators (`backups.manual_count`, `backups.free_space`, `backups.pre_migration_space`, `restore.abandoned`: `ok`, `conseil`, `incident`, `inconnu`), the restore state, whether "restart now" is available, the credentials to re-enter |
| `POST /admin/v1/backups` | A manual backup as a job: `202 {"job_id"}`; body `{"label", "include_mirror"}`; `507 backup_insufficient_space` when the disk lacks room |
| `POST /admin/v1/backups/upload?label=` | An archive brought from another installation (the raw request body): kept as a manual backup once every member verifies, nothing kept otherwise |
| `GET  /admin/v1/backups/{name}`, `/download` | One backup's summary (its manifest: date, version, revisions, publication, OAI identity, secrets omitted, same installation or not); the archive itself |
| `POST /admin/v1/backups/{name}/verify` | Every member against its checksum |
| `DELETE /admin/v1/backups/{name}` | Delete it (`409 backup_in_use` for the pre-restore backup of a prepared restore). Silene never deletes a manual backup itself |
| `GET  /admin/v1/restore` | The prepared restore, an abandoned one (`failed`), the last one, the restart state |
| `POST /admin/v1/restore` | Prepare a restore while serving, `{"backup": name}`: the present state backed up (`auto-pre-restore-*`), the archive checked and staged; `202`, applied at the next start (decision I-33); `409 restore_pending` |
| `DELETE /admin/v1/restore` | Cancel a prepared restore, or clear the incident of an abandoned one |
| `POST /admin/v1/restart` | "Restart now": `202`, the server drains and exits 75, started again by its supervisor; `409 restart_unavailable` unless `SILENE_SUPERVISOR` is set (`systemd`, `container`) or the desktop launcher runs it |
| `POST /admin/v1/publication/suspend` | Emergency suspension of every public surface (idempotent) |
| `POST /admin/v1/publication/resume` | Restore the status in force before the suspension (`409` if not suspended) |
| `GET  /admin/v1/retirement` | "Remove Silene" (spec V1 §13.4, lot L6-g): where each step stands (`publication`, partner `keys` by state, `jobs` with `halted`, `mirror`), the installation (`desktop`, `server`, `other`), the data directory, whether erasing is offered here (`erase.available`, `erase.reason`) |
| `POST /admin/v1/retirement/unpublish` | Status `unpublished`, as a new configuration revision (reason `unpublish`); not the emergency suspension: nothing to resume, publishing again goes through the assistant. Idempotent |
| `POST /admin/v1/retirement/revoke-keys` | Revoke every partner key at once (sessions deleted, publication epoch moved on); administration keys stay |
| `POST /admin/v1/retirement/stop-jobs`, `/resume-jobs` | Cancel every unfinished synchronisation and queue none (scheduler, maintenance, operator: `409 jobs_halted`) until resumed, across restarts; backups (queued or under way) still run |
| `POST /admin/v1/retirement/delete-mirror` | Stop the synchronisations, then delete the whole copy in one transaction: an OAI-PMH `deleted` header for each identifier already served, and for it alone (decision I-7); `409 no_mirror` outside mirror mode, `409 jobs_running` |
| `GET  /admin/v1/retirement/export-config` | The active configuration as YAML, without secrets (the full backup is `POST /admin/v1/backups`) |
| `POST /admin/v1/retirement/erase` | Desktop app only (decision I-38), `{"confirm": "ERASE"}` (or `EFFACER`): `202`, the launcher stops its server, erases its data directory and exits. Refusals erase nothing: `409 erase_unavailable`, `400 erase_not_confirmed`, `409 erase_refused` (`details.reason`: not the desktop directory, a link inside, files Silene did not write...) |
| `GET  /admin/v1/dashboard` | The dashboard (spec V1 §13.1): `generated_at` and seven `zones` (`publication`, `source`, `collections`, `sync`, `usage`, `security`, `maintenance`), each with its `level` (the worst of its indicators) and `indicators`: `id`, `level` (`ok`, `conseil`, `incident`, `inconnu`), `message` (`<id>.<state>`, translated by the console), `measured_at` (`null` only when `inconnu`), `value`, `action` and its `href` |
| `POST /admin/v1/support-level/acknowledgement` | Acknowledge a measured level C, `{"reason"}` (10 to 1000 characters): a new revision with `publication.level_override`, stamped with the source; `409 level_c_not_measured` unless the last check measured C |
| `DELETE /admin/v1/support-level/acknowledgement` | Withdraw it (a new revision); `409 conflict` when there is none, `400 support_level_refused` while a C source is served |
| `GET  /admin/v1/support-level` | Last support-level assessment (A-D), the level C acknowledgement and any automatic suspension reason |
| `POST /admin/v1/support-level/check` | Measure the source now; a serving publication at level D is suspended |
| `GET  /admin/v1/jobs`, `GET /admin/v1/jobs/{id}` | Long operations (spec V1 §10.2): state (`queued`, `running`, `paused`, `validating`, `ready`, `activated`, `failed`, `cancelled`), counters, checkpoint, bounded errors, partial success, whether it can resume |
| `POST /admin/v1/jobs/{id}/pause`, `/resume`, `/cancel`, `/activate` | Steer a job: pause and cancel stop at the next page (stopping Silene pauses the running job); resume continues at the checkpoint (a paused job, or one interrupted by a stop, which can also be cancelled; an interrupted upload cannot resume: its file is removed, upload it again); activate a job left `ready` (`409 executor_busy` while another job writes) |
| `POST /admin/v1/imports/{id}/run` | Synchronise an OAI-PMH source into Silene's store: `202 {"job_id"}`; body `{"mode": "full"\|"incremental"}` (default: incremental once something is published from it); a file source answers `409 upload_required`; `409 source_busy` while the source has an unfinished job, or an interrupted `full`/`replace`/`rebuild` that can resume (resume or cancel it first) |
| `POST /admin/v1/imports/upload?source_id=&mode=` | Synchronise a file into a declared file source (the raw request body, 200 MiB at most) as a job: its format (`csv_file`, `dc_xml_file`, `marcxml_file`, `marc_file`, `lido_file`, `ead_file`), MARC flavour and CSV encoding are the source's; `mode` `replace` (absent records deleted) or `upsert` (absent records kept; in both, a record the file now marks out of the public scope is deleted); an OAI-PMH source answers `409 run_required`; `409 source_busy` as for a run (checked before the file is written); the file is removed when the job ends or cannot be queued |
| `DELETE /admin/v1/imports/{id}` | Delete a source and withdraw what it published (a tombstone for each identifier it served); `409 source_busy` while one of its jobs is unfinished or can resume (API and UI; never interleaved with the scheduler queueing a job for it) |
| `GET  /admin/v1/imports/{id}/runs` | The source's latest synchronisation jobs |
| `POST /admin/v1/imports/{id}/proposal?limit=` | Mapping proposal from a sample of the source (lot L4-c): reads up to `limit` records (default 100, at most 500) as a synchronisation would, writes nothing, and answers `{"source_id", "kind", "profile", "sampled", "fields", "proposal", "validation", "preview"}`: one profile per field path, one item per public field (`public_field`, `source`, `mode`, `category` `profile_verified`\|`strong_heuristic`\|`ambiguous`\|`absent`, `reasons`, `alternatives`, `criticality`, `rule`, `displayed`), the sample mapped through the proposal (errors, empty identifiers, identifier collisions, mixed types) and up to 10 before/after pairs; a file source answers `409 sample_unavailable`, outside mirror mode `409 imports_unavailable` |
| `POST /admin/v1/imports/{id}/proposal/apply?limit=` | Apply the operator's rules `{"fields": {public_field: {source, mode, ...}}}` to `mapping` (through the single apply path) and never to `publication.fields`: `{"applied", "not_displayed", "warnings"}`, `not_displayed` listing the mapped fields still to approve for display; a fresh sample is read first, and an unknown field, an invalid rule, a required field reading nothing in the sample or a configuration left invalid answers `422 mapping_invalid` |
| `GET  /admin/v1/logs?…` | Filterable structured-log query (SPECS §13.12) |
| `GET  /admin/v1/export-config` | Dump the active config as redacted YAML |
| `POST /admin/v1/import-config` | Validate + swap to a new config body (JSON) |

### Example

```bash
curl -s -H "x-api-key: $ADMIN_KEY" http://127.0.0.1:8000/admin/v1/status | jq

# Create a partner key and capture the one-time secret.
curl -s -X POST -H "x-api-key: $ADMIN_KEY" -H 'content-type: application/json' \
     -d '{"key_id": "partner_a"}' \
     http://127.0.0.1:8000/admin/v1/keys | jq

# Rotate it later; the new secret is returned in the response body.
curl -s -X PATCH -H "x-api-key: $ADMIN_KEY" -H 'content-type: application/json' \
     -d '{"action": "rotate"}' \
     http://127.0.0.1:8000/admin/v1/keys/partner_a | jq
```

---

## Admin web UI

The console has two modes (lot L6-e, decisions I-35, I-36). The
**simple mode** — dashboard, setup, network, API keys, maintenance,
help — speaks without technical vocabulary (no index, keyword, DSL,
environment variable, JSON or YAML, checked by a static test). The
**expert mode** — expert configuration (the generic 8-step wizard for
Elasticsearch, OpenSearch and Solr), configuration, history, mapping,
imports, usage, expert glossary — is grouped apart in the navigation
under an *Expert* label, and each of its pages carries an *Expert mode*
banner. An error is shown by its code, from the `errors.<code>` (or
`errors.<code>.<subject>`) entry of the catalogue, in the operator's
language; a code missing from the catalogue gives a generic translated
text naming the code and a log line (`error_code_not_in_catalogue`),
never the bare English message. In expert mode the code and the API's
English message are shown beside the translated text.

Same-origin console at `/admin/*`, served by Jinja2 templates (autoescape enforced):

- `/admin/login` — bootstrap form (rate-limited).
- `/admin/setup-otp/{token}` — one-time magic-link login minted by
  `silene start` (Sprint 16). Single-use, 5-minute TTL, hashed at
  rest. Use the CLI instead of hand-crafting URLs.
- `/admin/ui` — **dashboard** (lot L6-d, spec V1 §13.1), French and
  English, in seven zones: *Publication* (not published, local, checked
  from outside, suspended, error; *Suspend* / *Resume publication*),
  *Source* (connection and last success, level A-D with *Check the
  source now*, schema alert, credentials), *Collections* (records
  published and excluded by the last synchronisation, configuration
  revision), *Synchronisation* (direct or mirror, last success, delay
  against `visibility_max_age_hours`, progress, errors), *Usage* (public
  requests over a day and a week, 429 and 5xx apart, p50 and p95
  latency, active keys), *Security* (HTTPS declared and checked, access
  mode, visibility rule, visibility freshness, expiry of secrets and
  certificates, the level C acknowledgement form) and *Maintenance*
  (version, update check, last backup and its age, retention and free
  space, prepared restore, self-check, data locations). Each indicator is
  `ok`, `conseil` (advice), `incident` or `inconnu` (unknown) with the
  date it was measured and an action; `ok` only after a check that ran,
  and what was not measured says so. The same data is `GET
  /admin/v1/dashboard`.
- `/admin/ui/config/history` — **History** (expert mode): the
  configuration revisions kept, a *Roll back to this revision* button on
  each, the seed's state with an *Import the seed* button; a widening
  shows its axes and asks for a confirmation of the pair first.
- `/admin/ui/maintenance` — **Maintenance**: *Back up now*, the backups
  (download, verify, restore, delete, each confirmed first), the
  retention advice, the backups folder; a restore is prepared (the
  present state backed up first) and applied at the next start, with a
  *Restart Silene now* button only when something starts Silene again
  (else the commands to restart by hand). An archive from elsewhere is
  copied into the backups folder shown on the page, or sent with
  `POST /admin/v1/backups/upload`. The dashboard, the wizard and this
  page name the source **credentials to re-enter** after a restore (a
  backup never holds a secret).
- `/admin/ui/retire` — **Remove Silene** (*Retirer Silene*, lot L6-g,
  spec V1 §13.4), French and English, in the order to follow: what is
  served now (publication, partner keys, synchronisations, copy);
  *Unpublish* (status `unpublished`, a new revision, not a suspension);
  *Revoke every partner key*; *Stop the synchronisations* (kept across
  restarts, *Resume the synchronisations*); *Delete the copy* (a deletion notice for each
  identifier already served, OAI-PMH clients learn of it; the source is
  untouched); *Export* (the settings without secrets, a backup); where
  the data are kept, with the warning that they hold the source
  credentials and the keys, and what Silene cannot reach (copies
  harvested by others, caches, their backups). Each action asks for a
  confirmation first. Erasing the data: in the desktop app, a typed
  word (`ERASE` or `EFFACER`) stops Silene, erases its data folder and
  closes it (decision I-38); on a server, the page gives the commands
  (`silene backup create`, `uninstall.sh --purge --backup-to DIR`).
  The same actions are `/admin/v1/retirement/*`.
- `/admin/ui/setup` — **setup**: screen 0 of the setup assistant
  below (the interface language, previewed for this browser only until
  *Make it the default* saves it in the active configuration; a local
  trial or a service; the system check) and the way to the expert
  configuration.
- `/admin/ui/setup/backend` — **expert configuration** (8 steps, SPECS §26): a guided
  flow covering backend → source → mapping → access (publication
  status and visibility) → fields (one row per field, one checkbox per
  approved use) → first public key → live test → review & publish. Step 1 includes a
  *Detect an engine on this machine* button that probes loopback only
  (decision I-3): ports 9200 and 9201, and Solr's 8983 at
  `/solr/admin/info/system`; list docker-compose or internal hostnames in
  `SILENE_DISCOVERY_HOSTS` to probe them too (a `host:8983` entry is
  probed as Solr). Discovery spends the detection budget below. A cluster
  is recognised by its structural signature (version and Lucene fields
  of the root document, or Solr's system information), never by a
  tagline. Credentials are refused over plain
  HTTP except to loopback (CON-05): use `https://` or anonymous access.
  `POST /admin/v1/setup/identify {"url": ...}` classifies any address
  (`confirmed`, `probable`, `protocol_recognized`, `auth_required`,
  `unsupported`, `unknown`) from the registry's signatures, with
  bounded probes (16 requests, 4 at a time, 2 s each, 10 s in all;
  `SILENE_DISCOVERY_MAX_REQUESTS`, `_CONCURRENCY`, `_TIMEOUT`,
  `_DEADLINE`) and evidence that never includes a response body. Nothing reaches
  the configuration until the operator clicks *Publish*; drafts are
  per-admin and survive disconnects. *Publish* first asks the index
  (`_field_caps`) whether every sort, facet, explicit search field,
  the tie-breaker and the OAI datestamp exist and can serve their use;
  a text field without a `keyword` sub-field, an absent field or a
  non-date datestamp blocks publication with one message per field.
  An identifier stored only in `_id` and mapped fields missing from
  the index are reported as warnings.
- `/admin/ui/setup` to `/admin/ui/setup/sources/{id}/service` — the
  **setup assistant** (lot L6-f, spec V1 §5.2, §5.3; decisions I-36,
  I-37): seven screens without technical vocabulary, in French and in
  English, from an address or a file to a public API that answers.
  Where it stands is kept per source in the state database (never a
  secret); until the go-live the live configuration is the draft,
  unpublished, and every change writes a revision.
  0. *Welcome* (`/admin/ui/setup`): language; a **local trial** (this
     computer only) or a **service**; the system check (data folder,
     free space against what a first copy needs, folder private and
     writable, local store with full-text search, port, version). A
     blocking check keeps the assistant from going on
     (`409 system_not_ready`), with what to do.
  1. *Connection* (`/admin/ui/setup/connect`): an address, or a file
     (CSV or Dublin Core XML, sent as a form upload, kept under
     `SILENE_HOME/tmp` until its copy ends). The registry's anonymous,
     bounded detection routes the address: **Omeka S** (4.1 ≤ v < 4.3)
     takes the simple path; an **OAI-PMH** repository takes it in
     generic mode once the operator confirms that what the repository
     shows without a password is meant for publication; an
     **Elasticsearch, OpenSearch or Solr** cluster is explained and sent
     to the expert configuration (never a failure, I-36); an **SRU**
     server (1.1 or 1.2, recognised by its explain) is explained and sent
     to the expert Data imports page, where an SRU source is created with
     an acknowledgement (decision I-40; SRU 2.0 gets the support sheet);
     anything else
     (software not recognised, a password asked, a version not tested,
     software without a simple path) gets the §5.3 message and the
     **support sheet**.
  2. *Collections* (`…/sources/{id}/collections`): Omeka S item sets,
     OAI-PMH sets, or the file; each with a measured count (by the
     source or by the copy, never a subtraction) and a few titles;
     *records without collection* is an entry like the others. Nothing
     is ticked; one collection at least, or a collection measured empty
     accepted explicitly. Silene copies the **whole source**; the
     collections ticked are the **publication scope**
     (`publication.scope.collections[].published`): changing them is a
     new revision, never a new copy, and a record moved out of every
     published collection stops being served after the next
     synchronisation (I-37).
  3. *Records* (`…/records`, then `…/copy`): the mapping proposal on
     three records, before and after; the operator ticks what to show
     (nothing ticked by default, MAP-02); a stable identifier is required
     (`400 record_identifier_missing`); fields Silene could not place are
     counted (*N pieces of information need your choice*). Then the copy,
     a full synchronisation job, followed on request (no automatic
     refresh).
  4. *Publication* (`…/publication`): private (default), partners or
     public, checked against the visibility of the source; refused while
     the copy does not match the choices (`409 sync_pending`).
  5. *Verification* (`…/verification`): the candidate configuration,
     whole, on the copy Silene would serve (INS-12): validity,
     visibility, published collections, copy freshness, identifier, a
     real search, a facet count and a record lookup through the
     publication policy. Warnings (records set aside, records outside
     every collection, a key to create) are accepted apart. The report is
     bound to the candidate's fingerprint (configuration, source, copy).
  6. *Go-live* (`…/service`): *Publish* is offered only for a
     verification of the candidate as it stands (`409
     verification_required` otherwise, INS-11, e.g. after a mapping
     change); one `apply_config`; publishing an unchanged configuration
     writes nothing. A record and a search are then read through the
     live publication, with the public URLs to try; a local trial says
     it answers on this computer only.

  The assistant never replaces a publication served from an engine
  (`409 publication_in_service`), never lifts a suspension, never takes
  over a configuration that declares another source (`409
  other_sources_declared`); coming back with the same address resumes
  the same source, and *Start again with another source* withdraws one not yet in
  service. **Support sheet** (`/admin/ui/setup/support-sheet`, printable,
  and `/admin/ui/setup/support-sheet.txt`): for the person who runs the
  source, in the operator's language: the software recognised and its
  probable version, the interface to enable and the minimal access to
  grant (from the registry), the address cut of any user, password,
  query string or fragment. It reads nothing of the configuration, the
  keys or the environment.
- `/admin/ui/imports` — **Data imports** (Sprint 22-26), into
  **Silene's own store** (decisions D-1, D-2, lot L3), never into the
  engine Silene reads. With `backend: {type: mirror}` (decision I-15),
  *Run now* (UI and `POST /admin/v1/imports/{id}/run`) queues a
  synchronisation job; against an engine it answers
  `409 imports_unavailable`. A
  synchronisation projects each record before storing it: a record
  outside the visibility predicate or every published collection is not
  stored, only the fields approved for display are kept, and an
  undeclared visibility refuses the job (`409 visibility_undeclared`).
  OAI-PMH sources run `full` (a new generation, activated when complete;
  what it no longer holds is deleted) or `incremental` (from the last
  harvest minus `mirror.overlap_seconds`, in place; `deleted` headers
  delete). `Retry-After` is honoured (bounded), a repeated resumption
  token stops the harvest, an expired one answers
  `bad_resumption_token`. An empty result never unpublishes a source
  (`empty_generation`), and the store holds at most `mirror.max_records`
  records (`mirror_full`). File sources need no path: their file is
  uploaded to the source (`POST /admin/v1/imports/upload?source_id=`,
  mode `replace` or `upsert`). Deleting a source withdraws what it
  published, and a `public_id` another source already publishes goes to
  quarantine (the first published keeps it; decision I-15). The
  parsers read
  records from the exchange formats commonly
  produced by library, museum and archive software (Koha, PMB, AtoM,
  Axiell, MuseumPlus, TMS, Micromusée, Mobydoc, CollectionSpace,
  Orphée, Aleph, Symphony, Mnesys, Ligeo, ArchivesSpace, PLEADE, …).
  Silene does **not** ship native connectors for those products — it
  reads the OAI-PMH / MARC / LIDO / EAD / CSV exports they already
  expose, and reads Omeka S and SRU servers directly. Eleven importer
  kinds are available:
  - **Omeka S — REST API** (lot L4-b): the installation's address
    (a trailing `/api` or `/api/items` is cut back; an address with
    credentials, a query string or a fragment is refused: `422` from
    the admin API, `400` from the imports page; nothing is fetched).
    Silene reads the public items anonymously,
    page by page (`page`/`per_page`; Omeka ignores `offset`/`limit`),
    with the public item sets and resource classes. It never reads
    `o:title` (it can show a private first title), private values,
    links to other resources (any value with a `value_resource_id`),
    media or thumbnails: the title comes from the public
    `dcterms:title` values. Other values are read by their shape,
    whatever module made them (Custom Vocab, Value Suggest...): an
    `@id` is a URI (its label, else the URI), an `@value` a literal.
    Omeka S does not date its deletions, so a source runs `full` or
    `rebuild` only (`incremental` answers `400 full_only`). An item
    deleted while a run reads shifts the next pages and one item is
    not read: before withdrawing anything, a full run asks again, by
    id (`id[]=`, 50 per request), for each published record it did not
    read; one the API still shows anonymously is kept, the others are
    withdrawn (at most 100,000 checked, within an hour; past that the
    run fails and withdraws nothing). An item not yet published that a
    shifted page skipped appears at the next run. A read whose pages do
    not add up to the count the API announces, or whose item sets or
    classes move while read, answers `409 source_changed`: run it
    again. Silene never forwards a search to Omeka S, whose full-text
    search reveals private values exist.
  - **SRU 1.1 / 1.2 — one database** (lot L5-a, decision I-40; expert
    only, mirror only, level B at most). The address of one database
    (`http://server:port/database`: one source per database, the
    database being the collection; credentials, a query string or a
    fragment are refused), its record format (`metadata_prefix`: `dc`,
    `marc21` or `unimarc`, required) and, optionally, an exact
    identifier index the explain announces (`set_spec`, e.g. `rec.id`).
    SRU knows neither public nor private: Silene publishes every record
    the database answers anonymously, so the source is created only with
    `"acknowledge": true` (the imports page: a checkbox), whose text
    names the index servers that serve records their catalogue hides
    (Koha with Zebra, bug 42952: suppressed records and non-public item
    notes, shown by the qualification workflow) and sends Koha to its
    OAI-PMH provider, 25.11.05 or later (`400 acknowledgement_required`
    otherwise); the Koha profile never reads SRU (decision I-41). A run reads the explain
    (SRU 1.2 asked, 1.1 accepted; 2.0 is outside the range), asks for
    the record schema the explain announces for the format under its
    standard identifier (never a guessed name) and lists the database
    with `cql.allRecords = 1` by `startRecord` pages within the explain's
    `maximumRecords` (at most 100), bounded in pages, time and
    `Retry-After`, without following a redirect. Every record's schema
    and namespace are checked (`502 record_schema_mismatch`: some servers
    answer MARCXML to a Dublin Core request), every SRU diagnostic,
    per-record ones included, is a typed error, and the CQL is always
    built and escaped by Silene. SRU lists no changes, so a source runs
    `full` or `rebuild` only (`400 full_only`). The count read must equal
    `numberOfRecords`, which must not move, and no record may come
    twice (`409 source_changed`; two different records under one
    identifier, the first `dc:identifier` or 001, or one identifier twice
    in one answer: `409 duplicate_identifier`, an identifier that is not
    unique, which no new run fixes); a server refusing `cql.allRecords` is
    level D (`409 enumeration_refused`). Either way nothing is withdrawn.
    Otherwise a record no longer listed is withdrawn by difference (a
    tombstone if it was served); with an identifier index chosen, it is
    first asked for again (`index == "id"`, `exact` in SRU 1.1, 20 per
    request), the index having found a record the run read, and only it
    (`409 id_index_unusable` otherwise). Direct mode (searching the SRU
    server live) is deferred after V1.
  - **Koha** (lot L5-d): kind `koha`, the OPAC's address (stored as
    `…/cgi-bin/koha/oai.pl`), the MARC flavour (`metadata_prefix`:
    `marc21` or `unimarc`, proposed by the mapping proposal from the
    records) and optionally one OAI-PMH set (`set_spec`), read by the
    format samples, the harvest and the sample alike. Read through Koha's OAI-PMH server only (never SRU, I-41),
    in MARCXML chosen by namespace, items (952, 995), local fields (9XX)
    and `$9` dropped; mapping profiles `koha-marc21-v1` and
    `koha-unimarc-v1`. Detection confirms Koha with two proofs, its
    `Identify` on Koha's path and the version in the OPAC's asset names
    (I-43). Koha before 25.11.05, or 25.12 to 26.04, serves over OAI-PMH
    records its OPAC hides (bug 37713): level D, refused before anything
    is read, as is a Koha whose version cannot be read, whatever the
    connector, the generic OAI-PMH one included (I-42, registry
    `unsafe_ranges`, « Refused versions » in
    [docs/compatibility.md](./docs/compatibility.md)). Supported range
    25.11.05 ≤ v < 25.12. A change of the `OpacHiddenItems` rules is seen
    by the full reconciliation, at most `visibility_max_age_hours` later
    (I-44). A full run never withdraws on absence alone: each record it
    did not read is asked again by `GetRecord` first, kept if Koha still
    serves it live and in the chosen set, withdrawn if Koha answers
    `idDoesNotExist` or a deleted header; any other answer stops the run
    with nothing withdrawn (100,000 records within an hour at most). The simple assistant takes it from the OPAC's address.
  - **AtoM** (lot L5-g): kind `atom`, the site's address (stored as
    `…/;oai`), optionally one set (`set_spec`, a collection root); API
    and imports page only, Dublin Core only (`metadata_prefix` `oai_dc`;
    EAD is outside the V1 qualification). Read anonymously through
    AtoM's OAI-PMH provider (arOaiPlugin, OAI open without an API key):
    published descriptions the anonymous group may read; drafts and
    descriptions denied to it are not served, by `GetRecord` either.
    AtoM's sets, its collection roots, are the collections (`@sets`);
    its Dublin Core carries no hierarchy, so none is kept. Mapping
    profile `oai-dc-v1`. Detection confirms AtoM with two proofs at one
    origin: its `Identify` on `/;oai`, and the version its EAD 2002
    export names (`Generated by Access to Memory (AtoM) 2.10.2`), the
    export of one public description the first `ListRecords` page names
    (a located probe, within the probe budget; I-43). AtoM keeps no
    deleted record (`deletedRecord=no`): an incremental run withdraws
    nothing; a full run asks AtoM again by `GetRecord` for each
    description it did not read, keeps those still served (under the
    chosen set's root, when the source reads one set), withdraws those
    AtoM answers `idDoesNotExist` for or puts under another root, and
    stops with nothing withdrawn on any other answer. The check is
    bounded: 100,000 descriptions (`409 source_changed` past it) within
    an hour (`502 backend_unavailable`), nothing withdrawn past either. A description put back in draft is
    thus withdrawn at the next full synchronisation, at most
    `visibility_max_age_hours` (24 h) later (I-44). Certified, level A
    for AtoM 2.10.2 only (run 49778413458); another version is C, with
    the generic OAI-PMH connector at B. The simple assistant reads AtoM
    as a generic OAI-PMH repository at `…/;oai` (level B).
  - **CollectiveAccess** (lot L5-i, experimental, level C): kind
    `collectiveaccess`, the address of the Providence installation
    (HTTPS, or this machine: CON-05) and a dedicated account (`username`
    and `password`, or `token`), kept in Silene's secrets
    (`secrets/sources/source-<id>.json`, mode 0600, bound to the source
    and its origin, deleted with it, never returned). API and imports page
    only (expert path). Read through CollectiveAccess's GraphQL services
    (`Auth`, `Status`, `Search`) with constant query documents, none a
    mutation. `checkAccess` goes with every request, and Silene reads
    `access` again on every object, related object, collection and
    representation: an absent or unreadable code is private, a related
    row outside the public codes is removed whole, and an object outside
    them fails the run with nothing activated (`source_access_breach`).
    Public codes: `1` (`public_access`) by default, stored in
    `metadata_prefix`; another code is a widening that needs
    `acknowledge: true` (I-32). Full synchronisation only (`full_only`):
    every page is counted against the total the search announces, and
    each published object the run did not read is asked again by id
    before any withdrawal. Mapping profile `collectiveaccess-v1`. Level C
    (decision I-45): in 2.0.12 the dedicated role is not read-only
    (GraphQL `Edit` accepts its writes) and no answer the account reads
    names the version (lot L5-h); the fallback is the generic OAI-PMH
    connector on CollectiveAccess's provider (level B), whose
    acknowledgement says Silene's address is not in the provider's
    `privileged_networks`. The simple assistant has no CollectiveAccess
    path yet (deferred, `app/TODO.md`).
  - **OAI-PMH — Dublin Core** (S22): universal SIGB/OAI protocol.
    Generic mode (decision I-6): Silene publishes what the repository
    serves anonymously, on the operator's acknowledgement, which names
    library systems that serve over OAI-PMH records their OPAC hides
    (for example Koha before 25.11.05, decision I-42). Its mapping
    proposal starts from the `oai-dc-v1` profile (lot L5-c). The
    connector is certified (level B, with the acknowledgement) by
    `tests/qualification/oai_generic` against Koha 25.11.11's repository,
    MARC 21 and UNIMARC, with Dublin Core (lot L5-c), AtoM 2.10.2's
    (lot L5-f), CollectiveAccess 2.0.12's (lot L5-h, run 49800893608) and
    PMB 8.1.1.8's outgoing OAI connector (lot L5-j0, run 49831788948). Repositories
    that serve more to trusted addresses are named too
    (CollectiveAccess's `privileged_networks`: Silene's address must not
    be one of them).
  - **OAI-PMH — LIDO** (S24): same protocol with the LIDO museum
    metadata prefix. Maps into the museum schema profile.
  - **OAI-PMH — MARCXML** (S25): for catalogues that expose
    MARCXML over OAI (typical of Aleph / Symphony / Koha). Flavor
    (MARC21 / UNIMARC) chosen per source.
  - **OAI-PMH — EAD** (S26): archive finding aids over OAI. One
    OAI record expands to many backend documents (archdesc root
    + every component); each carries a `parent_id` pointer.
  - **LIDO — flat XML file** (S24): uploaded to the source, no
    OAI envelope.
  - **MARC — binary `.mrc` (ISO 2709)** (S25): the raw MARC
    export format. Supports MARC21 and UNIMARC flavors without
    `pymarc` — the parser is stdlib-only.
  - **MARCXML — flat XML file** (S25): MARCXML without OAI.
  - **CSV — flat spreadsheet** (S25): save from Excel /
    LibreOffice as UTF-8 CSV, name one column `id`, Silene ingests.
    Semicolon, tab and comma dialects are all sniffed; plural
    columns (`creators`, `subject`, …) accept the `|` separator;
    quoted cells may span several lines. Decoding is strict: a file
    that is not UTF-8 fails with a clear error unless the source
    declares its encoding in `metadata_prefix` (`cp1252`, `latin-1`,
    `iso-8859-15`, `mac-roman`, `utf-8-sig`).
  - **EAD — flat XML file** (S26): archive finding aids (EAD 2002
    or EAD3) served up as a single XML file. Same tree expansion
    as the OAI variant.

  **Mapping proposal** (lot L4-c, spec V1 §7.1-7.2):
  `POST /admin/v1/imports/{id}/proposal` reads a bounded sample of an
  OAI-PMH, Omeka S or SRU source (100 records, up to 500, within 120 seconds
  for the whole sample, `Retry-After` waits included; of Omeka S, only
  the item sets and classes the sampled items refer to, by id; nothing
  is stored, logged or kept), describes every field path (types, presence, absent /
  empty / `null`, cardinality, distinct values, examples, date, URI,
  ARK, ISBN, ISSN, DOI and language-code patterns; a record outside the
  declared visibility or every collection is neither profiled nor shown)
  and proposes a rule per public field. A registry mapping profile (`omeka-s-dcterms-v1`)
  comes first and is checked against the sample (`profile_verified`, or
  `absent` when its path holds nothing); otherwise names (French and
  English synonyms) and values together decide: `strong_heuristic` when
  they agree, `ambiguous` (nothing prefilled, alternatives listed)
  when several paths match or only one kind of evidence does, `absent`
  otherwise. No probability is shown, and no field is approved for
  display: the preview maps the sample as if the proposed fields were
  approved, but only the operator's approval in `publication.fields`
  publishes them. Applying the chosen rules
  (`POST /admin/v1/imports/{id}/proposal/apply`) replaces `mapping`
  only; the store then resynchronises the sources built with the
  former mapping before serving them (decision I-15).

  Every source can carry an optional **Run schedule** (``hourly`` /
  ``every 6 hours`` / ``daily`` / ``weekly``; Sprint 27): a due source
  is queued as a synchronisation job.
- `/admin/ui/help` — glossary of the words of the simple mode, written
  for non-technical operators; `/admin/ui/help/expert` — the glossary of
  the expert mode (engine, index, mapping, facet, profiles...).
- `/admin/ui/config` — editable configuration form (expert mode).
- `/admin/ui/network` — **network assistant** (lot L7-b, spec V1 §4.2):
  declare the public address, the reverse proxy and extra host names;
  copy the Caddy, nginx or Apache configuration generated for that name;
  run the checks from the server (DNS, `/v1/livez` through the public
  address, the answer coming from this Silene, the proxy's headers seen
  as declared). Until they pass, the dashboard's Security zone says HTTPS
  is declared but not checked, and a served publication reads "ready
  locally; the external publication is not validated". See INSTALL.md.
- `/admin/ui/mapping` — mapping and allowlists overview.
- `/admin/ui/keys` — create / suspend / revoke API keys.
- `/admin/ui/usage` — recent activity (latest 100 rows).

The session cookie is `HttpOnly`; it is `Secure` + `SameSite=strict` by default (toggle via `auth.admin_cookie_secure` / `auth.admin_cookie_samesite` for local HTTP development).

---

## Runtime paths & environment

Defaults (relative to `SILENE_HOME`, which defaults to the process CWD):

| Path | Default |
| --- | --- |
| Configuration revisions | `config/revisions/<n>/silene.yaml`, active one named by `config/active.json` |
| State DB | `data/silene_state.sqlite3` |
| Bootstrap admin key sidecar | `data/bootstrap_admin.key` |
| Backend secret files | `secrets/backend_password.<n>`, `secrets/backend_token.<n>` (written with revision n) |
| OAI resumption-token key | `data/oai_token.key` (delete it to rotate the key and invalidate open harvests; never in a backup) |
| Backups | `backups/manual-*.silene-backup` (the operator's), `backups/auto-*` (before a migration or a restore; 7 kept) |
| Restores | `restore/` (a prepared restore, the journal of its switch, the last outcome, the state it replaced) |
| Installation identity | `data/installation_id` (in each backup's manifest: a secret is reused only by its own installation) |

Environment overrides:

| Variable | Purpose |
| --- | --- |
| `SILENE_HOME` | Base dir for default paths |
| `SILENE_CONFIG_SEED` | A YAML file that only creates configuration revision 1 (read-only; may be a link); later edits are reported and imported on request. `SILENE_CONFIG_PATH` is refused (renamed) |
| `SILENE_STATE_DB_PATH` | Absolute override for the SQLite state DB |
| `SILENE_BOOTSTRAP_KEY_PATH` | Absolute override for the sidecar key file |
| `SILENE_BOOTSTRAP_ADMIN_KEY` | Explicit bootstrap key (highest priority). Changing it and restarting replaces the stored `admin` key; an unchanged value never undoes a rotation or revocation made through the admin API |
| `SILENE_SECRET_ENV_ALLOWLIST` | Comma-separated extra variable names that `password_env`/`token_env` may reference (besides `SILENE_BACKEND_*`) |
| `SILENE_DISCOVERY_HOSTS` | Extra `host[:port]` entries the wizard's *Detect* button probes besides loopback (port 8983: probed as Solr) |
| `SILENE_DISCOVERY_MAX_REQUESTS` / `_CONCURRENCY` / `_TIMEOUT` / `_DEADLINE` | Detection and discovery probe budget (defaults 16, 4, 2 s, 10 s) |
| `SILENE_OAI_TOKEN_KEY` | Hex HMAC key for OAI-PMH resumption tokens; set the same value on every node of a multi-node deployment |
| `SILENE_SUPERVISOR` | `systemd` or `container`: something starts Silene again when it exits (the server archive's unit, Docker `restart: unless-stopped`, Kubernetes), so the console offers "restart now" (exit 75) to apply a prepared restore. Unset: the console shows the commands instead |
| `SILENE_ENV` | `development` (default) or `production` — stricter bootstrap rules (HSTS follows `network.public_base_url`) |
| `SILENE_LOG_LEVEL` | `DEBUG` / `INFO` / `WARNING` / `ERROR` |

Run `silene print-paths` to inspect effective values.

### Constrained / offline environments

```bash
python -m pip install --no-index --find-links /path/to/wheels -e .[dev]
silene init
silene run
```

---

## Development

```bash
./scripts/setup.sh         # editable install, .[dev,hooks] (pre-commit is in hooks, unlocked)
make test                  # run the full test suite (pytest)
pytest tests/security/     # run just the security regression suites
SILENE_IT_BACKEND_URL=http://localhost:9200 SILENE_IT_BACKEND_TYPE=elasticsearch \
  pytest -m integration --no-cov tests/real_backend
                           # against a real, disposable cluster
SILENE_IT_BACKEND_URL=http://localhost:8983 SILENE_IT_BACKEND_TYPE=solr \
  pytest -m integration --no-cov tests/real_backend
                           # against a real, standalone Solr
python -m playwright install chromium   # once: the browser the locked playwright expects
pytest -m browser --no-cov tests/browser
                           # axe and keyboard tests in Chromium, real uvicorn
```

The `tests/browser` suite (marker `browser`, lot L6-a, decision I-9)
drives Chromium with Playwright against `uvicorn app.main:app` started in
a subprocess (`tests/_uvicorn.py`), never `TestClient`. It runs
[axe-core](https://github.com/dequelabs/axe-core) (vendored and pinned
by SHA-256 in `tests/browser/vendor/`, MPL-2.0, never distributed) with
the `wcag2a`, `wcag2aa`, `wcag21aa` and `wcag22aa` rules on every admin
page, signed in or not, in French and in English, every screen of the
setup assistant included: a `serious` or `critical`
violation fails, the others go to the report written under
`SILENE_AXE_REPORT_DIR` when it is set. The keyboard tests check the
skip link on the first Tab, the tab order of the navigation and of every
page, a visible focus outline and the absence of a keyboard trap. The
language tests (L6-e) check that every page in French shows no phrase of
the English catalogue nor an English-only word, and that every page in
English shows no phrase of the French catalogue (text and visible
attributes, outside elements marked with another `lang`).
The assistant tests (L6-f, `tests/browser/test_l6f_assistant.py`) go
through the seven screens in French and in English for a CSV file, an
OAI-PMH repository (recorded responses replayed on a real socket: two
sets, a deleted record) and Omeka S (recorded 4.2.1 responses,
`tests/_replay.py`), each page checked by axe, the keyboard, the
language and the simple-mode vocabulary tests, until the public API
answers. `tests/browser/test_l6f_qualification_omeka.py` (marker
`qualification`) drives the same path against a real Omeka S named by
`SILENE_QUAL_OMEKA_URL`, in the qualification workflow.
The generic SRU client (lot L5-a) has recorded answers of a real Zebra
2.2.7 server (`tests/fixtures/sru/`) for its unit tests
(`tests/security/test_v1_l5a_sru.py`), and a qualification suite
(`tests/qualification/sru_zebra`, skipped without `SILENE_QUAL_SRU_URL`)
that the `SRU (Zebra 2.2.7)` job of the qualification workflow runs
against a live server, in SRU 1.1 and 1.2
([scripts/qualification/README.md](./scripts/qualification/README.md)).
For Koha (lot L5-b), the `Koha 25.11.11 (marc21)` and `(unimarc)` jobs
start Koha 25.11.11 with koha-testing-docker, load the synthetic dataset
(suppressed, deleted and hidden records, hidden items, non-public notes)
and check that every canary is in Koha's database
(`tests/qualification/koha`, skipped without
`SILENE_QUAL_KOHA_OAI_URL`); their recorded answers are in
`tests/fixtures/koha-25.11.11/`. The same jobs run the SRU sentinel
(lot L5-e, `tests/qualification/koha/test_sru_sentinel_koha.py`): Koha's
Zebra serves every record suppressed from the OPAC and every non-public
item note (bug 42952), which is why Koha is read through OAI-PMH only.
They then run the generic OAI-PMH suite on Koha's repository (lot L5-c,
`tests/qualification/oai_generic`, skipped without
`SILENE_QUAL_OAI_REPOSITORY`; destructive tests need
`SILENE_QUAL_DESTRUCTIVE=1`): every answer validated by the OAI-PMH and
Dublin Core XSDs, resumption tokens followed to the end, full and
incremental harvests (`from`/`until`) on real changes the harness makes
at the source, hidden records received as deleted, no tombstone for a
record never served, no canary on any public surface or in the store.
The Koha profile (lot L5-d) is certified, level A for Koha 25.11.05 to
25.11.x in MARC 21 and UNIMARC (run 49842995597), by the same jobs
(`tests/qualification/koha/test_qualification_koha.py`, its report the
job's): detection confirmed at the installed version, a `koha` source
synchronised in MARCXML storing exactly what Koha serves, no canary,
no item, the other flavour refused, a resumed run, and the withdrawals
of a record suppressed (942$n, next incremental), hidden by an
`OpacHiddenItems` rule (full reconciliation) and deleted; the simple
assistant runs in a browser from the OPAC's address
(`tests/browser/test_l5d_qualification_koha.py`). Its offline tests are
`tests/security/test_v1_l5d_koha.py`.
For AtoM (lots L5-f and L5-g), the `AtoM 2.10.2` job starts AtoM 2.10.2
with its repository's development compose file at the tag (images by
digest), imports the synthetic dataset by CSV (drafts, non-communicable
descriptions, a private fonds, a fonds › series › item hierarchy) and
checks that every canary is in AtoM's database and that the version is
public (`tests/qualification/atom/test_preflight_atom.py`, skipped
without `SILENE_QUAL_ATOM_OAI_URL`); its recorded answers are in
`tests/fixtures/atom-2.10.2/`. The AtoM profile's suite
(`tests/qualification/atom/test_qualification_atom.py`) checks
detection, a full synchronisation storing exactly what AtoM serves, no
draft served even by direct `GetRecord`, no canary, nothing withdrawn on
absence alone, and a description published then put back in draft
withdrawn at the next full synchronisation; the job then runs the
generic OAI-PMH suite on AtoM's repository. The AtoM profile is
certified, level A for AtoM 2.10.2 (run 49778413458). Its offline tests are
`tests/security/test_v1_l5g_atom.py`.
For CollectiveAccess (lots L5-h and L5-i), the `CollectiveAccess 2.0.12`
job installs Providence 2.0.12 from its tag archive (SHA-256 and commit
pinned, the harness's `composer.lock`) on PHP's built-in server and
`mysql:8.0` by digest, loads the CollectiveAccess projection of the
synthetic dataset (private and restricted objects, a private collection,
relations to private objects, restricted representations) with a
dedicated account, and checks that every canary is in CollectiveAccess
(`tests/qualification/collectiveaccess/test_preflight_collectiveaccess.py`,
skipped without `SILENE_QUAL_CA_URL`). The harness, never Silene, probes
the account's write points (`Edit`, `MetadataImport`, `Config`) and the
version it can read: in 2.0.12 `Edit` accepts its writes, and no answer
it reads names the version, so the profile stays C (I-45). Its recorded
answers are in `tests/fixtures/collectiveaccess-2.0.12/`. The profile's
suite (`tests/qualification/collectiveaccess/test_qualification_collectiveaccess.py`)
checks that every request filters and none writes, a full
synchronisation storing exactly the public objects, no canary (relations
included), a server ignoring `checkAccess` failing the job with nothing
published, a widening, and the withdrawals of an object made private
(TST-08) and deleted (TST-16); the job then runs the generic OAI-PMH
suite on CollectiveAccess's provider (green, run 49800893608: the profile
at C, the provider's line added to the generic connector). Its offline
tests are
`tests/security/test_v1_l5i_collectiveaccess.py`.
For PMB (lot L5-j0, decision I-47: one scripted attempt), the `PMB 8.1`
job downloads PMB 8.1.1.8 from its publisher's forge (SHA-256 pinned,
licence CeCILL 2.1), installs it on PHP's built-in server and the
`mariadb:11.4` service through PMB's own forms, imports the UNIMARC
projection of the synthetic dataset (a reserved status hidden at the
OPAC for the private records), sets up the outgoing OAI connector on a
set of the public records, and runs the generic OAI-PMH suite on it. The
repository's departures are declared and proven (`from` and `until` read
to the minute among them); PMB's default base URL carries a query string,
so the harness serves it at `ws/oai/N` (see
`scripts/qualification/README.md`). Green at run 49831788948: the
generic connector gains the line of PMB's repository; PMB has no profile
of its own yet. Its offline tests are
`tests/security/test_v1_l5j0_pmb.py`.
In every job of the qualification workflow, each `pytest -m
qualification` step is followed by `scripts/qualification/check_report.py`
on the report it wrote: a step is green only when its report says
`"qualified": true` and every test passed (`--harness` for the
preflights and Koha's SRU sentinel, which qualify nothing by design),
never when its tests were all skipped (the browser steps write their
own report, the qualification conftest loaded as a plugin).
Without Playwright or a Chromium it can launch, the suite is skipped;
`SILENE_TEST_BROWSER=required` (the CI `browser` job, a release gate)
turns that into a failure.

The `tests/real_backend` suite is skipped unless `SILENE_IT_BACKEND_URL` is
set (`SILENE_IT_BACKEND_TYPE` is `elasticsearch`, `opensearch` or `solr`).
It creates and drops its own `silene-it-*` indices or cores, through a
per-engine test harness (`tests/real_backend/_engines.py`; Silene itself
never writes to an engine); a test that only makes sense on some engines
says so in its skip reason. On Solr the suite needs a standalone server
(`--user-managed`) whose Solr home holds the configset
`tests/real_backend/solr/configset` under `configsets/silene-it`
(`SILENE_IT_SOLR_CONFIGSET` names another). CI runs it once per
announced version — Elasticsearch 7.17.29 and 8.15.3, OpenSearch 1.3.20
and 2.19.8, Solr 9.11.0 and 10.1.0 — and `SILENE_IT_EXPECT_VERSION` fails
the job if the container is not that version.

**Performance of Silene's own store (decision I-14).** `python -m app.perf`
generates a deterministic synthetic catalogue (250 000 records by
default, never stored in the repository), loads it into a fresh store,
serves it with `uvicorn` and drives it at a fixed rate (5 requests/s,
half simple searches and half with facets) after a cold phase. The
report (`perf-report/perf-report.md` and `.json`) gives the
configuration, the load time and store size, cold and warm p50/p95/p99,
the server's peak memory, and compares the warm phase with the targets
proposed in spec V1 §15.1 (p95 ≤ 500 ms simple, ≤ 1 s with facets,
< 1 % errors), the load actually held (at most 1 % of requests started
late) and two budgets derived from the reference machine (lot L8-a),
to be validated with the targets (decision I-52): peak memory at most
a quarter of its 8 GiB, a store that fits three times in its 10 GiB of
free disk. Latency counts from when each request was due, so time spent
waiting for a free client is in it, and a request started more than one
interval late is a late start (no coordinated omission). The verdict
also asks a minute's worth of warm requests of each kind at the rate,
and 300 each at least whatever the rate, and, with `--drop-caches`, an
OS cache really dropped; `--enforce` refuses a rate under the spec's 5
requests/s. `--enforce` exits 1 when any of them is missed or unknown. `--overload-seconds N --overload-clients C` adds
the overload phase of lot L8-b: C clients in a closed loop for N seconds
(under the one-minute quota window) past the public quota
(`--public-quota`, four times the rate by default); every answer must be
a 200 or a 429/503 with `Retry-After`, never more served than the quota
less the measured phases' requests still in its window, refusals with a
p95 within 500 ms and served answers within 1 s, and the server must
still answer after (spec V1 §15.1, "Charge
source"). A quota the measured phases would reach, or an overload as
long as the window, is refused before anything runs. The `Performance` workflow (`perf.yml`) runs it
with `--enforce` every night at the reference scale (250 000 records,
10 minutes at 5 requests/s, OS cache dropped) and, at a reduced scale
(50 000 records, 2 minutes), on every pull request to `main` but one
that changes documentation only (decision I-51); it keeps the report as an artifact, labelled as a
GitHub runner measurement: the reference workstation stays a human step
(L8-i). See `docs/perf/` for a recorded run.

`scripts/docker-e2e.sh` runs the whole Docker journey: build the image
(or take `IMAGE`, already built), start it with its own `silene run`,
configure and publish through the Admin API, search with a public key,
restart, back up in the container and restore the archive into a fresh
volume (keys, configuration and OAI identity back, the publication
suspended until resumed; then a restore prepared from the admin API and
applied by "restart now" under `--restart unless-stopped`), and — with
`PREVIOUS_IMAGE` (verified with cosign when
`PREVIOUS_IDENTITY` is set) or `PREVIOUS_REF=origin/main` —
first start the previous release on the same state volume so the new
image migrates it in place: a schema change must leave a verified
automatic backup (I-10 manifest and checksums, the schema it holds), no
change must leave none. CI runs it in the `docker-e2e` job; `release.yml`
runs it on the release candidate image, from the previous release's
image (TST-19).

`scripts/release/` holds the release chain's steps (lots L7-c, L7-e):
`plan.sh` (version, whether the run may publish, platform signing, the
previous release of the reference repository), `check-environment.sh`
(the `release` environment's protection), `registry-state.sh` and
`github-release.sh` (idempotent image push; draft release, verified, then
published), `previous-archive.sh` (TST-19's archive, verified with
cosign), `signpath-artifact-configuration.xml` (reference copy of the
SignPath configuration),
`build-image.sh` (native BuildKit build to an OCI archive),
`oci_merge.py` (platforms joined by digest into one index),
`push-image.sh` (`skopeo --preserve-digests`, read back),
`sbom.sh` (CycloneDX with syft), `bundle.py` (`SHA256SUMS` and its
checks), `install-tools.sh` with `tools.lock` (syft, cosign and BuildKit
pinned with their SHA-256), and `dry-run.sh` (`make release-dry-run`).
`tests/security/test_v1_l7c_release.py` and
`tests/security/test_v1_l7e_publication.py` pin the workflow's invariants
(nothing published or signed without a pushed tag, secrets only in the
`release` environment's jobs, permissions, pinned tools and actions,
gates, draft then verify then publish, strict TST-19) and test the
scripts against fakes of `gh`, `cosign`, `skopeo` and `docker`.

`scripts/server-archive/` builds and tests the Linux server archive:
`build.sh` (also `make server-archive`), `test-install.sh` (offline
install in a container: dry run, install, `selfcheck` without Python in
`PATH`, `/v1/livez`, uninstall with an exported backup, `--purge`) and
`test-systemd.sh` (install, upgrade, rollback, then uninstall with an
exported backup, with and without `--purge`, and the backup restored on
a new install: the publication comes back suspended). The `server-archive` workflow runs
them for x86_64 and aarch64; `tests/security/test_v1_l7a_server_archive.py`
pins the unit's hardening and the installer's guarantees.

`scripts/desktop/` tests the desktop previews on the runner that built
them (lot L7-d): `install-test-windows.ps1` (per-user MSI) and
`install-test-macos.sh` (`.pkg`) install the package, run the installed
app's `--selfcheck` with no Python on the `PATH`, launch it `--headless`
and probe the assistant with `probe.sh` (sign-in page, admin key, setup
wizard, `/v1/livez`) before stopping and uninstalling it; the uninstall
keeps the data, then they install it again and erase the data from
Silene (`POST /admin/v1/retirement/erase`, decision I-38) before the
last uninstall.
`tests/security/test_v1_l7d_desktop.py` pins the workflows (Briefcase
targets, pinned runners, install test, preview names, no secret) and
tests the launcher (selfcheck, headless, backup before migration, restore
marker).

The suite ships **~840 tests** (count grows with each sprint; run
``pytest`` locally for the current figure), organized as follows:

```
tests/
├── conftest.py                             # fake adapter, tmp home, deterministic admin key
├── browser/                                # Chromium + axe + keyboard against a real uvicorn (L6-a)
├── contract/test_contract.py               # OpenAPI + response-model shape
├── integration/
│   ├── test_admin_api.py                   # admin HTTP surface
│   ├── test_admin_ui.py                    # admin UI flows (login, config, keys, usage)
│   └── test_public_api.py                  # /v1/* happy paths
├── security/
│   ├── test_security.py                    # authn, allowlists, rate limiting
│   ├── test_vague1_hardening.py            # C1-C6 (bootstrap, cookie, PII, redaction, session, CORS/headers)
│   ├── test_vague2_robustness.py           # H1-H5, H11 (N+1, retries, max_depth, ETag/304, login RL, redirects)
│   ├── test_vague3_hardening.py            # H6-H8, M3-M7 (XSS, key_id regex, mapper, buckets, raw_fields, docs)
│   ├── test_vague4_observability.py        # H9-H10, M1-M2, M5 (Prometheus, structlog, indexes, pagination, ES gate)
│   └── test_vague5_spec.py                 # M8-M9, L1-L4 (cross-validators, optional endpoints, gap coverage)
└── unit/
    ├── test_cli.py                         # operator CLI
    ├── test_mapper.py                      # mapping modes
    ├── test_persistence.py                 # SQLite store
    └── test_query_policy.py                # policy engine
```

Any change to a public behavior ships with a regression test — see [CHANGELOG.md](./CHANGELOG.md) for the running record.

---

## Project layout

```
Silene/
├── app/
│   ├── adapters/http_engine.py      # shared HTTP layer: retries, auth, client lease
│   ├── adapters/elasticsearch/      # httpx-based adapter with retries + version gate
│   ├── adapters/solr/               # Solr adapter: escaping, term fq, cursorMark harvest
│   ├── admin_api/                   # /admin/v1/* routes
│   ├── admin_ui/                    # Jinja2 templates + routes for /admin/*
│   ├── auth/                        # API key manager, admin & public dependencies
│   ├── config/                      # Pydantic models + YAML ConfigManager
│   ├── logging/                     # structlog bootstrap + request_context
│   ├── mappers/                     # SchemaMapper, defensive mode helpers
│   ├── metrics/                     # Prometheus registry + counters/histograms
│   ├── network/                     # public address, Host + forwarded-header edge, checks, proxy snippets
│   ├── public_api/                  # /v1/* routes
│   ├── query_policy/                # SecurityProfile enforcement + cache-key
│   ├── rate_limit/                  # InMemoryRateLimiter (named constants)
│   ├── schemas/                     # Pydantic response models (Record, SearchResponse)
│   ├── storage/                     # SQLiteStore (keys, sessions, quotas, usage)
│   ├── maintenance/                 # backups and restores for the API/console/CLI, retention, restart, credentials to re-enter
│   ├── update/                      # backup format, journalled restore, migration behind a backup, server-archive upgrade + rollback
│   ├── cli.py                       # `silene` entry point
│   ├── desktop.py                   # desktop launcher (window, --headless, --selfcheck)
│   ├── dependencies.py              # DI container with threadsafe reload()
│   ├── errors.py                    # AppError + JSON renderer
│   ├── http_cache.py                # Cache-Control + ETag + 304 helper
│   ├── main.py                      # FastAPI app, middleware chain, /metrics
│   └── runtime_paths.py             # path resolution + bootstrap-key precedence
├── examples/config.yaml             # annotated reference config
├── scripts/setup.sh                 # venv + editable install
├── scripts/server-archive/          # Linux server archive: build, payload (install.sh, unit), tests
├── scripts/desktop/                 # desktop previews: install tests (Windows, macOS), assistant probe
├── packaging/desktop/silene/        # Briefcase entry package (`python -m silene` → app.desktop)
├── tests/                           # security + integration + unit (see above)
├── CHANGELOG.md
├── INSTALL.md
├── LICENSE
├── Makefile
├── pyproject.toml
├── README.md
├── SPECS.md                         # product specification in force (French)
└── docs/specs/silene-v1.md          # V1 product specification, proposal under review (French)
```

---

## Scope & roadmap

### V1 (shipped)

- Elasticsearch, OpenSearch **and Apache Solr** adapters, read-only always; imports write only to Silene's own store.
- Public `/v1/*` with query-policy enforcement, including `/v1/suggest`.
- Admin `/admin/v1/*` and operator UI under `/admin/*`.
- YAML configuration with cross-field validation.
- SQLite state (keys, sessions, quotas, usage) with hot-path indexes.
- Security hardening (see [Security model](#security-model)).
- Prometheus metrics + structured JSON logs + opt-in OpenTelemetry.
- HTTP response caching with ETag / 304; JSON-LD and CSV output flavours.
- Rate limiting (in-memory by default, Redis opt-in).

### Retired in v1.0.0, restored in Sprint 23

- `GET /v1/manifest/{id}` was retired in v1.0.0 and **restored in
  Sprint 23** as a thin `302` redirect (not a proxy) to the record's
  `links.iiif_manifest` value. Available when the deployment uses the
  `museum` schema profile and maps a manifest URL on the backend
  record. See CHANGELOG.

### Out of scope for V1

- Multi-tenant isolation.
- Deep pagination in the public API (no cursor; see
  `docs/decisions-phase2.md`). Point-in-Time snapshots for OAI-PMH were
  considered and rejected (DP-1).
- Native MCP server (SPECS explicitly lists this as future work).
- **Signed** desktop installer. The unsigned Briefcase previews are
  listed under *Current delivery*; signing and notarisation wait for the
  certificates (docs/signing.md).

Follow-ups for these are tracked in [CHANGELOG.md](./CHANGELOG.md) and the SPECS.

---

## License

Silene is licensed under the **Apache License 2.0** (SPDX `Apache-2.0`):
see [`LICENSE`](./LICENSE), the text that grants the rights. Every
artifact declares that same licence and ships the file: the wheel
(`License-Expression: Apache-2.0`, `License-File: LICENSE`), the server
archive (`LICENSE` at its root), the OCI image
(`org.opencontainers.image.licenses=Apache-2.0`,
`/usr/share/doc/silene/LICENSE`) and the desktop installers (decision
I-27). Contributions come under the same licence
([CONTRIBUTING.md](./CONTRIBUTING.md)).
