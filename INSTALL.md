# Installation and Local Operations

## Recommended first run (single command)

```bash
./scripts/setup.sh
silene start
```

`silene start` is the first-run-friendly launcher introduced in
Sprint 16. It:

1. creates `config/silene.yaml` + the state DB if they do not exist;
2. generates the bootstrap admin key and **prints it to the terminal**
   (and also stores it in `data/bootstrap_admin.key`, 0600);
3. mints a one-time magic link
   `http://127.0.0.1:8000/admin/setup-otp/<token>` that opens the
   admin UI wizard without the login form;
4. opens that URL in the default browser (pass `--no-browser` on
   headless hosts — the link is still printed to stdout);
5. drops into uvicorn so the service actually answers.

The magic link is single-use and expires after 5 minutes. A subsequent
`silene start` reuses the existing key and mints a fresh link.

## Manual flow (operator-oriented)

```bash
./scripts/setup.sh          # venv + editable install
silene init                # scaffold config + state DB
silene check-config        # validate silene.yaml
silene run                 # production-style (no --reload)
# or: make dev              # auto-reload for development
```

## Useful operations

```bash
silene print-paths
silene check-backend
silene selfcheck --json   # SQLite 3.37+ with FTS5, local SILENE_HOME, instance lock
```

`SILENE_HOME` must be on a local disk: the mirror store (SQLite) refuses
a network share (NFS, SMB, sshfs, AFP), and only one Silene process may
use a given home.

Imports write only to that store: choose it as the backend with
`backend: {type: mirror}` (no URL, index or credentials; decision
I-15), then run a source from the admin UI (*Imports*), or upload the
file of a declared file source to
`POST /admin/v1/imports/upload?source_id=<id>&mode=replace`. The public
API and OAI-PMH then read the store, never an engine. Stopping Silene
pauses a running synchronisation (resume it after the restart with
`POST /admin/v1/jobs/<id>/resume`); one cut off by a crash resumes at
its checkpoint, except an upload, whose file is removed: upload it again.

## Desktop bundle (experimental, Sprint 17)

For non-technical operators, a packaged build is in preview. The
runtime is identical (FastAPI + SQLite) but wraps into a native
window:

```bash
# install the extra once
python -m pip install -e ".[desktop]"

# launch in a pywebview window
silene-desktop
```

The launcher auto-selects a loopback port, mints the same one-time
magic link as `silene start`, and opens the wizard inside the
native webview. Config and state live in the OS-native user data
directory:

- Windows: `%APPDATA%\Silene`
- macOS: `~/Library/Application Support/Silene`
- Linux: `$XDG_DATA_HOME/silene` (or `~/.local/share/silene`)

Binary installers (`.msi`, `.pkg`, AppImage) are produced by the
`release.yml` GitHub Actions workflow on every release tag.
**The artefacts are intentionally unsigned** (keeps the project
free, no $99/year Apple fee, no $400+/year Authenticode EV cert).
Windows SmartScreen and macOS Gatekeeper will warn at first launch;
see [docs/first-launch.md](./docs/first-launch.md) for the 2-click
bypass procedure.

The launcher redirects its output to a log file under `SILENE_HOME`
because the Windows build is windowed (no attached cmd console).
Logs land at:

- Windows: `%APPDATA%\Silene\logs\launcher.log`
- macOS: `~/Library/Application Support/Silene/logs/launcher.log`
- Linux: `$XDG_DATA_HOME/silene/logs/launcher.log`

Set `SILENE_DESKTOP_CONSOLE=1` to keep stdout/stderr attached to the
terminal when running the launcher from a shell.

If the embedded `pywebview` window fails to open (missing WebView2
on Windows 10 < 1803, missing WebKitGTK on a minimal Linux) the
launcher falls back to a native message box with the URL to paste
into any browser — the server itself is unaffected.

## Admin access

