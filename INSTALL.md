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
