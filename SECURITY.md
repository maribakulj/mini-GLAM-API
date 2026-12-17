# Security Policy

Silene is aimed at small GLAM institutions (galleries, libraries, archives,
museums) that expose public data through a hardened façade. Because users may
not have in-house security staff, we take vulnerability reports seriously and
try to respond quickly.

## Supported versions

Silene has not been released yet. Security fixes land on the `main`
branch; once a first release is tagged, this table will list the
release lines that receive them.

| Version | Security fixes |
| --- | --- |
| `main` | Yes |

## Reporting a vulnerability

**Do not open a public GitHub issue for security problems.**

Report privately via one of:

1. GitHub → repository page → `Security` tab → *Report a vulnerability*
   (uses GitHub's private advisory flow).
2. E-mail the maintainer listed in `pyproject.toml` (PGP key on request).

Please include:

- A minimal reproducer or description of the attack path.
- The version/commit SHA you tested against.
- The impact you observed or expect (data disclosure, DoS, privilege
  escalation, etc.).
- Any suggested mitigation if you have one.

We aim to:

- Acknowledge receipt within **3 working days**.
- Provide a first impact assessment within **10 working days**.
- Ship a fix (or a documented mitigation) within **30 days** for
  high/critical issues, longer for medium/low with agreement.

## Scope

In scope:

- The `app/` runtime (FastAPI service, admin API, admin UI, adapters).
- The default configuration templates under `examples/`.
- The operator CLI (`silene`) and the setup scripts.
- The documented deployment paths (Docker image, reverse-proxy recipes in
  `INSTALL.md`).

Out of scope:

- Issues requiring already-compromised admin credentials to exploit
  (unless the issue is privilege escalation *beyond* admin).
- Vulnerabilities in backend engines themselves (Elasticsearch,
  OpenSearch) — please report those upstream.
- Denial-of-service from unconstrained infrastructure (e.g. running the
  service without the documented rate-limit / reverse-proxy guidance).
- Social-engineering attacks against maintainers.

## What we ask of reporters

- Please act in good faith, avoid privacy violations, and do not exfiltrate
  data beyond what is necessary to demonstrate the issue.
- Give us a reasonable window to fix before public disclosure; we are
  happy to coordinate a CVE and a public advisory.

## Dependencies

Every dependency is locked by hash (`requirements.txt` for what Silene
ships, `requirements-dev.txt` for what CI runs). `pip-audit --strict`
scans both locks on every pull request, on `main`, before every release
and once a night (`.github/workflows/audit.yml`, decision I-55): any
published advisory turns CI red, whatever its severity, and the locked
package is raised to a fixed version (as decision I-54 did for
starlette, anyio, idna and certifi). An advisory with no installable fix
is ignored only by `--ignore-vuln <ID>` in that workflow, cited by a
decision of `docs/decisions-v1.md` with its reason and a review date at
most 30 days away. Dependabot proposes the upgrades.

## Outbound connections

Silene connects only to the sources an administrator configured, never
to an address a public caller gives. Every connection to a source goes
through a destination guard (decision I-58): link-local, cloud metadata
and other special addresses are always refused, also when written inside
an IPv6 address (mapped, NAT64, 6to4, Teredo), and the network of a
source is declared, never learned (decision I-60): a name is public
unless its form says internal (`localhost`, a name without a dot,
`.local`, `.internal`, `.home.arpa`) or an administrator confirmed it
(`address_scope: internal`). A public name that resolves to the local
network is refused, in every client and after every restart. A certificate the system does not trust stops the connection
before any credential is sent. A private CA beside the system's trust
store (SEC-10) is not configurable yet: `SSL_CERT_FILE` replaces the
store.

## Hardening baseline

The current security posture is summarised in the `Security model` section
of the README and in `docs/post-audit.md`. The December 2026 audit and
its fixes (with one regression test per finding) are tracked in
`docs/remediation-plan.md`.

Defaults an operator should know: Silene never writes to the engine it
reads (imports are frozen, decision D-2); the OAI-PMH provider
(`oai.enabled`) and the update check (`maintenance.release_check`) are
off; `/metrics` always needs the admin key or `SILENE_METRICS_TOKEN`; API keys are `public` unless
created with `role: admin`; only `admin` keys reach `/admin/*` and
`/metrics`, and an admin key is refused on the public API. Known gaps being worked on are
tracked under the `security` label in the issue tracker.