- Admin UI login: `http://127.0.0.1:8000/admin/login`
- Admin API base: `http://127.0.0.1:8000/admin/v1`

## Public access

- Public API base: `http://127.0.0.1:8000/v1`
- Until you publish, every public route except the probes answers
  `503 unpublished` and never calls the backend. Publish from the setup
  wizard (step *Access*: status and how Silene tells public records from
  internal ones; step *Fields*: what each field may be used for), or
  set the `publication` block of the config (see README, *Publication*).
- Publishing measures the source's support level (README, *Support
  level*): Elasticsearch and OpenSearch in a supported version are level
  B; a version outside the supported range is level C and needs
  `publication.level_override` (a reason and a date); no visibility
  proof or refused credentials is level D and never publishes.
- Emergency stop: *Suspend publication* on the dashboard, or
  `POST /admin/v1/publication/suspend`; resume the same way.
- Liveness: `GET /v1/livez`
- Readiness: `GET /v1/readyz` (anonymous; `503` + `Retry-After` while the configured index cannot answer a search; cached 5 s)

## Silene in front of an Omeka S site (local install)

This path puts Silene on your own computer in front of an existing
Omeka S site (4.1 or 4.2), without editing any file. Silene keeps its
own copy of what the site shows to every visitor, and its public API
answers from that copy: the Omeka S site is only read, never changed.

1. **Install.** Python 3.10+ on the computer, then from a checkout:

   ```bash
   ./scripts/setup.sh      # virtualenv + editable install
   ```

   The copy is `data/mirror.sqlite3` under `SILENE_HOME` (default: the
   current directory; the desktop bundle uses the OS user data
   directory). It must be on a local disk,
   not a network share; `silene selfcheck --json` checks it (SQLite 3.37+
   with FTS5, local disk, one Silene per home).
2. **First start.** `silene start` creates the configuration and the
   state database, prints the bootstrap admin key (also stored in
   `data/bootstrap_admin.key`, 0600) and opens a one-time link to the
   admin console (5 minutes). Later starts: `silene start` again, or
   `silene run`.
3. **Admin login.** Open `http://127.0.0.1:8000/admin/login` and paste
   the admin key if the one-time link has expired.
4. **The Omeka S assistant.** *Setup wizard* → *Use the Omeka S
   assistant* (`/admin/ui/setup/omeka`), in English or French (language
   switch in the header):
   1. *Address*: the address of the site as a browser shows it
      (`https://collections.example.org`, a public site under `/s/<site>`,
      or the API address ending in `/api`). Silene checks it with a few
      anonymous requests and shows the Omeka S version: 16 requests at
      most and 10 s in all for each check, shared by every address it
      tries (a `/s/<site>` address and its installation), and the check
      runs again when you continue (`SILENE_DISCOVERY_MAX_REQUESTS`,
      `SILENE_DISCOVERY_DEADLINE`). Any other answer is refused with a
      plain message and nothing is set up.
   2. *Information to show*: the first time, Silene switches to its own
      store (`backend: {type: mirror}`), unpublished, and declares the
      site as a source. It reads up to 100 public items, proposes where
      each piece of information (title, creators, date...) is kept and
      shows real examples before and after. Nothing is shown to the
      public until you tick it; what you show can also be searched. The
      identifier and type of each record are always part of it.
   3. *Copy*: Silene copies the public items of the site with the
      information you chose. The page follows the copy on its own.
      Changing the information to show while a copy runs stops that copy
      at its next page and starts a fresh one; a copy read but not put in
      service says so and offers to run it again.
   4. *Publication*: who may use the API (only you with a key that has
      preview access, the default; partners with a key; or everyone).
      The page then gives a record URL to try, such as
      `http://127.0.0.1:8000/v1/records/<id>`. The API answers on this
      computer only until the computer is published on the network (see
      *Deploying behind a reverse proxy*).

   The assistant refuses to replace a publication already served from
   a search engine (`409 publication_in_service`) and to take over a
   configuration that declares other sources (`409 other_sources_declared`):
   use the expert wizard and the *Data imports* and *Mapping* pages
   there. Coming back with the same address resumes where you were.
   While publication is suspended (emergency stop, or a copy too old),
   the assistant may change the information to show and copy the site
   again, but refuses to publish (`409 publication_in_service`): only
   *Resume publication* on the dashboard lifts a suspension.

**What Silene reads from Omeka S, and what it never reads.** The REST
API anonymously, never with a key or a password: the public items, their
public values and the public item sets. It never reads a private item,
a private value, `o:title` (Omeka stores the first title there, private
or not: the title comes from the public `dcterms:title` values), links
to other resources (their titles may be private), media files or
thumbnails. It never forwards a search to Omeka S.

**Copies.** An Omeka S site is always copied in full: its API does not
date deletions, so an item gone from the site (deleted or made private)
is withdrawn by the next full copy, once Silene has asked the site for
it by its id and the site no longer shows it (an item a page shift made
it miss is kept, never withdrawn). Silene copies the site again at
least once a day (`mirror.visibility_max_age_hours`, 24 h at most); if no
copy succeeds in time, the publication is suspended rather than served
out of date. Items added or removed during a copy do not stop it. A
copy whose reading of the site cannot be trusted (pages that do not add
up to the total the site announces, item sets changed during the read,
too many items to check one by one) stops with an explicit error such as
`source_changed` and changes nothing already published:
run it again (*Run the copy*). Changing the information to show
later copies the site again before the API answers.

## Silene in front of Apache Solr

Silene reads a Solr 9.x or 10.x core (standalone) or collection
(SolrCloud) directly, and never writes to it (lots L2-S-a and L2-S-b,
decision D-7). Solr is certified on 9.11.0 and 10.1.0 in CI and supported
from 9.11 up to 10 and from 10.1 up to 11 (see
[docs/compatibility.md](./docs/compatibility.md)): such a source is
**level B**, *compatible under conditions*, like Elasticsearch and
OpenSearch, and publishes once its mapping and visibility are validated;
another version is level C (publication refused without an expert
acknowledgement).

In the setup wizard (`/admin/ui/setup`), pick *Apache Solr (9.x or 10.x)*
and enter the server address **without** `/solr` (`http://localhost:8983`;
an address ending in `/solr` is refused with the corrected one), then
*Test connection*: Silene reads `/solr/admin/info/system` once and shows
the version. At the next step, enter the core or collection, or leave it
empty and *Scan the backend* to list them. *Detect a backend on this
machine* also tries `localhost:8983`. Or configure it in
`config/silene.yaml`:

```yaml
backend:
  type: solr
  url: http://localhost:8983   # the Solr server, without /solr
  index: catalogue              # the core, collection or collection alias
```

`backend.url` is the server address, not a core URL: Silene adds
`/solr/<index>/select` itself and identifies Solr at
`/solr/admin/info/system`. A URL ending in `/solr` is refused, as is
`auth.mode: api_key` (use `basic` or `bearer`, with the rules of
*Backend authentication* below). The account needs read access to the
core's `/select` (searches are `POST` with a form body, so that long
queries and wide publication scopes fit: allow `POST` to `/select` in a
proxy or firewall in front of Solr), schema API (`/schema/uniquekey`,
`/schema/fields`, `/schema/fieldtypes`) and `/admin/luke`, and to the
server's `/solr/admin/info/system` and `/solr/admin/cores` (standalone)
or `/solr/admin/collections` (SolrCloud), all `GET`; nothing that
updates a core. With Solr's rule-based authorization these are the
permissions `read` (which covers `/select` whatever the method) and
`schema-read` on the core, `config-read` for `/solr/admin/info/system`
(without it the version cannot be checked: level D; the health then
reports only whether the core answers, and an alias is "not verified"),
and `core-admin-read` or `collection-admin-read` for the core list and
health.

`silene check-config` validates the file and `silene check-backend`
prints the core (or collection) status with the Solr version, and fails
on a version outside 9.x and 10.x. The schema needs a uniqueKey (the
OAI-PMH harvest pages with `cursorMark` on it). Facets and sorts need
untokenized fields with docValues, or indexed and uninvertible (a
`string` copy of a text field, say), never a `TextField`; filters and the
visibility field need an untokenized field. A sort, the tie-breaker and
the OAI datestamp must be single-valued: Solr would sort a multi-valued
field on its smallest or largest value, so Silene refuses it before
publishing.
Results stop at 10 000 records deep (Silene's own window, Solr having
none) and the security profile's `max_depth` stays the public limit.
Silene fixes the parser settings of every query (`defType`, `qf`,
`q.op`, `mm`, `uf`) and turns Solr's `${...}` macro expansion off
(`expandMacros=false`): a `/select` handler whose `invariants` force one
of these would override Silene, so keep them out of its invariants. A
search larger than Solr accepts (a form body over
`formdataUploadLimitInKB`, 2 MiB by default, or more terms than
`maxBooleanClauses`, 1024 by default) is refused as `400
unsupported_operation`; before publishing, Silene runs one search under
the whole publication scope and refuses a scope Solr cannot serve (many
collections with many values each). Raise `maxBooleanClauses` in
`solr.xml` and the core's `solrconfig.xml` if such a scope is intended.

To run the integration suite against a local Solr, start it standalone
(`bin/solr start --user-managed`, or the `solr` image with
`solr-foreground --user-managed`: Solr 10 starts in SolrCloud mode
otherwise) and copy `tests/real_backend/solr/configset` to
`<solr home>/configsets/silene-it`; the suite creates and unloads its own
cores (see the *Development* section of the README).

## Runtime path variables

- `SILENE_HOME`
- `SILENE_CONFIG_PATH`
- `SILENE_STATE_DB_PATH`
- `SILENE_BOOTSTRAP_ADMIN_KEY`
- `SILENE_METRICS_TOKEN` — bearer token for scraping `/metrics`; without it only the admin key opens `/metrics`, in every environment (example scrape job: `ops/prometheus/prometheus.yml`)

## Stop/restart

- Stop: `Ctrl+C`
- Restart: `silene run`

## Constrained environments

If internet access is restricted, install from internal mirror/wheelhouse:

```bash
python -m pip install --no-index --find-links /path/to/wheels -e .[dev]
```

Then continue with `silene init` and `silene run`.

## Deploying behind a reverse proxy

Silene is a plain ASGI app; put it behind nginx, Traefik, Caddy, or any TLS
terminator. Two knobs must be aligned between the proxy and the app:

1. **Trusted-proxy list**: enables rewriting `request.client.host` and
   `request.url.scheme` from `X-Forwarded-For` / `Forwarded` headers so that
   rate limiting and audit logs attribute traffic to the real client, not
   the proxy loopback.
2. **HTTPS**: with `SILENE_ENV=production`, HSTS and secure cookies rely on the
   request reaching the app as HTTPS. `ProxyHeadersMiddleware` needs to see
   `X-Forwarded-Proto: https` from a trusted hop.

### Config

Add a `proxy` block to `config/silene.yaml`:

```yaml
proxy:
  trusted_proxies:
    - 127.0.0.1
    - 10.0.0.0/8
  allowed_hosts:
    - silene.example.org
```

- `trusted_proxies` gates the `X-Forwarded-*` rewrite. Use `["*"]`
  only when the app is guaranteed unreachable except through the proxy.
- `allowed_hosts` is applied by `TrustedHostMiddleware`: any request
  whose `Host` header does not match is rejected with `400` before the
  handler runs. Leave empty for local dev; pin it in production to the
  names the service is actually advertised under (wildcards supported,
  e.g. `*.example.org`).

### Backend authentication

Elasticsearch 8+ ships with security enabled by default. Configure the
adapter's credentials under `backend.auth` — never in `backend.url`:

```yaml
backend:
  url: https://elasticsearch.internal:9200
  auth:
    mode: basic          # none | basic | bearer | api_key
    username: silene_ro
    password_env: SILENE_BACKEND_PASSWORD   # secret read from env at boot
```

Inline `password` / `token` values are accepted in-memory (so a
round-trip through `PUT /admin/v1/config` works) but are stripped by
`ConfigManager.save()` so the on-disk YAML never contains the secret.
The `*_env` indirection is the recommended form.

Credentials are only sent over HTTPS, or to this machine (`localhost`,
`127.0.0.0/8`, `::1`). A `backend.url` on plain `http://` with any
`auth.mode` other than `none` is refused, including on a private Docker
network (CON-05): enable TLS on the cluster, or give Silene anonymous
read access to the published index.

The account needs `read` and `view_index_metadata` on the published
index or alias, nothing on the cluster. Without the cluster `monitor`
privilege the root answers 403: Silene then identifies the engine from
the indices' `index.version.created` and grades it B with the version
unverified (wizard: "not readable"). `monitor` is optional on
Elasticsearch, where it opens the whole cluster state; on OpenSearch,
grant the single action `cluster:monitor/main` so the version is checked
against the supported range. The wizard's *Test connection* refuses
credentials over plain `http://` to a remote host before sending them.

### Multi-worker deployments

The default rate limiter is **per-process**. Running with more than one
worker without a shared backend silently multiplies the published
public rate limit by the worker count. Silene therefore:

- refuses to start in production (`SILENE_ENV=production`) when
  `SILENE_WORKERS` / `WEB_CONCURRENCY` / `UVICORN_WORKERS > 1` and
  `SILENE_RATE_LIMIT_REDIS_URL` is unset;
- prints a loud warning in development in the same situation.

Set `SILENE_RATE_LIMIT_REDIS_URL=redis://...` to share state across
workers, or keep the default single-worker run.

### Example: nginx

```nginx
upstream silene {
  server 127.0.0.1:8000;
}

server {
  listen 443 ssl http2;
  server_name silene.example.org;

  ssl_certificate     /etc/ssl/silene.crt;
  ssl_certificate_key /etc/ssl/silene.key;

  # Force HTTPS; Silene emits HSTS with SILENE_ENV=production.
  add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;

  location / {
    proxy_pass http://silene;
    proxy_set_header Host              $host;
    proxy_set_header X-Forwarded-Proto https;
    proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Host  $host;
    proxy_read_timeout 30s;
  }
}

server {
  listen 80;
  server_name silene.example.org;
  return 301 https://$host$request_uri;
}
```

### Example: Traefik (static labels)

```yaml
labels:
  - traefik.enable=true
  - traefik.http.routers.silene.rule=Host(`silene.example.org`)
  - traefik.http.routers.silene.entrypoints=websecure
  - traefik.http.routers.silene.tls=true
  - traefik.http.services.silene.loadbalancer.server.port=8000
  # Ensure Traefik forwards the standard X-Forwarded-* headers (default on).
```

### Sanity check

After deploying, from an external client:

```bash
# Public liveness should be reachable without a key.
curl -sfI https://silene.example.org/v1/livez

# /metrics should refuse anonymous scrapes in prod.
curl -sI https://silene.example.org/metrics               # expect 401
curl -sI https://silene.example.org/metrics \
     -H "Authorization: Bearer $SILENE_METRICS_TOKEN"     # expect 200

# /docs should be hidden (404) in prod.
curl -sI https://silene.example.org/docs                  # expect 404
```

Audit logs (look for `"route":"/v1/..."` entries) should carry the real
client IP in their `subject` / rate-limit bucket. If they still report the
proxy IP, `proxy.trusted_proxies` is not picking up the hop.
