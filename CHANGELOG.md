# Changelog

All notable changes to Silene (named EGG-API until December 2026) are
documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Renamed: EGG-API becomes Silene

The project, its CLI (`silene`, `silene-desktop`), Docker image
(`ghcr.io/<owner>/silene`, home `/var/lib/silene`), Python distribution
(`silene-api`), environment variables (`SILENE_*`), files
(`config/silene.yaml`, `data/silene_state.sqlite3`), metrics
(`silene_*`), alerts, cookies, loggers and JSON-LD prefix are now named
Silene. EGG-API was never deployed, so no compatibility layer is kept:
the old names are simply gone.

`docs/specs/silene-v1.md` adds the V1 product specification as a
proposal under review; `SPECS.md` stays the specification in force.

### V1 conformity, lot L8: acceptance (the automatable part)

Plan [docs/plan-v1.md](./docs/plan-v1.md) L8; spec V1 §14, §15, §18;
decisions I-9, I-14. The human parts (user panel, real corpora,
independent security audit, screen readers, reference workstation) are
marked BLOQUÉ (humain) in the plan.

- **Performance targets enforced (L8-a).** Spec V1 §15.1. Tests:
  `tests/security/test_v1_l8a_perf.py`.
  - The bench's verdict (`app.perf.bench.assess`) covers every target:
    p95 simple ≤ 500 ms and with facets ≤ 1 s, unexpected errors < 1 %,
    the load actually held (at most 1 % of requests started late), and
    two budgets derived from the reference machine of §15.1: the
    server's peak memory at most a quarter of 8 GiB, a store that fits
    three times in 10 GiB of free disk. An unknown value is a miss.
  - `python -m app.perf --enforce` exits 1 on any miss; the JSON report
    carries the whole verdict under `verdict` (`met`).
  - `perf-nightly.yml` becomes `perf.yml` ("Performance"), actions pinned
    by commit: the nightly job (250 000 records, 10 minutes at 5
    requests/s, OS cache dropped) and a pull-request gate at a reduced
    scale (50 000 records, 2 minutes), only for the pull requests that
    touch the read path of the store, both with `--enforce`.
- **Load and controlled degradation (L8-b).** Spec V1 §15.1 ("Charge
  source"), TST-18, SPECS §36.4. Tests:
  `tests/security/test_v1_l8b_load.py`, on a real `uvicorn` with
  concurrent clients, each on its own connection.
  - `app.perf.load`: closed-loop clients and a summary of what came back
    against the quota (served never above it over a phase shorter than
    the window, the quota really reached, no answer other than 200, 429
    or 503, every refusal with `Retry-After`).
  - The bench's overload phase (`--overload-seconds`,
    `--overload-clients`, `--public-quota`) enters the verdict, with a
    liveness check after it; both jobs of `perf.yml` run it. A quota
    the measured phases would reach, or an overload as long as the
    quota window, is refused (exit 2).
  - Direct mode against an Elasticsearch stand-in that cancels a search
    whose connection closed, as Elasticsearch and OpenSearch do: no
    search reaches the source for a refused call (quota, depth), never
    more searches open at once at the source than callers at Silene, a
    source slower than `timeout_seconds` gives a 503 with `Retry-After`
    within `timeout × (max_retries + 1)` plus the backoff, after exactly
    `max_retries + 1` attempts; Silene's own cost, measured apart from
    the source's, stays under the simple-search budget.
  - No request path changed: the existing ceilings already held. Silene has
    no configured concurrency ceiling towards the source (see the plan,
    L8-b): the bound proven is "no more than its callers".
- **Guides in French and English (L8-c).** Spec V1 §14
  ("Documentation"), §18 ("guides FR/EN"). Tests:
  `tests/security/test_v1_l8c_docs.py`.
  - `docs/guide/en/` and `docs/guide/fr/`, page for page: Silene in ten
    minutes, operating Silene, using the public API, compatibility
    (support levels and what each software reaches), troubleshooting,
    privacy, glossary and error catalogue; a bilingual index
    (`docs/guide/README.md`), linked from README and INSTALL.
  - The glossary and the error catalogue are generated from the
    console's catalogue by `python -m app.admin_ui.messages.catalogue_doc`
    (`--check` exits 1 when a page is stale).
  - The test keeps them in step: the same pages with the same structure
    of headings in both languages, each page in its language, every
    relative link and guide anchor resolving, the generated pages
    current, and every error code of `app/` in both catalogues.
- **Delivery dossier (L8-d).** Spec V1 §18. Tests:
  `tests/security/test_v1_l8d_livraison.py`.
  - `docs/livraison-v1.md` maps each condition of done and each
    deliverable of §18, each blocking scenario of §15.3 and each
    acceptance indicator of §15.1 to its evidence (files, tests, CI runs
    checked against the GitHub API, decisions) or to what is missing,
    and states the verdict: V1 is not done; releases stay `1.0.0-rc.N`.
  - The test checks that nothing of §18, §15.3 or §15.1 is left out,
    that every state is one of a closed set of honest words, that every
    file cited exists and that every run cited is in the table of
    checked runs.
  - Known dependency vulnerabilities: `pip-audit` reports nine published
    advisories against the locked starlette 1.0.0, anyio 4.13.0,
    idna 3.13 and certifi 2026.4.22. The dossier lists them under C7,
    which stays unproven; the upgrade is left to the maintainer
    (Dependabot PR #34 covers only part of it).
- **Closure (L8-j).** SPECS §36.4 points to the load tests; the plan
  carries the L8 review ("Bilan L8") with the proposed decisions P-1 to
  P-3, kept out of `docs/decisions-v1.md` until the maintainer decides.
- **Dependencies without published advisories (L8-k).** Decisions
  I-54, I-55; spec V1 §18 (C7). Tests:
  `tests/security/test_v1_l8k_audit.py`.
  - Locked at the smallest fixed versions: starlette 1.0.0 → 1.3.1,
    anyio 4.13.0 → 4.14.2, idna 3.13 → 3.15, certifi 2026.4.22 →
    2026.10.18 (both locks). starlette 1.3.1 warns that its `TestClient`
    on `httpx` is deprecated: a test-only warning.
  - `pre-commit` moves from `dev` to a new, unlocked `hooks` extra
    (`./scripts/setup.sh` installs `.[dev,hooks]`): cfgv, distlib,
    identify, nodeenv, pre-commit, python-discovery and virtualenv leave
    the development lock, with their 55 advisories.
  - `dev` gains `pip-audit` (2.10.1) and `openapi-spec-validator` (0.9.0,
    decision I-57), both behind `python_version >= '3.11'`: the fixed
    `filelock` 4.3.0 they bring needs 3.11, and the test matrix starts
    at 3.10.
  - New `.github/workflows/audit.yml` ("Dependency advisories"):
    `pip-audit --strict` on `requirements.txt` and
    `requirements-dev.txt`, blocking, no severity filter; called by
    `ci.yml` (job `audit`), so by every pull request, `main` and every
    release, and scheduled nightly. An advisory is ignored only by
    `--ignore-vuln`, cited by a decision.
- **Load sent to the source (L8-l).** Decision I-53; spec V1 SEC-13,
  §15.1 ("Charge source"). Tests:
  `tests/security/test_v1_l8l_source_load.py` (a real `uvicorn` against
  the stand-in of L8-b, now in `tests/_engine_standin.py`, with a mode
  that does not abandon a search, as Solr may).
  - `backend.max_concurrent_requests` (5, 1 to 50): calls at the source
    at once, per adapter and process; a call waits for a place at most
    one second, then answers `503 backend_saturated` with
    `Retry-After: 1` without touching the source. New connector error
    kind `saturated`; the code is in the console's catalogue and both
    guides' catalogues.
  - `backend.circuit_breaker` (`failure_threshold` 5, 1 to 100;
    `open_seconds` 30, 1 to 600; `app/adapters/circuit.py`): consecutive
    `unavailable` outcomes (transport, time-out, 5xx and 429 after
    retries; never a 4xx nor a refusal) open it; open, every call
    answers `503 backend_unavailable` at once with `Retry-After` the
    seconds left, and `/v1/readyz` is not ready, without a request to
    the source; then one trial call: success closes, failure reopens.
  - A read or write time-out (and a write error) is no longer retried:
    the source may still be working on the request. Connect and pool
    time-outs, refused connections, protocol and read errors, 5xx and
    429 still are. Each attempt gets `min(timeout_seconds, what is left
    of retry_deadline_seconds)`, and no backoff sleeps past the
    deadline (each wait of an attempt is bounded, not the whole call:
    see F11 of the second review below).
  - Several workers: the effective ceiling is workers ×
    `max_concurrent_requests`, logged at start
    (`source_concurrency_ceiling`) and shown in `GET /admin/v1/status`
    (`backend.concurrency`, with `backend.circuit_breaker`).
  - Metrics `silene_backend_inflight`, `silene_backend_circuit_open`,
    `silene_backend_refusals_total{reason}`. The three settings are
    neutral for the widening check (they publish nothing) and refused
    in a `mirror` block. L8-b's slow-source test now expects one
    attempt, not `max_retries + 1`.
- **Outbound connections to a source (L8-m).** Decision I-58; spec V1
  SEC-11, TST-10. Tests: `tests/security/test_v1_l8m_egress.py`.
  - `app/network/egress.py`: `source_client()` is the only factory of a
    client towards a source; the eight that existed (engine adapters,
    detection, discovery, the assistant's detection and collections,
    the OAI-PMH importer, the mapping sample, synchronisation jobs) use
    it, and a static test refuses any other `httpx.Client(` in `app/`
    outside a closed list (Silene's own probe, `app/perf/`, the release
    check, the update's loopback).
  - Its transport resolves the host at each new connection, checks every
    address and connects to a checked one; TLS keeps the name. Always
    refused: unspecified, link-local (cloud metadata), multicast,
    broadcast, reserved, `fd00:ec2::254`, and their IPv4-in-IPv6 forms.
    The class of a name (internal or public) is fixed by its first
    resolution in a client: public then internal is refused (DNS
    rebinding), internal from the start (`localhost`, Docker, intranet)
    is admitted without a setting.
  - A refusal is `503 backend_unavailable` with reason
    `destination_refused` (on admin surfaces only), explained in the
    console's catalogue (`errors.backend_unavailable.address_class`).
    The assistant says "Source on the local network" when the first
    resolution is internal.
  - Source clients no longer use `HTTP(S)_PROXY` (a proxy would hide the
    destination). A self-signed certificate is shown to fail the
    handshake before any `Authorization` header leaves.
- **TLS behind a real reverse proxy (L8-n).** Decision I-59; spec V1
  TST-20. Test: `tests/integration/test_tls_reverse_proxy.py`; CI job
  `tls-proxy` (nginx from apt, `SILENE_TEST_TLS_PROXY=required`, also a
  release gate through `ci.yml`).
  - The nginx configuration of `app.network.snippets` serves a
    certificate from a throwaway CA for `silene.test` in front of a real
    uvicorn, as generated except the certificate paths and the ports 443
    and 80 (an unprivileged test binds free high ports on the loopback).
  - Proven: OAI-PMH `baseURL` and redirects on `https://silene.test:<port>`,
    HSTS on HTTPS only, the console off the public address and the
    session cookie `Secure`, `HttpOnly`, `SameSite` on the loopback, an
    unknown `Host` refused, client `X-Forwarded-*` ignored, readiness
    following the publication, no connection without the CA or with
    another name.
  - Two defects it found, fixed with their own tests: a redirect Silene
    built on the `Host` header (the trailing slash) lost the declared
    port behind nginx's `$host`, and is now moved onto
    `network.public_base_url` (`app/network/links.py`); `/v1/readyz`
    answered ready while the publication was suspended, and is now
    `503 not_ready` (spec V1 OPS-05).
- **OpenAPI checked independently, performance gate and limits (L8-o).**
  Decisions I-51, I-52, I-56, I-57; spec V1 TST-24, §15.1.
  - `tests/contract/test_openapi_validator.py`: `openapi-spec-validator`
    validates `/v1/openapi.json` in direct and mirror mode, and
    `openapi-schema-validator` real answers (search 200 and 400, record
    200 and 404, facets, 503). Skipped on Python 3.10 only.
  - Contract change it required: the public operations declared no error
    answer, and a `422` as FastAPI's `HTTPValidationError`, a shape
    Silene never sends. Every public operation now declares `4XX` and
    `5XX` with the envelope `ErrorResponse` (`app/schemas/error.py`).
    Paths unchanged (snapshot unchanged).
  - `perf.yml`: the pull-request gate runs on every pull request to
    `main` except documentation alone (`paths-ignore`), not on a list of
    read-path files (I-51, review finding F3).
  - Memory and store budgets kept, labelled in the bench and its report
    as derived from the reference machine, to be validated with the
    targets (I-52). Guides: three times the copy's size on disk, and
    slow first searches after a machine restart (I-56).
- **Declared egress perimeter (L8-p).** Decision I-60; spec V1 SEC-11,
  TST-10. Tests: `tests/security/test_v1_l8p_perimeter.py`,
  `tests/browser/test_l8p_perimeter.py`.
  - **Breaking change:** the class of a source's name is no longer
    learned from its first resolution in each client (L8-m). It is
    declared: `localhost`, `*.localhost`, a name without a dot and the
    suffixes `.local`, `.internal`, `.home.arpa` are internal, a literal
    address has its own class, any other name is public unless
    confirmed internal. An intranet source reached by a qualified name
    (split DNS) now needs that confirmation: until then it answers
    `503 backend_unavailable` (`internal_not_confirmed`) and the start
    logs `source_internal_not_confirmed`.
  - New `backend.address_scope` (`auto` or `internal`; refused in a
    `mirror` block, neutral for the widening check; a literal address
    that contradicts it, or a reserved one, is refused by the
    configuration) and `import_sources.address_scope` (migration 20,
    existing sources `auto`; `address_scope` in the admin API's import
    sources). `source_client(perimeter=...)` is required (mypy refuses
    a call without it); the guard keeps no state; a confirmed internal
    name is only connected to its internal addresses, and refused
    (`public_not_expected`) if it resolves only public.
  - `app.network.egress.preflight()` resolves a name without sending
    anything: the wizard and the assistant ask once, before any
    request, when a qualified name resolves internal; the console's
    configuration and import forms have the box *Internal network
    server (intranet)* and refuse a save that needs it with
    `400 invalid_parameter` (`why`); the dashboard shows the incident
    and offers the confirmation, which applies a new revision.
  - The console's catalogue explains `internal_not_confirmed`,
    `public_not_expected` and `special_address` (both guides'
    catalogues regenerated).
- **Each public caller's share of the source (L8-q).** Decision I-61;
  spec V1 SEC-13, §9.2. Tests: `tests/security/test_v1_l8q_fair_share.py`
  (a real `uvicorn` against the stand-in of L8-b, distinct callers by
  key or by `X-Forwarded-For` from a declared proxy).
  - **Breaking change:** on Elasticsearch and OpenSearch,
    `simple_query_string` gets `flags: AND|OR|NOT|PHRASE|PRECEDENCE|WHITESPACE|ESCAPE`:
    `*` (prefix) and `~` (fuzziness, proximity) are text, as on Solr.
    Suggestions are unchanged.
  - One subject for the quota and the share
    (`app.auth.dependencies.public_subject`): `key:<key_id>`, else
    `ip:<address>` with IPv6 grouped by /64 (an IPv4-mapped address is
    its IPv4), else `anonymous`; kept in a context variable
    (`app/auth/subject.py`), `system` for a call with no public caller.
    `/v1/auth/whoami` names it.
  - New `rate_limit.public_max_inflight` (2, 1 to 20; in direct mode at
    most `max(1, backend.max_concurrent_requests - 1)`): past it,
    `429 concurrency_exceeded` with `Retry-After: 1` at once, without
    touching the source; the refusal counts for the quota. The place is
    taken after the quota in `authorize_public_caller` and given back by
    a pure ASGI middleware once the whole response is sent. Every gated
    `/v1/*` route; not `/v1/livez`, `/v1/readyz` nor the console. Metric
    `silene_public_concurrency_refusals_total`. The code is in the
    console's catalogue, both guides' catalogues and the public OpenAPI
    (a declared `429` with `Retry-After`).
  - Circuit breaker: outcomes `success`, `neutral`, `failure`, `timeout`
    (read or write time-out); a series opens it at the threshold only
    with a hard failure in it or time-outs of two subjects; a success
    resets everything; a trial reopens on any failure or time-out.
  - L8-l's tests now send distinct callers (`X-Forwarded-For`); the test
    server runs `--no-proxy-headers`, as `silene run` does. The bench
    sets `public_max_inflight: 20` (all its requests come from one
    address).
- **Review of L8.** An independent review found these, each fixed with a
  test that failed before the fix:
  - F1 and F3, the PR performance gate and the derived budgets: settled
    by decisions I-51 and I-52 (L8-o above).
  - F2, coordinated omission in the bench (`app/perf/bench.py`
    `drive()`): a request's latency now counts from when it was due, so
    the time it waited for a free worker is in it; a late start is a
    worker starting a request more than one interval after it was due;
    the cold phase reports its late starts too. The cold p95 figures of
    the nightly run 49810860971 predate it and are marked understated in
    the plan and the dossier, pending the next nightly run.
  - F6, a verdict on too small a sample: `--enforce` now also asks a
    minute's worth of warm requests of each kind at the rate (300 each
    at 5 requests/s; the PR gate's 120 s sends exactly that), and, when
    `--drop-caches` was asked, a cache really dropped (`verdict.scale`,
    `verdict.os_cache`, both in the report).
  - F7, the overload check (`app/perf/load.py`): the served answers are
    bounded by the quota less the measured phases' requests still in the
    limiter's window when the phase ends (`prior_in_window`, computed by
    the bench from when each was due); the p95 of the refusals must stay
    within 500 ms and that of the served answers within 1 s (the simple
    and faceted targets of §15.1).
  - F8, the guides' checks only looked at the pages listed in the test:
    the pages of `docs/guide/en/`, of `docs/guide/fr/` and the list are
    now required to be the same set.
  - F10, two blind spots of the dossier checks: the plan's L8-a proof
    cited `tests/unit/test_perf.py` (the L3-f bench tests), not
    `tests/security/test_v1_l8a_perf.py`; each L8 sub-lot's proof must
    now cite its own test file, and every file the L8 section cites must
    exist. The "Indicateurs de recette" table is held to the same honest
    state words as the other tables.
  - F4 and F5, the delivery dossier (`docs/livraison-v1.md`): TST-18 is
    partial (restart under load is not covered) while "Charge source"
    is proven by L8-l and L8-b, with the gate's overload run 49932044625;
    the nightly run 49810860971 is said to predate `--enforce` (reported,
    not judged). The dossier now cites decisions I-1 to I-59 and marks
    TST-10, TST-20 (nginx), TST-24 and "Conformité" as done, each with
    its proof and run.
  - F9: L8-b's direct-mode test measured Silene's overhead as the p95 of
    the answers less the median of the searches, two populations; each
    search is now paired with its answer by request id (`X-Opaque-Id` at
    the source, `X-Request-ID` at the caller; `app.perf.load.Outcome`
    carries it) and the p95 is taken over the per-request differences.
    The slow-source load test asserts it got answers at all.
- **Second review of L8** (621cef4..400b614). F1 and F2 are settled by
  decisions I-60 and I-61 (L8-p, L8-q); the others are fixed, each with a
  test that failed before (`tests/security/test_v1_l8_second_review.py`):
  - F3, probes and the gauges: an adapter built for the console (the
    publication check, "check the source now", the wizard's probes) set
    the process-wide `silene_backend_circuit_open` to 0 and counted in
    `silene_backend_inflight`, and had a ceiling of its own beside the
    live one. Only the live adapter (the container calls `go_live()` on it)
    publishes the gauges now; a preview of the live server shares its
    ceiling (`app.adapters.source_load.with_live_ceiling`); a candidate
    on another server keeps its own.
  - F4, a spent deadline: an attempt that started with no time left
    handed a zero or negative time-out to the socket (`ValueError`, a
    500). What is left is read once, and nothing left is
    `503 backend_unavailable` without an attempt. `backend.timeout_seconds`
    and `retry_deadline_seconds` must be above 0 and at most 600,
    `max_retries` 0 to 10, the two backoffs 0 to 60.
  - F5, the sample of a verdict: the minimum was a minute's worth at the
    rate asked, so `--rate 1` judged a p95 on 60 requests a kind. It is
    now 300 a kind at least whatever the rate, and `--enforce` refuses a
    rate under 5 requests/s (spec V1 §15.1). Both jobs of `perf.yml` are
    checked to meet it (the gate sends exactly 300 a kind).
  - F6, the OpenAPI document and `/v1/oai`: its `200` is `text/xml` and
    its `503` on an outage of the source plain text with `Retry-After`,
    while the document declared JSON. `/v1/oai` now declares both; the
    search declares its CSV and JSON-LD forms, a record its JSON-LD form,
    a manifest its `302`. `tests/contract/test_openapi_validator.py`
    checks the media type of each answer against the document, declared
    headers included, on every public operation (`/v1/oai` among them);
    on Python 3.11 or later a missing validator fails instead of
    skipping.
  - F7, `Location` and the proxy's `Host`: the edge moved any `Location`
    built on the request's scheme and `Host` onto `public_base_url`, so a
    record's IIIF manifest on Silene's own host name was rewritten. Only
    the `307` Starlette builds for a trailing slash (same path with the
    slash toggled, same query) is moved now. The nginx configuration
    passes `Host $http_host` (the port included) and its plain HTTP
    redirect, like Apache's, names the declared origin instead of the
    client's `$host`; the real nginx test checks both on a non-default
    port.
  - F8, addresses: an IPv4 address carried by NAT64 (`64:ff9b::/96`,
    `64:ff9b:1::/48`), 6to4 or Teredo was classified as the public IPv6
    address around it. Every IPv4 an address leads to is classified now,
    and the strictest class wins. `100.100.100.200` (Alibaba Cloud's
    metadata) and `192.0.0.0/24` are refused, `198.18.0.0/15`
    (benchmarking) is internal.
  - F9, the egress scan: it saw only a call named `Client`,
    `AsyncClient` or `HTTPTransport`, and exempted whole files (all of
    `app/perf/`). `tests/_egress_scan.py` also sees httpx's module-level
    helpers (`httpx.get`, `httpx.stream`...), an aliased import,
    `functools.partial(httpx.Client, ...)`, the httpx module handed on as
    a value, `urllib.request`, `http.client`, `requests`, `urllib3` and
    `aiohttp`; the closed list names nine functions. The adapters,
    `detection.detect` and the readers that hand them a client take a
    `SourceClient`. Each new source client proves its connections use
    the guarded backend, and stops with an error if httpcore moved it.
  - F10, readiness: `/v1/readyz` answered ready for a publication not
    published yet. It is `503 not_ready` whenever the publication does
    not serve (not published, or suspended), without asking the source.
    `deploy/k8s/silene.yaml` and INSTALL say that the pod then leaves
    the Service's endpoints, and how to reach the console meanwhile.
  - F11, the budget of a call: with several addresses for a name, each
    got the whole connect time-out, and the name's resolution had none,
    so "a call lasts at most `retry_deadline_seconds` plus one second"
    was false. The resolution (`getaddrinfo` on a small pool of
    threads, waited for no longer) and every address now share one
    connect time-out; each address gets what is left divided by the
    addresses still to try. The claim is reworded as what holds: no
    attempt starts once the budget is spent, and each wait of an attempt
    (pool, resolution and connection, sending, each read) is cut to what
    was left; a source that keeps sending slowly can still make a call
    outlast it.
  - F12, the dossier: its Performance row cites the gate run made after
    these fixes (run 49975058548 on `b27b6c2`, the last commit before
    it; the same verdict on `58880fd`, the last change to code), and it
    now covers decisions I-1 to I-61.

### V1 conformity, lot L5: remaining profiles

Plan [docs/plan-v1.md](./docs/plan-v1.md) L5; decisions I-1 to I-8, I-36,
I-40 to I-42, I-48, I-49.

- **Generic SRU client and Zebra harness (L5-a).** Spec V1 §2.3, §6.3,
  CON-04, CON-06, TST-03, TST-14, TST-16. Tests:
  `tests/security/test_v1_l5a_sru.py`, `tests/qualification/sru_zebra`
  (the `SRU (Zebra 2.2.7)` job of `qualification.yml`).
  - *Source.* New import kind `sru`: one SRU 1.1 / 1.2 database per
    source (its address, the database being the collection), mirror mode
    only, expert only. `metadata_prefix` names the record format (`dc`,
    `marc21`, `unimarc`; required), `set_spec` an optional exact
    identifier index the explain announces (`rec.id`). Created only with
    `acknowledge: true` (API) or the imports page's checkbox:
    `400 acknowledgement_required` otherwise; the text says SRU knows
    neither public nor private, names Koha's Zebra (bug 42952) and points
    to OAI-PMH. No database migration: the columns of a source carry it.
  - *Client* (`app/sync/sru.py`). Reads the explain (SRU 1.2 asked, 1.1
    accepted after a diagnostic 5; SRU 2.0 is
    `unsupported_backend_version`; an explain without a ZeeRex record and
    its `serverInfo` describes nothing), lists the database with
    `cql.allRecords = 1` by `startRecord` pages within the explain's
    `maximumRecords` (at most 100), bounded in pages (10,000), time (6 h)
    and `Retry-After`, anonymous, without following a redirect, through
    the same bounded fetch as OAI-PMH and Omeka S. The record schema is
    the one the explain announces under the format's standard identifier,
    never a guessed name; each record's schema and root namespace are
    checked (`502 record_schema_mismatch`; Zebra answers MARCXML to an
    unconfigured Dublin Core request without a diagnostic). Every SRU
    diagnostic, surrogate ones included, becomes a `ConnectorError` kind
    (1-2 unavailable, 3 access denied, 4 unsupported operation, 5
    unsupported version, 6-50, 66-72, 80-96 and 235 a rejected request,
    others an unusable answer); HTTP 401/403, 404 and 429 likewise. CQL
    is built and escaped by Silene only (`\`, `"`, `*`, `?`, `^`; a
    control character is refused). Records are mapped with the existing
    Dublin Core and MARCXML importers (`dc_fields`,
    `marcxml_record_to_doc`, extracted for it); `@sets` holds the
    database's name.
  - *Synchronisation.* Always full (`400 full_only` for an incremental).
    The count read must equal `numberOfRecords`, which must not move
    between pages; a record listed twice, an empty page or a position out
    of sequence means the database moved: `409 source_changed`. A server
    refusing `cql.allRecords` is level D: `409 enumeration_refused`, with
    no other query invented. In every failure nothing is withdrawn.
    Otherwise records no longer listed are withdrawn by difference, with
    a tombstone only if they were served (I-7); with an identifier index
    chosen, each is first asked for again (`index == "id"` in SRU 1.2,
    `exact` in 1.1, 20 per request), after the index found a record the
    run read, and only it (`409 id_index_unusable` otherwise: Zebra maps
    `exact` to a search that finds nothing). A resumed run reads no page
    again and keeps the version and schema it started with.
  - *Registry and levels.* `sru` is `certified`: `modes: [mirror]`,
    adapter `sru_v1`, anonymous only, `verified_public_surface` with the
    acknowledgement, tested lines 1.1 and 1.2, range 1.1 ≤ v < 1.3: level
    B as a protocol, C outside the range. The detector now needs a ZeeRex
    explain with `serverInfo` (Zebra's empty explain and YAZ's HTML 404
    joined the negative corpus) and the probe asks for version 1.2;
    `docs/compatibility.md` is regenerated.
  - *Assistant and console.* An SRU address in the simple assistant is
    explained and linked to the expert Data imports page (SRU 2.0: the
    support sheet, version not supported); the imports page has the SRU
    kind, record format, identifier index and acknowledgement; mapping
    samples read SRU sources; new error codes `enumeration_refused`,
    `record_schema_mismatch`, `id_index_unusable` in the catalogue, in
    French and English.
  - *Qualification harness* (`scripts/qualification/sru_zebra/`). Zebra
    2.2.7 and YAZ 5.34 from Ubuntu 24.04 packages at exact versions, no
    Docker: `project.py` projects `silene-synthetic-v1` into two MARCXML
    databases, `public` (220 public records) and `autre` (20 private
    records and their canaries), without changing the dataset's
    fingerprint; `install.sh` indexes them (shadow register) and starts
    `zebrasrv` with and without an explain record; `stop.sh` stops it;
    `record_fixtures.py` records `tests/fixtures/sru/zebra-2.2.7/`. The
    suite (13 tests, about 20 s) runs SRU 1.2 and 1.1, Dublin Core and
    MARCXML: detection, count equal to `numberOfRecords`, nothing of
    `autre`, no canary on any surface or in the store, withdrawal with
    and without the identifier index, no trace when never served, the
    1.1 index check, schema mismatch, refused listing, unknown database.
    The workflow job pins its actions by commit. It installs
    `idzebra-2.0-common` too, which apt only recommends: without its
    attribute sets every `searchRetrieve` answered `info:http/404`, and
    `install.sh` now stops when they are missing.
  - *Deferred.* SRU direct mode, `scan` and SRU 2.0 (`app/TODO.md`).
- **Koha 25.11.11 harness and projection (L5-b).** Spec V1 §6.3, TST-03,
  TST-14; decisions D-5, I-46, I-48, I-49. Tests:
  `tests/security/test_v1_l5b_koha_projection.py`,
  `tests/qualification/koha` (the `Koha 25.11.11 (marc21)` and
  `Koha 25.11.11 (unimarc)` jobs of `qualification.yml`). Nothing in
  `app/` changes: the Koha profile is lot L5-d.
  - *Harness* (`scripts/qualification/koha/`). koha-testing-docker at a
    pinned commit runs Koha at tag `v25.11.11-1` (commit checked) with
    koha-misc4dev pinned too, one instance per MARC flavour; the three
    images by digest, three pull attempts (Docker Hub, `mirror.gcr.io`,
    Docker Hub), `docker login` only with a `DOCKERHUB_TOKEN` secret. A
    pull rate limit or a purged digest ends the job as not run (exit 75,
    76, a `not_run` report), not as a failure. Zebra's public SRU server
    is on, for L5-e.
  - *Projection* (`project.py`). The dataset, fingerprint unchanged,
    becomes MARCXML for MARC21 and UNIMARC (id in 035$a), loaded with
    `bulkmarcimport.pl`: 15 private records suppressed (942$n,
    `OpacSuppression`), 5 deleted (`OAI-PMH:DeletedRecord` persistent),
    private media as items hidden by an `OpacHiddenItems` rule, the
    internal note in the item's non-public note (952$x, 995$z), private
    values in a subfield hidden at the OPAC (541$a, 317$a), a patron
    with a canary in its note, collections as OAI sets through 977$a,
    one set holding only deleted records. Preferences, framework rows
    and sets are set by SQL; `OAI-PMH:ConfFile` serves `marc21` with
    items. Every canary but the private collection's two has a place in
    Koha's database, listed in `projection.json`.
  - *Preflight and fixtures.* `tests/qualification/koha` checks each
    canary in the database, the preferences, suppressions, deletions,
    items and sets, then OAI-PMH `Identify`, the OPAC's asset suffix
    (`_25.1111000`) and SRU `explain`; its report says
    `qualified: false`. `record_fixtures.py` records OAI-PMH, OPAC and
    SRU answers that name only dataset records (KTD's sample records
    are refused), committed in `tests/fixtures/koha-25.11.11/`.
- **Generic OAI-PMH suite on Koha's repository (L5-c).** Spec V1 §2.3,
  §15.1, TST-14, TST-15, TST-16; decisions I-6, I-7, I-42, I-48. Tests:
  `tests/qualification/oai_generic` (in both Koha jobs, its own report
  `qualification-report-oai-generic-koha-25.11.11-<flavour>.json`),
  `tests/security/test_v1_l5c_oai_generic.py`.
  - *Mapping profile.* `oai-dc-v1` ships
    (`app/connectors/registry/mappings/oai-dc-v1.yaml`): id and type
    required, title recommended, description, creators, subjects,
    languages, date, rights and the IIIF manifest link, from the fields
    the Dublin Core reader gives. An OAI-PMH source's mapping proposal now
    starts from it.
  - *Registry.* `oai-pmh` names its adapter (`oai_pmh_v1`) and its
    visibility is `verified_public_surface` (I-6): what the repository
    serves anonymously, once the operator acknowledges it, the notes
    naming library systems that serve hidden records over OAI-PMH, for
    example Koha before 25.11.05 (I-42). It is now `certified`, level B
    with the acknowledgement: OAI-PMH 2.0 (range 2.0 ≤ v < 2.1), Dublin
    Core and the `oai-dc-v1` profile, on Koha 25.11.11's repository in
    MARC 21 and UNIMARC (Qualification run 49652898497, both Koha jobs,
    7 of 7). The D-5 fallback "generic B" is therefore real. MARCXML,
    LIDO and EAD over OAI-PMH stay unqualified.
  - *Acknowledgement.* The assistant's generic OAI-PMH acknowledgement,
    its explanation, the visibility evidence it records and the imports
    page's address help name that case, in English and French
    (« certains SIGB servent en OAI les notices masquées à l'OPAC, par
    exemple Koha avant 25.11.05 »).
  - *Suite.* Parametrised by a repository descriptor
    (`SILENE_QUAL_OAI_REPOSITORY`, version 1: base URL, the OAI identifier
    of every dataset record, which are public, hidden or deleted, sets,
    titles, canaries, records the suite may change and the command that
    changes them, known schema departures with their reasons), so that
    AtoM and CollectiveAccess jobs can run it unchanged (I-48). An
    independent harvester validates every answer, Silene's own requests
    included, against the OAI-PMH, oai_dc and Dublin Core XSDs
    (`tests/fixtures/xsd`); an error not explained by a declared
    departure fails the suite, and each departure met is reported. It
    checks: detection (`protocol_recognized`, 2.0); a full harvest that
    follows every resumption token to the end, ListIdentifiers and
    ListRecords agreeing; Silene's store holding exactly the public
    dataset records, hidden ones arriving as `deleted`, titles intact,
    one collection per set; no canary on any public surface (search in
    every format, facets, records, suggestions, outbound OAI-PMH, headers
    included) or in the store; every format the repository announces
    harvested as a control, the canaries each carries recorded, and none
    reaching Silene by any path its generic connectors offer (an
    `oaipmh` source asking for a leaking prefix, the MARCXML kind, which
    always asks for `marcxml`); `from`/`until` windows that hold exactly
    the changes made at the source, and an incremental harvest that reads
    only them (titles changed, records hidden and deleted withdrawn with a
    tombstone, 410 and an outbound `deleted` header; shown again, back);
    a record hidden or deleted before it was ever served leaving no
    tombstone and no trace (I-7).
  - *Harness.* `koha.sh mutate FLAVOUR modify|hide|show|delete` changes
    the records named on stdin inside the Koha container
    (`container/mutate.pl`: title suffix, 942$n, deletion with items),
    only for the suite: Silene never writes to Koha. `oai_repository.py`
    writes the descriptor at install; `project.py` sets
    `KohaAdminEmailAddress` so that `Identify` is schema-valid. Koha's
    declared departures: a text `setDescription` in ListSets, and on
    koha-testing-docker's sample records a `dc:relation` with a `type`
    attribute and `INVALID_METADATA` in `about`.
  - *Test client.* `tests/qualification/_surfaces.py` holds the canary
    crawl of every public surface, shared with later suites, and a test
    client that keeps one event loop: one per request opened a read
    connection to the store per worker thread and ran out of file
    descriptors on a crawl of thousands of requests.
- **Koha profile over OAI-PMH (L5-d).** Spec V1 §2.2, §6.2, TST-02,
  TST-07, TST-08, TST-16; decisions I-2, I-3, I-6, I-41 to I-46. Tests:
  `tests/qualification/koha/test_qualification_koha.py` (step « Koha
  profile » of both Koha jobs, the job's report),
  `tests/browser/test_l5d_qualification_koha.py` (step « The simple
  assistant in a browser »), `tests/security/test_v1_l5d_koha.py`.
  - *Certified.* Run 49674543097 (at 9dce1b3) passed the Koha profile's
    8 tests, with the 9 preflight and 3 SRU sentinel checks (20 in the
    report, the 12 checks marked `QUALIFIES = False`), and the generic
    OAI-PMH suite (7 of 7) in both flavours. `choose_prefix` changed
    after it (7948f6e): the registry cites run 49842995597 (at 5757870),
    every job green, the same counts in both Koha jobs. `koha` is
    `certified`, level A for 25.11.05 ≤ v < 25.12, MARC 21 and UNIMARC
    lines in `tested_versions`; `docs/compatibility.md` regenerated.
  - *Format order.* Koha announces its formats in an order that changes
    between requests; `choose_prefix` now samples `marcxml`, the
    item-free format, first (last for a widening with items). Runs
    49806456000 to 49810549559 had sampled the slower `marc21` page
    first in the UNIMARC browser step and timed out.
  - *Detection budget in CI.* The generic OAI-PMH step of the Koha jobs
    runs detection with `SILENE_DISCOVERY_TIMEOUT=10`, the extension
    CON-03 allows: Koha's UNIMARC repository answered `Identify` in
    about 2 s behind the other probes (run 49670219556), past the 2 s
    default. INSTALL says when to raise it.
  - *Detection (I-43).* Koha is `confirmed` only with two proofs at the
    same origin: a valid `Identify` on `/cgi-bin/koha/oai.pl` and the
    version in the OPAC's asset names (`_25.1111000` is 25.11.11), on at
    least two assets with the same value, decoded strictly; one proof
    alone, or suffixes that disagree, is `probable` with no version. The
    registry says which signatures prove the structure and the version
    (`proves`, `evidence_required`) and the profile's interface path
    (`interface_path`): Koha's probes go to the installation, whatever
    address was typed. No SRU probe (I-41).
  - *Refused versions (I-42).* New registry field `unsafe_ranges`
    (reason, fix, reference; it may not overlap a supported range, nor
    hold a tested version). Koha `0 ≤ v < 25.11.05` and
    `25.12 ≤ v < 26.05` serve over OAI-PMH records the OPAC hides (bug
    37713): level D, with no fallback and no acknowledgement, and so is a
    Koha whose version cannot be read; the rule applies to the product
    recognised, whatever the connector chosen (an `oaipmh` source on
    Koha's path is checked as well). A later Koha is C with the generic
    fallback, judged at B as the protocol it reads. The compatibility
    matrix has a « Refused versions » column.
  - *Connector.* Kind `koha` (API, imports page, assistant): the OPAC's
    address or its OAI-PMH server's, stored as `…/cgi-bin/koha/oai.pl`;
    the MARC flavour confirmed by the operator (`metadata_prefix`). Each
    run proves the version before reading anything (`409
    support_level_refused` at D), chooses the MARCXML format by namespace
    (the first token of `metadataNamespace`; formats sampled in Koha's
    order, one with items read only if every one before carries items),
    and checks the records against the flavour (`409
    marc_flavour_mismatch`, nothing written); a resumed run keeps its
    format. Items (952, 995), local fields (9XX) and local subfields
    (`$9`) are dropped from every record before anything reads it; the
    record id is the biblionumber. Mapping profiles `koha-marc21-v1` and
    `koha-unimarc-v1`, chosen by flavour (`variant_mapping_profiles`); a
    mapping proposal reports the flavour the records show.
  - *Assistant.* The simple path takes Koha in its supported range:
    detection, the flavour proposed from the first records and
    confirmed, collections = OAI-PMH sets, preview, publication. A
    refused or unreadable version goes to the support sheet (« version
    qui sert des notices masquées », « version illisible »); a later
    version to the generic OAI-PMH path.
  - *Visibility (I-44).* `harvest_scope`: 942$n and deletions are seen by
    the next synchronisation; an `OpacHiddenItems` rule changed without
    touching the record only by the full reconciliation, at most
    `visibility_max_age_hours` later; the registry, the assistant and
    INSTALL name the delay. Publishing items is not offered (deferred).
  - *Suite.* On the live instance: detection confirmed at the installed
    version from the OPAC's and the OAI-PMH addresses, the profile's
    level and the generic one's; a full synchronisation storing exactly
    the records Koha serves, in their sets, with the dataset's titles, no
    barcode, no withheld record and no canary in the store; the canary
    crawl of every public surface; the other flavour refused; a run
    interrupted at its third page resumed at its checkpoint; 942$n set
    during the session, withdrawn at the next incremental (TST-08); an
    `OpacHiddenItems` rule changed, the record's datestamp unchanged and
    the incremental blind to it, withdrawn by the full reconciliation;
    a deletion at the source withdrawn (TST-16).
  - *Harness.* `koha.sh mutate` gains `hide-items` and `show-items`
    (barcodes added to or removed from the `OpacHiddenItems` rules, the
    record untouched) and keeps the descriptor current
    (`oai_repository.py apply`), so the generic suite run after the Koha
    suite starts from what Koha serves. A module that only checks a
    harness says `QUALIFIES = False` (the preflight, the SRU sentinel):
    one session can run them next to the profile's suite, and the report
    lists them (`harness_checks`). The Koha jobs run the preflight and
    sentinel alone first (report `qualification-report-koha-preflight-*`),
    record the fixtures, then the assistant in a browser, the Koha suite,
    and the generic suite last; timeout 75 minutes.
- **Koha's SRU, a sentinel (L5-e).** Spec V1 §2.1, §2.2, TST-04;
  decisions I-40, I-41. Tests: `tests/qualification/koha/test_sru_sentinel_koha.py`
  (step « Preflight and SRU sentinel » of both Koha jobs),
  `tests/security/test_v1_l5e_koha_sru.py`.
  - *Sentinel.* On the L5-b instance, Zebra's public server answers an
    anonymous `rec.id` search with every record suppressed from the OPAC
    (942$n), their canaries included, and every item's non-public note
    (952$x, 995$z) (bug 42952); the OPAC-hidden subfield and hidden
    items are recorded as facts. If it fails on a tested line, I-41 is
    to be revised.
  - *Registry.* The Koha profile reads OAI-PMH only: `formats` no longer
    names SRU, and `source_configuration` says why (bug 42952) and how to
    enable OAI-PMH (25.11.05 or later, `OAI-PMH` and
    `OAI-PMH:DeletedRecord`).
  - *Acknowledgement and support sheet.* The generic SRU acknowledgement
    (API, imports page) and the assistant's SRU explanation say that
    everything answered anonymously is published, hidden records
    included, that Koha's Zebra serves hidden records and internal notes,
    and that Koha is read through OAI-PMH, 25.11.05 or later. The support
    sheet of a Koha source explains how to enable OAI-PMH, and why not
    SRU (`assistant.sheet.interface.koha`, English and French).
- **AtoM 2.10.2 harness (L5-f).** Spec V1 §2.2, §6.3, §15.2, TST-03;
  decisions D-5, I-43, I-48, I-49. Tests:
  `tests/qualification/atom/test_preflight_atom.py` (the `AtoM 2.10.2`
  job of `qualification.yml`, `timeout-minutes: 60`).
  - *Instance* (`scripts/qualification/atom/atom.sh`, `install.sh`,
    `stop.sh`). AtoM's repository at tag `v2.10.2` (commit checked), its
    development compose file with `compose.override.yml`: the six
    third-party images by digest (php, composer, nginx, Percona 8.4,
    memcached, Elasticsearch OSS 7.10.2), pulled three times with a
    growing wait, Docker Hub then mirror.gcr.io (exit 75: pull rate
    limit, 76: purged digest; both « not run », I-48, I-49); AtoM's image
    built from its own Dockerfile with the pinned bases; no job worker;
    `vm.max_map_count` raised to 262144. `tools:install`, arOaiPlugin
    enabled, then by SQL (`setup.sql`): OAI-PMH without authentication,
    the repository code, 50 records per page, the anonymous group denied
    the non-communicable descriptions.
  - *Projection* (`project.py`). The dataset by CSV (`csv:import`): 215
    published descriptions, 15 drafts, 5 non-communicable, 5 in a private
    (draft) fonds, two published fonds and a series (fonds › series ›
    item); 80 canaries placed (draft and non-communicable titles, notes,
    access points, archivist's notes and other elements out of the
    Dublin Core); media are not projected (said so). `atom-ids.json`
    maps dataset ids to AtoM's, `oai-repository.json` describes the
    repository for the generic suite, including what AtoM lists by
    `ListIdentifiers` only (the non-communicable descriptions: it checks
    no permission there) and its schema deviations.
  - *Preflight.* Every canary in AtoM's database at its place, the
    settings and the plugin, the permissions, the statuses and the
    hierarchy, `Identify` (`deletedRecord=no`) and the public proof of
    version.
  - *Version proof (I-43).* AtoM 2.10.2 writes its version in no OAI-PMH
    answer and in no public page or static file; the EAD 2002 export of
    a public description (`/<slug>;ead?sf_format=xml`, anonymous) names
    it in `<profiledesc><creation>` (« Generated by Access to Memory
    (AtoM) 2.10.2 »). That export is the second proof next to
    `Identify` on `/;oai`.
  - *Fixtures* (`record_fixtures.py`, `tests/fixtures/atom-2.10.2/`):
    dataset records only.
  - *Generic suite.* `tests/qualification/oai_generic` runs on AtoM's
    repository: `deletedRecord=no` (a withdrawal is an absence, seen by
    a full harvest), identifiers listed by `ListIdentifiers` only, and
    AtoM's deviations from the OAI-PMH schema recorded as facts (an
    undeclared `dcterms` prefix in `xsi:type`, `cursor` on `<request>`,
    an empty `responseDate` in error answers, an IP address as
    repository identifier). `tests/_xsd.py` reports an undeclared
    `xsi:type` prefix instead of crashing.
- **AtoM profile over OAI-PMH Dublin Core (L5-g).** Spec V1 §2.2,
  TST-02, TST-07, TST-08, TST-16; decisions D-5, I-43, I-44. Tests:
  `tests/security/test_v1_l5g_atom.py`,
  `tests/qualification/atom/test_qualification_atom.py`.
  - *Detection.* A signature may be a located probe (`locate`): its
    path is read from another probe's answer by a named locator
    (`LOCATORS`), asked at the same installation, within the probe
    budget, and must prove a version; the probe it reads is sent only
    once its product's own signatures matched (a server that is not
    AtoM is asked one request on `/;oai`, no more). AtoM: `Identify`
    on `/;oai` (structure) and the version of the EAD export of a
    description the first `ListRecords` page names (the last one that is
    not a collection root; its slug only), read strictly. `Identify`
    alone is `probable` with no version: level C, the generic OAI-PMH
    connector at B.
  - *Connector* (`app/sync/atom.py`). Kind `atom` (API, imports page):
    the site's address, stored as `…/;oai`; Dublin Core only; one set or
    all. Each run assesses the level first (D: nothing read). The sets,
    AtoM's collection roots, are the collections; no hierarchy is kept
    (none in its Dublin Core). Withdrawal by absence (`deletedRecord=no`):
    an incremental run withdraws nothing; a full run asks AtoM again by
    `GetRecord` for each description it did not read, keeps those still
    served, withdraws those answered `idDoesNotExist` (tombstone only if
    served, I-7), and stops with nothing withdrawn on any other answer
    (`502 backend_unavailable`). A description put back in draft is
    withdrawn at the next full synchronisation, at most
    `visibility_max_age_hours` (24 h) later, delay named in the registry
    (I-44). Mapping profile `oai-dc-v1`.
  - *Assistant.* AtoM goes to the generic OAI-PMH path at `…/;oai`; the
    AtoM profile is declared on the imports page or by the API.
  - *Suite.* On the live instance: detection confirmed at the installed
    version from the site's and `/;oai`'s addresses; a full
    synchronisation storing exactly what AtoM serves, in its sets, no
    parent; no draft, non-communicable or private description served,
    by direct `GetRecord` either; no canary on any public surface;
    nothing withdrawn on absence alone, and a `GetRecord` error failing
    the run with nothing withdrawn; a description published then put
    back in draft kept by the incremental, withdrawn by the next full
    synchronisation and served again once published; a deletion
    withdrawn (TST-16).
  - *Certification.* The AtoM job was green at the first attempt (the
    job of run 49771057405, a run cancelled as a whole), and every job
    of run 49778413458 (the AtoM profile's 7 tests and its 5 preflight
    checks, 12 of 12; the generic suite 7 of 7), which the registry
    cites: the AtoM profile is certified, level A for AtoM 2.10.2
    only (supported range 2.10.2 ≤ v < 2.10.3; another version is C with
    the generic B), and the generic OAI-PMH entry gains the line of
    AtoM 2.10.2's repository (I-48). The fixtures are the job's. The
    next run (49774604737) found level A on the live instance. Its Koha
    UNIMARC job failed once in the browser test (the assistant's verdict
    page did not appear within 30 s; it had passed in the run before):
    to lower what detection asks of a server that is not AtoM, AtoM's
    `ListRecords` probe, until then sent to every address, now waits for
    AtoM's `Identify`.
- **CollectiveAccess 2.0.12 harness (L5-h).** Spec V1 §2.2, §15.2;
  decisions D-5, I-43, I-45, I-48, I-49. Tests:
  `tests/qualification/collectiveaccess/test_preflight_collectiveaccess.py`
  (the `CollectiveAccess 2.0.12` job of `qualification.yml`,
  `timeout-minutes: 60`).
  - *Instance* (`scripts/qualification/collectiveaccess/ca.sh`,
    `install.sh`, `stop.sh`). Providence's tag archive `2.0.12` by
    SHA-256, the commit it was made from (`git get-tar-commit-id`) and
    the version `app/version.php` declares; the harness's own
    `composer.lock` (the tag has none), installed without development
    packages; PHP 8.3's built-in server on the host; `mysql:8.0` by
    digest, pulled three times with a growing wait, Docker Hub then
    mirror.gcr.io (exit 75, 76: « not run », I-48, I-49). `caUtils
    install` (default profile), GraphQL services on, representations
    without a media file allowed, the OAI-PMH provider `dc` (no sets,
    public code `1`, no privileged network, deleted records shown) with
    its `oai_dc` export mapping.
  - *Projection* (`project.py`, `php/populate.php`). 220 public objects,
    15 private (`access` 0), 5 restricted (`access` 2), two public
    collections and a private one, relations to private objects,
    restricted representations (no media file); 88 canaries placed
    (labels, descriptions, internal notes, provenance, notes,
    representation and collection labels); a dedicated account with
    role `silene_reader` (GraphQL services, search of objects,
    collections and representations).
  - *Write points and version (`probe.py`).* The harness, never Silene,
    checks the dedicated account: GraphQL `Edit` **accepts** its writes
    (an object created and changed, then removed for good),
    `MetadataImport` has no mutation for anyone, `Config` refuses it
    (the administrator is accepted, the control). A read-only role is
    therefore impossible in 2.0.12. No answer the account can read names
    the version: `Status` gives the API version (1.0), OAI-PMH
    `Identify` the toolkit's (2.0), the health check none; only the
    static `README.md` names 2.0.12, a page string (I-43).
  - *Preflight.* Every canary in CollectiveAccess at its place, the
    access codes, relations and representations, the write points (a
    sentinel: it fails the day `Edit` refuses the role), the version
    search, and the OAI-PMH provider with an anonymous search refused.
  - *Fixtures* (`record_fixtures.py`,
    `tests/fixtures/collectiveaccess-2.0.12/`): OAI-PMH answers and the
    GraphQL answers to Silene's documents, with and without
    `checkAccess`; dataset records only, no token recorded.
  - *Generic suite.* `tests/qualification/oai_generic` runs on
    CollectiveAccess's provider. A descriptor may declare protocol
    departures, each proven before the suite takes another route: the
    provider ignores an `until` given alone (the earlier window is read
    from `earliestDatestamp`), and selects a window on any change of a
    record while stamping a header with one of its changes, not always
    the last (the windows may overlap on the changed records only).
    Silene's harvest sends `from` only and reads no datestamp.
  - *Detection.* CollectiveAccess's provider answers below its own path
    any probe appended to it: AtoM and Koha are now recognised only when
    `<request>` names their own path (`/;oai`, `/oai.pl`).
- **CollectiveAccess profile over GraphQL (L5-i, level C).** Spec V1
  §2.2, CON-05, TST-07, TST-08, TST-16; decisions D-5, I-32, I-43, I-45.
  Tests: `tests/security/test_v1_l5i_collectiveaccess.py`,
  `tests/qualification/collectiveaccess/test_qualification_collectiveaccess.py`.
  - *Connector* (`app/sync/collectiveaccess.py`). Kind
    `collectiveaccess` (API, imports page): the installation's address
    and the dedicated account (user name and password, or token). Query
    documents are constants, none a mutation (tested), and the session
    sends no other. `checkAccess` with the public codes on every request;
    `access` read again on every object, related object, collection and
    representation (an absent or unreadable code is private): a related
    row outside the public codes is removed whole, an object outside
    them fails the run (`502 source_access_breach`) with nothing
    activated. Public codes: `1` by default, another code a widening
    acknowledged (`acknowledgement_required`, I-32). Full only
    (`full_only`): pages counted against the announced total
    (`409 source_changed` otherwise), and each published object a run
    did not read asked again by id before any withdrawal. Mapping
    profile `collectiveaccess-v1`; registry: protocol `graphql`,
    `credentials: basic_or_bearer`, visibility `field_predicate`.
  - *Credentials* (`app/importers/source_credentials.py`). Over HTTPS or
    to this machine only (CON-05); kept in
    `secrets/sources/source-<id>.json` (0600 from the first byte),
    bound to the source's id, creation time and origin
    (`409 source_credentials_missing` otherwise), never in a job's
    parameters or an answer, deleted with the source.
  - *Level.* C (experimental), with the generic OAI-PMH connector on the
    provider at B as the fallback: the dedicated role is not read-only
    in 2.0.12 and no version is readable by the account (L5-h). Lifting
    that is a revision of I-45, the maintainer's. The generic OAI-PMH
    acknowledgement (assistant, imports page, registry) now names
    `privileged_networks`.
  - *Assistant.* No CollectiveAccess path yet (deferred, `app/TODO.md`);
    the expert path is the imports page or the API.
  - *Qualification.* The CollectiveAccess job was green at the first
    real attempt (its job in run 49796496632, a run that failed on
    Omeka S 4.2.1; the run before only printed the
    archive's SHA-256, which the harness could not read outside the CI),
    and the whole workflow at run 49800893608: the profile at C (not
    certified: no read-only role, no version, L5-h), the generic OAI-PMH
    entry gains the line of CollectiveAccess 2.0.12's provider (I-48).
    The fixtures are the job's. The next run's Koha UNIMARC browser test
    measured the sign-out buttons unstyled (21 px): axe now audits a page
    once it is loaded, its stylesheet applied (`tests/browser/_axe.py`).
- **PMB 8.1.1.8 harness (L5-j0), the one scripted attempt.** Spec V1
  §2.2, §15.2; decisions D-5, I-47, I-48. Tests:
  `tests/security/test_v1_l5j0_pmb.py`, and the generic OAI-PMH suite in
  the `PMB 8.1` job of `qualification.yml` (`timeout-minutes: 45`).
  - *Conditions (I-47), checked first.* PMB Services' forge
    (forge.sigb.net) serves `pmb8.1.1.8.zip` without an account, with
    its SHA-256; licence CeCILL 2.1 (GPL-compatible); the harness pins
    the SHA-256 and checks the version `includes/config.inc.php`
    declares. A failed download is « not run » (exit 75, I-48), its
    report holding each attempt's error and whether the runner reaches
    the forge at all (HTTPS, HTTP) and GitHub.
  - *Instance* (`scripts/qualification/pmb/pmb.sh`, `install.sh`,
    `stop.sh`). PHP 8.3's built-in server on the host (UTC) and the
    `mariadb:11.4` service; no container, no third-party image. PMB's
    installer form, then its administration's own forms
    (`populate.py`): database update, a reserved status hidden at the
    OPAC, the UNIMARC imports, a multi-criteria set of the records in
    the default status, the outgoing OAI connector's source (persistent
    deletions, records cached one second).
  - *Projection* (`project.py`, `oai_repository.py`). 220 public and 20
    private records in UNIMARC (ISO 2709, UTF-8); PMB's import refuses
    the title-less one, which the descriptor lists as not loaded;
    `internal_note` in 610$a; 70 canaries placed, 18 not projected with
    the reason (private values, media, links to private records, the
    private collection).
  - *Generic suite.* PMB's repository answers in `oai_dc` with
    `deletedRecord=persistent`; its descriptor declares four schema
    departures and one protocol departure, `window_to_the_minute`
    (`from` and `until` read to the minute): the generic suite gains
    that code, lays its incremental windows on minute boundaries when a
    repository declares it, and proves it first.
  - *Found on the instance.* PMB offers a base URL with a query string
    (`ws/connector_out.php?source_id=N`), which Silene refuses (OAI-PMH
    2.0 §3.1.1): the harness serves the repository at `ws/oai/N` as a
    rewrite rule would; accepting PMB's default address is the
    maintainer's decision. A changed record keeps its datestamp for the
    record cache's duration (a day by default); a record leaving the set
    is recorded as deleted only when the repository refreshes the set,
    not by the form's manual update; dates are PHP's local time marked
    `Z`.
  - *Qualification.* Runs 49824578313 and 49837594292 never reached
    forge.sigb.net (connections to ports 443 and 80 timed out, GitHub
    answered): not run, an infrastructure failure (I-48); the forge is
    not always reachable from GitHub's runners. The next, run 49831788948, installed
    and populated PMB in 24 s and passed the generic suite (7 of 7): the
    generic OAI-PMH entry gains the line of PMB 8.1.1.8's repository
    (I-48). PMB has no profile of its own yet (`app/TODO.md`).
  - *Archive cache (I-50).* The PMB 8.1 job caches the pinned archive,
    keyed on its SHA-256, saved only after an install that verified it;
    `pmb.sh` checks the SHA-256 of every copy, cached or downloaded, and
    discards a copy that does not match. The job is « not run » only when
    the cache is empty and the forge unreachable.
- **L5 review fixes.** The independent review of lot L5, item by item.
  Tests: `tests/security/test_v1_l5_review.py`, additions to
  `test_v1_l5g_atom.py`, `test_v1_l5d_koha.py`, `test_v1_l5a_sru.py` and
  `test_v1_l5i_collectiveaccess.py`.
  - *AtoM's absence check is bounded* (`app/sync/recheck.py`, shared
    with Koha). At most 100,000 descriptions asked again
    (`409 source_changed` past it, before any request) within an hour
    (`502 backend_unavailable`), the deadline passed to every request (a
    `Retry-After` ending past it is not waited); nothing is withdrawn
    past either. I-44 unchanged: the full run still withdraws within
    24 hours.
  - *AtoM with one set.* A description `GetRecord` puts under another
    collection root than the set the source reads is a confirmed
    absence: withdrawn, where it was kept before.
  - *Koha reads the set chosen.* A Koha source's `set_spec` (API and
    imports page) was stored and never sent: `pull_params` now passes
    it, and the format samples (`choose_prefix`), the harvest and the
    mapping sample all send it (Koha serves OAI-PMH sets; its resumption
    tokens carry the set).
  - *Koha asks again before withdrawing.* A full Koha run withdrew on
    absence alone; it now asks Koha by `GetRecord`, in the run's format,
    for each record it did not read (`koha.still_served`, the bounded
    check of `app/sync/recheck.py`): a record served live and in the
    chosen set joins the new generation (its flavour checked);
    `idDoesNotExist` or a deleted header confirms the withdrawal; any
    other answer fails the run with nothing withdrawn. A resumed run
    goes back to the check without listing again. Consistent with I-44
    (the full run still withdraws within 24 hours).
  - *Detection parses XML with defusedxml.* `app/connectors/detection.py`
    read probed answers, the ZeeRex record an SRU explain packs as a
    string and the cut `ListRecords` page of AtoM's located probe with
    the standard library. All three go through defusedxml now (the cut
    page through its `iterparse`, within the probe's 256 KB cap): an
    answer that declares an entity or an external DTD is recognised as
    nothing.
  - *SRU: an identifier that is not unique says so.* Two different
    records under one identifier (the first `dc:identifier`, or 001), or
    one identifier twice in one answer, failed every run with « the
    database moved… run again ». They now fail with
    `409 duplicate_identifier`, naming the identifier and what it is
    read from (`sru.Listed`); the same record unchanged on a later page
    stays `source_changed`. Nothing is withdrawn either way.
  - *CollectiveAccess: access code 0 refused.* `0` is
    CollectiveAccess's « not accessible to public », yet `parse_access_codes`
    and `public_codes` accepted it (with an acknowledgement) while saying
    « positive integers ». Both refuse it now, the API, the imports page
    and a stored job alike; the messages say it.
  - *A qualification step that qualified nothing is red.* Each
    qualification module skips without its instance's URL, and `pytest`
    exits 0 when every test skips: a job could go green qualifying
    nothing. Every `pytest -m qualification` step of `qualification.yml`
    (14) is now followed by `scripts/qualification/check_report.py` on
    the report it wrote: `"qualified": true` and every test passed;
    the browser steps load the qualification conftest as a plugin
    (`-p tests.qualification.conftest`) to write their own report
    (the first run with the check, 49860993158, found none there);
    `--harness` for the preflights and Koha's SRU sentinel
    (`QUALIFIES = False`), whose reports never qualify by design. The
    check reads the outcome, so it also catches a step skipped for any
    other reason; failing on a missing URL whenever `CI` is set would
    have broken the unit CI's browser job, which collects those tests
    without an instance.
  - *Citations the runs support.* AtoM's certification and the generic
    OAI-PMH line of AtoM's repository cite run 49778413458, every job
    green, instead of 49771057405, cancelled as a whole (its AtoM job was
    green; the fixtures still come from that job's artifact). Koha cites
    run 49842995597 (at 5757870, after `choose_prefix` changed in
    7948f6e), both Koha jobs green, instead of 49674543097 (at 9dce1b3);
    « both flavours 20 of 20 » now reads as what it was: the profile's 8
    tests, with 9 preflight and 3 SRU sentinel checks that qualify
    nothing. Run 49796496632 is the CollectiveAccess *job*'s first green
    (the run failed on Omeka S 4.2.1). The SRU `tested_versions` cite
    run 49636705672 (at 4be9e55, every job green), the run that proved
    Zebra 2.2.7 in SRU 1.1 and 1.2.

### V1 conformity, lot L6: assistant and operations

Plan [docs/plan-v1.md](./docs/plan-v1.md) L6; decisions I-7, I-9, I-31 to I-38.

- **Windows: every file Silene writes is opened in binary mode.** On
  Windows a descriptor from `os.open` is in text mode unless `O_BINARY`
  is asked, so LF became CRLF: the desktop app refused to start
  (`config_store_invalid`, revision 1 no longer matching its digest), and
  backups, restores and uploads went through the same path. Every
  `os.open` in `app/` now passes the flag, and
  `tests/security/test_windows_binary_open.py` fails on one that does not.
- **README no longer reads as Elasticsearch-only.** The introduction
  names the sources Silene reads today (Omeka S, OAI-PMH, files,
  Elasticsearch, OpenSearch, Solr); the "I don't have anything yet"
  note points to the Omeka S assistant (L4) instead of the old OAI-PMH
  importer route; the architecture diagram shows the two read paths
  (a search engine read live, or Silene's own `mirror` store filled by
  imports) in place of a single Elasticsearch box.
- **Browser and accessibility harness (L6-a).** Spec V1 §5.1, §14,
  §15.4. Tests: `tests/browser/` (marker `browser`),
  `tests/security/test_v1_l6a_browser.py`, the CI `browser` job.
  - *Tooling.* `playwright==1.63.0` joins the `dev` extra (Chromium
    build 1243), hash-locked in `requirements-dev.txt` with `greenlet`
    and `pyee`. axe-core 4.14.1 is vendored in `tests/browser/vendor/`
    (`axe.min.js`, its MPL-2.0 `LICENSE` and `LICENSE-3RD-PARTY.txt`, as
    the npm tarball ships them); a test checks its SHA-256 and refuses
    an altered file, and that it is in neither the wheel, the sdist, the
    image nor the archives. `.gitattributes` and the pre-commit
    configuration leave the vendored files byte for byte.
  - *Harness.* Every browser test talks to `uvicorn app.main:app` in a
    subprocess (`tests/_uvicorn.py`, which now keeps the server's state
    in its own home); the generic wizard's steps render a draft seeded in
    the server's state database; the Omeka S assistant is gone through
    end to end against a stand-in Omeka S on a real socket
    (`tests/browser/_omeka.py`). No Playwright or no Chromium: skipped;
    `SILENE_TEST_BROWSER=required`: failed.
  - *axe.* Rules `wcag2a`, `wcag2aa`, `wcag21aa`, `wcag22aa` on every
    admin page (dashboard, configuration, network, mapping, keys,
    imports, activity, help, the generic wizard's landing page and eight
    steps, the Omeka S assistant from its address to its published
    screen, the error page; signed out, the sign-in page and a refused
    sign-in link), in French and in English: no `serious` or `critical`
    violation, the others written per page to `SILENE_AXE_REPORT_DIR`.
    Not reached yet: the generic wizard's result page, which needs a
    publication from a search engine. Found and fixed: the
    language links told apart by colour only (`link-in-text-block`,
    serious, every signed-in page) and the copy page's automatic refresh
    every 3 s (`meta-refresh`, critical); the run now reports no
    violation of any impact.
  - *Keyboard.* On every page: the first Tab reaches the skip link,
    visible, and Enter moves the focus to `<main>`; Tab visits every
    focusable element in document order, each with a focus outline of
    non-zero width, then leaves the page, and Shift+Tab walks back (no
    trap); the navigation is tabbed in its reading order.
  - *Shared layout.* A skip link to `<main id="main">` first in every
    page; a 3 px `:focus-visible` outline; links underlined (navigation
    links when current or hovered); the language links carry `lang` and
    `hreflang`, and the switch is a labelled group; the navigation is a
    labelled landmark marking the current page (`aria-current="page"`,
    `"true"` for its section); the generic wizard marks its current step
    (`aria-current="step"`) like the Omeka S one. Every "Back" or
    "Resume" button nested in a link is now a link styled as a button.
    Inline `style` attributes, which the CSP (`style-src 'self'`) never
    applied, became classes.
  - *Omeka S copy page.* No more automatic refresh (WCAG 2.2.1): while
    the copy runs, the page says so and offers *Show the progress*.
  - *CI.* New `browser` job in `ci.yml` (`ubuntu-24.04`, actions pinned
    by commit): `playwright install --with-deps chromium`, then
    `pytest -m browser --no-cov tests/browser` with
    `SILENE_TEST_BROWSER=required`; the axe report is uploaded as the
    `axe-report` artifact, even on failure. `release.yml` calls
    `ci.yml`, so the job gates every release.
- **Configuration revisions, rollback and seed (L6-b).** Spec V1
  OPS-01, OPS-02, TST-17; decisions I-11, I-12, I-31, I-32. Tests:
  `tests/security/test_v1_l6b_revisions.py`; `scripts/docker-e2e.sh`.
  - *Revisions.* The configuration is no longer one `config/silene.yaml`
    rewritten in place: each change writes an immutable revision
    `SILENE_HOME/config/revisions/<n>/` (the YAML and a manifest: date,
    admin key, reason, SHA-256, publication revision), staged in a
    temporary directory, renamed, then made active by replacing
    `config/active.json` (`os.replace`), under a lock shared by every
    process. Secrets are written as `secrets/backend_password.<n>` (or
    `backend_token.<n>`), never overwritten, and deleted only once no kept
    revision cites them (20 revisions kept; files the operator manages
    under other names are never touched). What an interrupted write left
    is removed at start; a write that fails in process removes its own
    files. Files `0600`, directories `0700`, symbolic links refused.
    `app/config/file_transaction.py` is gone.
  - *TST-17.* A real process committing a revision is killed (SIGKILL)
    before each of its write steps (every file creation, write, fsync,
    rename, replace and deletion, and the named steps secrets, config,
    manifest, revision, pointer: 87 points over a first revision, a next
    one and one that prunes): the restart always finds the old revision
    or the new one, whole (digest checked), with the secrets it cites,
    never a mix, and the store takes the next revision.
  - *Seed (I-31).* `SILENE_CONFIG_PATH` is renamed `SILENE_CONFIG_SEED`:
    a start with the old variable set is refused, naming the new one.
    The seed only creates revision 1 (imported unpublished); an existing
    `config/silene.yaml` takes precedence, as is, and is renamed
    `config/silene.yaml.imported`; a backup (`pre-revisions`) comes first
    when a database exists. A later edit of the seed is reported
    (dashboard, `silene config status`, the History page, `GET
    /admin/v1/config/revisions`, a `config_seed_changed` log line), never
    applied by a restart: a suspension made in the console stays.
  - *Rollback and import (I-32).* `POST
    /admin/v1/config/revisions/{n}/rollback` and `POST
    /admin/v1/config/import` (the declared seed only) write revision n+1
    through `apply_config` (checks, compare-and-swap; the publication
    revision only moves forward), config and secrets together, under the
    active service state. A target wider than the active configuration
    (access mode, scope, field x use, anonymous capabilities, OAI,
    source, or any field outside the reviewed neutral list; a static
    test classifies every `AppConfig` field) answers `409
    rollback_widens` / `409 import_widens` with its axes until the pair
    (active, target) is confirmed; a stale confirmation is a `409
    conflict`; a revision the active service state cannot serve is
    `409 target_unservable`.
  - *Surfaces.* `GET /admin/v1/config/revisions` and `GET …/{n}`
    (secrets masked); the expert console's *History* page
    (`/admin/ui/config/history`, axe-checked in French and English);
    `silene config status|revisions|rollback|import` (writes refused
    while a server runs on the home); the dashboard and `GET
    /admin/v1/publication` show the active revision.
  - *DP-12, OPS-02.* The frozen state of a request carries its
    configuration revision; each job records the revision it was
    submitted under (state migration 17, `jobs.config_revision`), and a
    synchronisation caught by a revision that no longer reads the mirror
    stops (`config_changed`) instead of continuing.
  - *Deployment.* Kubernetes: a persistent volume on the whole
    `SILENE_HOME` (`/var/lib/silene`), the ConfigMap (`silene-seed`)
    read-only under `/etc/silene/seed/`, `readOnlyRootFilesystem` kept.
    Compose: the named volume `silene-home` on `/var/lib/silene` (was
    `silene-state` on its `data/` only) and the seed
    `examples/config.docker.yaml` read-only on `/etc/silene/seed.yaml`.
    Backups record the configuration revision; restoring one writes a new
    revision, and restoring a backup taken before the revisions sets them
    aside for the version that reads `config/silene.yaml`. The Docker
    end-to-end journey checks that the previous version's configuration
    becomes the active revision and that the active revision survives a
    restart.
- **Backups and restores (L6-c).** Spec V1 OPS-04, TST-19, §13;
  decisions I-10, I-12, I-19, I-33, I-34. Tests:
  `tests/security/test_v1_l6c_backup.py`,
  `tests/security/test_v1_l6c_restore_crash.py`,
  `tests/security/test_v1_l6c_clean_install.py`, the browser suite;
  `scripts/docker-e2e.sh`, `scripts/server-archive/test-systemd.sh`.
  - *Format 2.* A `.silene-backup` holds the state database, the mirror
    store (both copied hot) and every configuration revision kept up to
    the active one (`config/revisions/<n>/`, read under the revisions'
    lock), each member under its SHA-256; the manifest adds the kind
    (`manual`, `automatic`), the installation identity
    (`data/installation_id`), the publication status and revision, the
    OAI identity and the names of the secrets left out. No secret, ever
    (a canary written as a secret is in no member); a changed byte, a
    member the manifest does not list, a manifest claiming secrets, a
    newer format or schema are refused before anything changes. Format 1
    archives are still restored (their configuration file becomes
    revision 1 of the restored history).
  - *Restore as one journalled switch (I-33).* Checked, the present
    state backed up (`auto-pre-restore-*`), the archive staged under
    `SILENE_HOME/restore/`, then switched in: databases, revisions and
    pointer, and the secrets the restored revisions cannot use moved
    aside, the archive's put in place, and a `suspended` revision
    (`restored_from_backup: <archive>`) written in the same switch,
    numbered max(archive, replaced) + 1, its publication revision past
    the replaced one. A crash is finished (committed) or undone and
    retried once at the next start; twice, the restore is abandoned, the
    previous state kept, an incident raised (`restore/failed.json`). A
    real process killed at each of the switch's 62 write points
    (creations, writes, fsyncs, renames, replaces, deletions and the
    named steps journal, revision, out, in, pointer, committed, done)
    always ends restored, whole, after the next start; killed in two
    attempts, it ends with the previous state, whole.
  - *Prepared while serving, applied at the next start.* The console and
    `POST /admin/v1/restore` prepare it; `silene run`, `silene start` and
    the desktop app apply it before any database opens; a server started
    otherwise refuses to start (`restore_not_applied`). "Restart now"
    (`POST /admin/v1/restart`, exit 75) is offered only when something
    starts Silene again: `SILENE_SUPERVISOR=systemd` (the server
    archive's unit, with `RestartForceExitStatus=75`),
    `SILENE_SUPERVISOR=container` (compose `restart: unless-stopped`,
    Kubernetes), the desktop app (in-process restart). The I-19 marker
    `data/restore_pending.json` and `app/update/restore_marker.py` are
    gone: `silene update restore` and `silene update mark-restored` write
    the suspended revision themselves. Update contract version 3.
  - *Surfaces.* `silene backup create|list|verify|restore|delete`; `GET
    /admin/v1/backups`, `POST` (a job), `/upload` (raw body, kept once it
    verifies), `/{name}`, `/download`, `/verify`, `DELETE`; `GET|POST|DELETE
    /admin/v1/restore`; the console's *Maintenance* page
    (`/admin/ui/maintenance`, French and English, axe and keyboard
    checked).
  - *Retention (I-34).* Manual backups (`manual-*`) are never deleted by
    Silene; their creation is refused when the disk lacks room
    (`backup_insufficient_space`). Indicators for the dashboard (lot
    L6-d): `conseil` above 10 manual backups or when the free space is
    below the largest backup, `incident` when the pre-migration backup
    would no longer fit or a restore was abandoned.
  - *Credentials to re-enter (I-10).* A source whose secret is missing
    (as after a restore on another installation) is listed by `GET
    /admin/v1/status`, the dashboard, the wizard and the Maintenance
    page; publishing it is refused with `409 credentials_missing`.
  - *Acceptance.* Installation A is served and backed up hot while keys
    are written (integrity checked); a blank installation B restores it:
    API keys, public identifiers and the OAI identity are A's, the
    publication is suspended before the first request; a fresh mirror
    resumes, a stale one is refused (`visibility_stale`); a restore
    prepared from B's API is applied by "restart now" (exit 75). The
    Docker journey restores a container's backup into a fresh volume and
    applies a prepared restore through Docker's restart policy; the
    systemd journey does the same through `RestartForceExitStatus=75`.
- **Dashboard (L6-d).** Spec V1 §13.1, §12.1, INS-07, MAP-05, OPS-05;
  decisions D-8, I-2, I-6, I-31, I-34. Tests:
  `tests/security/test_v1_l6d_dashboard.py`,
  `tests/browser/test_l6d_dashboard.py`, the browser suite.
  - *One service, two surfaces.* `app/dashboard/` reads every
    measurement once (`readings.py`, the only I/O), turns it into seven
    zones by pure functions (`zones.py`, `zones_ops.py`) and serves both
    `/admin/ui` and `GET /admin/v1/dashboard`. The page's former
    constant "service: running" is gone.
  - *Four levels, dated.* Every indicator is `ok`, `conseil`,
    `incident` or `inconnu`, carries the date of its measurement and an
    action; an indicator other than `inconnu` without a date cannot be
    built, so nothing is green without a check that ran. A zone's level
    is its worst indicator. What Silene does not measure yet (the expiry
    of secrets and certificates, the estimated total of a live source)
    is shown as unknown.
  - *Zones.* Publication: not published, local, checked from outside
    (the network report of L7-b), suspended by hand (`conseil`) or by
    Silene (`incident`), source or store failing (`incident`). Source:
    a search on the engine at each view (`ready()`, its last success
    remembered while Silene runs) or the mirror's last collection; level
    A-D of the last check; the schema alert (MAP-05) from that check's
    failed capabilities, missing promises and visibility proof;
    credentials to re-enter. Collections: records served by the mirror,
    exclusions counted by the last synchronisation (never a count of
    private records), the active revision and a changed seed (I-31).
    Synchronisation: direct or mirror; last success, delay against
    `visibility_max_age_hours` (due at 75 %, I-6), progress, errors.
    Usage: public requests (`/v1/*` without the probes) over a day and
    a week from `usage_events`, 429 and 5xx apart (5xx at 5 % or more is
    an incident), p50 and p95 latency, active keys by role. Security:
    HTTPS declared and checked (plain HTTP is an incident once partners
    or the public are served), access mode, visibility rule validated by
    the last check, visibility freshness, expiry (unknown), the level C
    acknowledgement. Maintenance: version, update check (D-8: disabled
    is unknown), last backup (none is an incident, older than 30 days is
    advice), the retention indicators of L6-c (I-34), a prepared
    restore, the self-check (SQLite and FTS5, network share), data
    locations (INS-07).
  - *Level C acknowledgement (I-2, from L2).* The Security zone offers
    it once *Check the source now* measured C: the reasons, a reason of
    10 to 1000 characters and a confirmation, written as a new revision
    through the single apply path; withdrawn the same way (refused while
    a C source is served). API: `POST` and `DELETE
    /admin/v1/support-level/acknowledgement` (`409
    level_c_not_measured`).
  - *Supporting changes.* `GET /admin/v1/support-level` adds
    `schema_alerts` and `visibility` to the assessment; the release
    check payload carries `checked_at`; the store gives the public usage
    window (`public_usage_window`) and active keys by role. FR and EN
    strings (`app/dashboard/messages.py`) join the `t()` catalogue,
    checked for parity and for a message per state produced. axe and
    keyboard runs cover the dashboard published from Omeka S, at level C
    before and after the acknowledgement, and suspended by Silene
    without a backup, in both languages.
- **Languages, error catalogue and expert mode (L6-e).** Spec V1
  §5.1, §14; decisions I-35, I-36. Tests:
  `tests/security/test_v1_l6e_i18n.py`,
  `tests/browser/test_l6e_languages.py`, the browser suite.
  - *Every page through `t()`.* The console's pages and templates, the
    landing page and `/about` included, take every visible text from the
    catalogue: `app/admin_ui/messages/` (`console.py`, `expert.py`,
    `errors.py`) and `app/landing/messages.py` join the dashboard's
    surface in `app/i18n.py`. The English fallbacks of the templates
    (`if t else ...`) and the obsolete texts (imports written to the
    backend, `selfcheck --json`, JSON and YAML in the simple pages) are
    gone. `translator()` returns a `Translator` that knows its language.
  - *Errors by code (I-35).* `errors.<code>` (or
    `errors.<code>.<subject>`) holds an FR and EN text for every
    `AppError` code raised in `app/` and every job code (`job_failed`,
    `interrupted`, `upload_interrupted`, `cancelled`): 102 codes.
    `app/user_errors.py` becomes the (code, subject) table to a
    catalogue key; `ui_error()` gives the page the translated text, and
    in expert mode the code and the API's English message beside it. A
    code missing from the catalogue gives a generic translated text
    naming the code and an `error_code_not_in_catalogue` log line, never
    the bare English message. The API (public, admin, OAI, CLI) keeps
    its English messages and codes; `silene` commands print the
    catalogue text, the message and the code.
    `translate_app_error()` returns `key` in place of `suggestion`.
  - *Expert mode (I-36).* `app/admin_ui/modes.py` sorts the pages: the
    simple mode (dashboard, setup, network, keys, maintenance, help)
    and the expert mode (the generic wizard, now *expert
    configuration*, configuration, history, mapping, imports, usage,
    expert glossary at `/admin/ui/help/expert`). The navigation groups
    the expert links under a label; every expert page carries a banner.
  - *Language without surprise.* Choosing a language on the setup page
    previews it for this browser (cookie only); *Make it the default*
    (`confirm=default`) saves it in the active configuration, through
    `apply_config`. Dates and numbers follow the language
    (`app/l10n.py`: `15 déc. 2026, 14:05 UTC`, `12 345`, `1,5 Mio`).
  - *Guards.* Static tests: no visible template text outside `t()`
    (text and visible attributes, through the Jinja lexer); EN/FR key
    parity, same placeholders, no orphan or missing key; French
    typography; an FR and EN entry for every error code found by an AST
    scan of `app/`, and none stale; none of index, keyword, DSL,
    environment variable, JSON, YAML in the simple-mode texts nor in
    the simple pages rendered in both languages. In the browser, every
    page in French shows no phrase of the English catalogue nor an
    English-only word, and every page in English no phrase of the French
    catalogue. The keyboard test follows the new navigation order.
  - *Harness.* The browser, the server and the contexts of
    `tests/browser` live for one module, not the session: Playwright's
    sync loop stayed current in the xdist worker and broke the asyncio
    tests that ran after it in the default suite.
- **The setup assistant (L6-f).** Spec V1 §5.1 to §5.3, INS-07, INS-11,
  INS-12, INS-13; decisions I-36, I-37. Tests:
  `tests/security/test_v1_l6f_wizard.py`,
  `tests/security/test_v1_l4_wizard.py` (ported),
  `tests/browser/test_l6f_assistant.py`,
  `tests/browser/test_l6f_qualification_omeka.py`.
  - *Changed — read before upgrading.* The Omeka S assistant
    (`/admin/ui/setup/omeka`, four steps) is replaced by one assistant
    of seven screens for Omeka S, OAI-PMH in generic mode and files
    (CSV, Dublin Core XML): `/admin/ui/setup` (screen 0),
    `/admin/ui/setup/connect`, then `/admin/ui/setup/sources/{id}/`
    `collections`, `records`, `copy`, `publication`, `verification`,
    `service`. `app/admin_ui/omeka_wizard.py`, `omeka_routes.py` and
    their templates are gone; the logic lives in
    `app/admin_ui/assistant/` (one module per screen), the routes in
    `app/admin_ui/assistant_routes.py`, the texts in
    `app/admin_ui/messages/assistant.py` (the `omeka.*` keys and
    `errors.not_omeka_s` are removed). Where the assistant stands is
    kept per source in the new `assistant_state` table (migration 18),
    never a secret.
  - *Screen 0.* Language, a local trial or a service, and the system
    check (data folder, free space against a first copy, folder private
    and writable, SQLite with FTS5, port, version); a blocking check
    refuses to go on (`409 system_not_ready`).
  - *Routing (I-36).* The registry's detection routes an address: Omeka
    S 4.1 ≤ v < 4.3 → the simple path; an OAI-PMH repository → the
    simple path in generic mode, once the operator confirms its
    anonymous surface (`400 acknowledgement_required` otherwise);
    Elasticsearch, OpenSearch, Solr → explained, with a link to the
    expert configuration, never a failure; anything else → the §5.3
    message and the support sheet. A file is sent as a form upload
    (parsed without a new dependency, bounded by the import size limit,
    `413 payload_too_large` beyond) and kept under `SILENE_HOME/tmp`
    until its copy ends.
  - *Collections (I-37).* Silene copies the whole source; every
    collection (Omeka S item set, OAI-PMH set, the file, *records
    without collection*) is declared in `publication.scope.collections`
    with the new `published` flag, which is the publication scope.
    Records carry their sets in `@sets` (`@none` for none). Nothing is
    preselected; one collection at least, or a collection measured empty
    accepted explicitly (`400 collection_selection_required`,
    `400 empty_collection_not_accepted`). Changing the selection writes a
    revision and launches no copy; the public API, OAI-PMH and the
    instance contract serve published collections only, a withdrawn
    collection's records get a tombstone if they were served, and a
    record moved out of every published collection stops being served
    after the next synchronisation. Counts are measured (by the source
    or the copy), never deduced. A serving status needs one published
    collection (`503 unpublished` otherwise).
  - *Records, copy, publication.* The mapping proposal before and
    after, a stable identifier required (`400 record_identifier_missing`),
    the fields left to choose counted (§5.3); the copy as a job; access
    (private, partners, public) chosen only once the copy matches the
    choices (`409 sync_pending`) and applied at the go-live.
  - *Verification and go-live (INS-11, INS-12).* The candidate
    configuration is checked whole on the copy (search, facet, record
    lookup through the publication policy, visibility, collections,
    freshness); the report is bound to a fingerprint of the candidate,
    the source and the copy's generation, and warnings are accepted per
    fingerprint. *Publish* is not offered, and refused (`409
    verification_required`), for a candidate changed since its
    verification (a mapping change, for instance); publishing an
    unchanged configuration writes no revision. The published screen
    reads a record and a search through the live publication and gives
    their URLs; a local trial says it answers on this computer only.
  - *Support sheet (INS-13).* `/admin/ui/setup/support-sheet`
    (printable) and `/admin/ui/setup/support-sheet.txt`, in the
    operator's language: software and probable version, the interface to
    enable and the minimal access, from the registry; the address cut of
    user, password, query string and fragment. A test checks that no
    credential, token, key or query value reaches it.
  - *Tests.* Recorded fixtures replayed on a real socket
    (`tests/_replay.py`): Omeka S 4.2.1 and 4.1.1, and an OAI-PMH
    repository with two sets and a deleted record
    (`tests/fixtures/oai_pmh/`, hand-written to the protocol, not
    recorded from a live server). In the browser, a CSV, the OAI-PMH
    repository and Omeka S go through the seven screens in French and in
    English to a public API call; every screen is checked by axe, the
    keyboard walk, the language and the simple-vocabulary tests. The
    qualification workflow runs the browser path against a real Omeka S
    4.2.1 and 4.1.1 before its destructive tests.
- **Remove Silene (L6-g).** Spec V1 §13.4, INS-09, TST-22; decisions
  I-7, I-38. Tests: `tests/security/test_v1_l6g_retrait.py` (on a real
  `uvicorn`), `tests/security/test_v1_l6g_erasure.py`,
  `tests/security/test_v1_l6g_uninstall.py`; the page joins the browser
  axe, keyboard and language suites.
  - *The page.* `/admin/ui/retire` (*Retirer Silene* / *Remove Silene*,
    simple mode, in the navigation after *Maintenance*), French and
    English: what is served now, then unpublish, revoke the partner
    keys, stop the synchronisations, delete the copy, export, where the
    data are kept (they hold the source credentials and the keys), what
    Silene cannot reach (copies harvested by others), and the erasure.
    Every action asks for a confirmation first. Admin API:
    `/admin/v1/retirement`, `/unpublish`, `/revoke-keys`, `/stop-jobs`,
    `/resume-jobs`, `/delete-mirror`, `/export-config`, `/erase`
    (SPECS §13.19).
  - *Unpublish.* Status `unpublished` through the one application path,
    a new configuration revision (reason `unpublish`); unlike the
    suspension, nothing to resume. Idempotent.
  - *Revoke.* Every partner key at once, their sessions deleted, the
    publication epoch moved on; administration keys stay.
  - *Stop the synchronisations.* Every unfinished job cancelled (a job
    cancelled while it validates is never activated), and no
    synchronisation queued by the scheduler, the maintenance or an
    operator (`409 jobs_halted`) until an explicit resume. The stop is
    kept in the state database (migration 19, `jobs_halt`), so a restart
    keeps it; backups still run, and the maintenance still retires
    undeclared sources and suspends a stale publication.
  - *Delete the copy.* The synchronisations stopped first, then the
    whole mirror deleted in one transaction, with an OAI-PMH tombstone
    for each identifier already served and for it alone (I-7); `409
    no_mirror` in direct mode. Source declarations and the publication
    status are kept.
  - *Export.* The configuration as YAML without secrets, and a backup
    (L6-c) from the page.
  - *Erase (I-38).* Only in the desktop launcher, after the typed word
    (`ERASE` or `EFFACER`): the server stops, the databases, the
    instance lock and the log file are released, then the data folder is
    deleted and the launcher exits (`0`, or `4` when it stopped midway,
    with what is left). It deletes only `desktop_home_dir()`, and only
    when it holds Silene's layout: a `SILENE_HOME` elsewhere, a link or
    junction (the folder or anything in it), a mount point, a special
    file or an entry Silene does not write is refused, nothing deleted
    (`409 erase_refused`); every entry is checked again as it is
    deleted, and links are never followed. On a server the page gives
    the commands instead.
  - *Server uninstaller.* `uninstall.sh --backup-to DIR` runs `silene
    backup create` as `silene` and copies the archive out before
    removing anything (a failed backup removes nothing); `--purge` now
    needs `--backup-to DIR` or `--no-backup` (asked on a terminal,
    refused with `--yes`) in place of the `tar` command it printed.
  - *CI (only there).* `server-archive.yml`: `test-install.sh` exports on
    uninstall and on `--purge`, `test-systemd.sh` publishes from a CSV,
    uninstalls with an export (data kept, still served after the
    reinstall), refuses `--purge` without a choice, purges with an
    export, installs again and restores it: keys back, publication
    suspended until resumed. `desktop-package.yml`: the MSI and `.pkg`
    uninstall keeps the data, then a reinstall erases them from Silene
    and the last uninstall leaves nothing.

- **L6 review fixes.** The independent review of lot L6, item by item,
  and decision I-39. Tests: `tests/security/test_v1_l6_review_fixes.py`,
  additions to `tests/security/test_v1_l6b_revisions.py`.
  - *Restore and backend credentials.* A restore never sends this
    installation's backend credential to another backend. The switch
    revision keeps the restored `*_env` / `*_file` references only when
    the archive is this installation's, was not uploaded, and its backend
    has the same origin as the replaced active revision; otherwise they
    are cleared and listed as credentials to re-enter (the reason ends
    with `backend credentials to re-enter`). An uploaded archive is
    recorded as such (a hidden `.<name>.uploaded` mark next to it) and
    treated as foreign whatever `installation_id` it carries. A rollback
    to a revision that reads its credential from an environment variable
    the active revision does not use for that backend is refused (`409
    credentials_not_carried`).
  - *Unpublished collections after a restart.* The mirror's served set
    is reconciled at every serving synchronisation: a collection
    unticked, suspended then resumed, or unpublished then republished
    while the server was stopped leaves its OAI-PMH tombstones, never
    twice.
  - *Serving lock.* The server retries the lock for ten seconds, then
    refuses to start (`serving_lock_unavailable`) instead of serving
    without it; `silene init --force` takes the lock and is refused
    while a server runs (`config_service_running`).
  - *The state database never moves (I-39).* A rollback or an import
    keeps the active `storage.sqlite_path` (no longer a neutral field:
    `INSTALLATION_FIELDS`), with a warning when the target named another
    path, in the History page and the API, and `config_state_path_kept`
    in the log. A revoked key stays revoked after a rollback to a
    revision whose database still holds it.
  - *Stop the synchronisations.* Cancels synchronisations only: a backup
    queued or under way goes on.
  - *Assistant while serving.* Screen 3 refuses to change the shown
    fields of a served configuration (`409 publication_in_service`)
    instead of changing it silently; the go-live reads the live
    configuration once.
  - *Who and why.* Every configuration revision records the admin key
    and a reason: suspend and resume (console and API), `PUT
    /admin/v1/config`, the console configuration form, the network
    declaration, the assistant's screens and go-live, the collection
    selection and the mapping.
  - *Staged files.* A staged upload path (assistant state, job
    `file_path`) is read or deleted only under `SILENE_HOME/tmp`,
    resolved, never through a link (`409 invalid_file`).
  - *Uploads.* The assistant reads an uploaded CSV or ISO 2709 file as a
    stream (XML formats are parsed from the file, the tree still built in
    memory); the console upload checks the CSRF token, which must come
    before the file part, before writing the body. SPECS documents
    `publication.scope.collections[].published` and
    `/admin/v1/config/revisions` and `/import`.

### V1 conformity, lot L7: distribution

Plan [docs/plan-v1.md](./docs/plan-v1.md) L7; decisions D-6, I-12, I-13, I-19, I-20 to I-30.

- **Linux server archive (L7-a).** Decision D-6, I-12, INS-10, TST-23.
  Tests: `tests/security/test_v1_l7a_server_archive.py`, the
  `server-archive` workflow.
  - *Build.* `scripts/server-archive/build.sh` (`make server-archive`)
    writes `dist/server-archive/silene-server-<v>-linux-<x86_64|aarch64>.tar.gz`
    and `SHA256SUMS`: CPython 3.12.16 from python-build-standalone
    `20261211` (`install_only_stripped`, SHA-256 pinned per architecture
    in `scripts/server-archive/runtime.lock`), `requirements.txt` with
    `--require-hashes` and binary wheels only, the project wheel, pip
    removed, hash-based bytecode; `BUILDINFO` and `MANIFEST.sha256`
    inside; sorted entries, fixed owners and `SOURCE_DATE_EPOCH` dates.
    Native builds only (aarch64 on an ARM runner).
  - *Install.* `install.sh` (bash, root) shows the plan and asks
    (`--yes`, `--dry-run`); checks the manifest; creates the `silene`
    system account (`nologin`), `/opt/silene/<v>` (root, read-only),
    `/var/lib/silene` (0750), `/etc/silene/silene.env` (root:silene
    0640, kept by upgrades), a random admin key (0600, never printed)
    and `/etc/systemd/system/silene.service`; runs `silene selfcheck`,
    `init` and `migrate` as `silene`; starts only with `--enable`;
    restores SELinux labels when enabled; never uses the network. The
    unit runs `silene run` on `127.0.0.1:8000` as `silene` with
    `ProtectSystem=strict`, `ReadWritePaths=/var/lib/silene`,
    `NoNewPrivileges`, `PrivateTmp`, `ProtectHome`, `PrivateDevices`,
    no capabilities, a `@system-service` syscall filter and
    `Restart=on-failure` (`systemd-analyze security`: 1.4).
    `bin/silene` runs the bundled Python only (`-I -B`), reads
    `/etc/silene/silene.env` when `SILENE_HOME` is unset, and refuses to
    run as root on the service's data (except `update apply`).
  - *Upgrade and rollback.* With the service running and a new version
    that has `silene update apply` (L7-b), `install.sh` copies it beside
    the installed one and hands over to it, keeping its report in
    `/var/lib/silene/backups/upgrade-*.json`; otherwise it copies the
    data to `backups/pre-upgrade-*` (space checked, 7 kept), switches
    `/opt/silene/current` (atomic rename; `previous` kept), runs
    `selfcheck` and `migrate`, and puts everything back on failure.
    `install.sh --rollback` switches back and restores the backup or
    copy of that upgrade. `uninstall.sh` keeps `/var/lib/silene`,
    `/etc/silene` and the account unless `--purge`.
  - *CI.* `.github/workflows/server-archive.yml` (pull requests on the
    relevant paths, `workflow_dispatch`; never publishes): build on
    `ubuntu-24.04` and `ubuntu-24.04-arm`; offline install
    (`--network none`) in `ubuntu:22.04`, `ubuntu:24.04`, `debian:12` and
    `rockylinux:9` for both architectures (`test-install.sh`:
    `selfcheck` with no Python in `PATH`, `/v1/livez`, uninstall); real
    systemd on the runners (`test-systemd.sh`: enable, hardening,
    upgrade, rollback, offline upgrade, uninstall and reinstall, purge).

- **Network assistant and assisted update (L7-b).** Decisions I-12,
  I-13, spec V1 §4.2. Tests: `tests/security/test_v1_l7b_network.py`,
  `tests/security/test_v1_l7b_update.py`.
  - *Network.* `network.public_base_url` (`scheme://host[:port]`, no
    path) is the address links are built on: the OAI-PMH `baseURL` and
    the console's links never reflect the
    request's `Host` (with nothing declared: a checked `Host` or the
    listening socket). Once declared, any `Host` but its host and
    `network.allowed_hosts` gets `400 invalid_host`
    (new code; the value is neither echoed nor logged). A new edge
    middleware (`app/network/`) reads `network` on every request, so
    changes apply without a restart; it replaces Starlette's
    `TrustedHostMiddleware` and uvicorn's `ProxyHeadersMiddleware`:
    `X-Forwarded-For` (right to left) and `X-Forwarded-Proto` are
    applied only from `network.trusted_proxies`, now IP addresses or
    networks only (a name is refused at load); `Forwarded` is never
    read; `silene run`/`start` pass `proxy_headers=False` to uvicorn,
    which trusted `127.0.0.1` on its own. HSTS is sent when the
    declared address is https, no longer on `SILENE_ENV=production`;
    an https address requires `trusted_proxies` (Silene does not
    terminate TLS) and `auth.admin_cookie_secure: true`, and the
    language cookie becomes `Secure` too.
  - *Assistant.* `/admin/ui/network` (FR/EN, CSRF): declaration
    applied at once, refused if it would lock out the address in use;
    Caddy, nginx and Apache configurations generated for the name, the
    console kept off the public address; checks run from the server
    (DNS, `GET <address>/v1/livez`, the answer from this Silene through
    a signed probe token, the declared scheme and proxy seen), each
    passed, failed with its reason, or not run. The dashboard shows
    "Ready locally, external publication not validated" until they pass.
  - *Update.* `silene run`/`start` (the systemd unit; the container,
    whose command becomes `silene run`) back up, then migrate the state
    database and the mirror store when a schema must change, and restore
    the backup on failure; a newer schema is refused. Backups are
    `SILENE_HOME/backups/auto-*.silene-backup` (I-10 format: manifest
    with checksums, `contains_secrets: false`, databases copied with
    SQLite's backup API, configuration redacted; 7 kept), refused when
    space is short. New `silene update migrate|restore|apply`; `apply`
    is what `install.sh --upgrade` runs: stop, migrate as the service
    user, switch `/opt/silene/current`, check `/v1/livez`, and restore
    plus switch back when the new version does not answer (exit codes
    0 to 4, JSON report).

- **Decisions I-16 to I-19 applied (L7-b).** Tests:
  `tests/security/test_v1_l7b_network.py`,
  `tests/security/test_v1_l7b_update.py`,
  `tests/security/test_v1_l7a_server_archive.py`,
  `tests/security/test_oai_xsd.py`.
  - *`network` block (I-16).* `proxy` becomes `network` (same three
    fields; `ProxyConfig` → `NetworkConfig`, `AppConfig.network`,
    messages `network.*`). A configuration with a `proxy:` key fails to
    load with a message naming `network`; `oai.base_url` is removed and
    refused with a message pointing to `network.public_base_url`: the
    OAI-PMH `baseURL` is the public origin followed by `/v1/oai`.
    `examples/config.yaml`, `deploy/k8s/silene.yaml`, README and INSTALL
    follow.
  - *Loopback names (I-17).* Once an address is declared, `localhost`,
    `127.0.0.1` and `::1` are no longer always answered: only when the
    raw TCP peer (before any `X-Forwarded-For` rewrite) is the loopback
    (`::ffff:127.0.0.1` included) and the request carries none of
    `Forwarded`, `X-Forwarded-For`, `X-Forwarded-Host`,
    `X-Forwarded-Proto`, `X-Real-IP`, so a proxy on the same server can
    no longer relay an outside `Host: localhost` past the check. A name
    listed in `network.allowed_hosts` stays unconditional. One pure
    predicate (`app/network/address.py`) serves the edge middleware and
    the assistant's lockout guard, which now refuses a declaration that
    would cut off a console reached through a published Docker port.
    The Kubernetes probes get a commented `Host` header.
  - *HSTS (I-18).* Sent only when the declared address is https and the
    request's effective scheme is https (a trusted proxy's
    `X-Forwarded-Proto: https`): never over plain HTTP, so not to the
    loopback health check. The network page warns (FR/EN) that going
    back to HTTP locks returning visitors out for a year; INSTALL shows
    how to add `includeSubDomains` or `preload` at the proxy, replacing
    Silene's header.
  - *Publication after a restore (I-19).* `silene update restore`
    writes `SILENE_HOME/data/restore_pending.json` (0600: archive,
    backup and restore dates) and reports `"publication":
    "suspended_at_next_start"`; at the next start, before the scheduler
    and any request, a serving publication is suspended with the reason
    `restored_from_backup: <archive>`, then the marker is deleted; a
    failed suspension refuses the start and keeps the marker. A
    configuration restored from before an emergency suspension no longer
    republishes. `--rollback` (passed by `update apply` for its own
    backup) writes nothing and reports `"unchanged"`; the restore inside
    a failed migration writes nothing either. This replaces the I-10
    rule on a stale mirror.
  - *Update contract.* New `silene update capabilities [--json]`
    (contract `silene-update`, version 1: `apply` arguments and exit
    codes, `restore --rollback`; reads no data, allowed as root by the
    launcher). `install.sh` hands an upgrade to `update apply` only when
    the new version announces that contract, instead of searching
    `app/cli.py` for a function name; anything else takes the offline
    path. `install.sh --rollback` notes that a restored backup leaves the
    publication suspended.
  - *ShellCheck.* The server-archive workflow runs a pinned ShellCheck
    (`shellcheck-py==0.11.0.1` in a virtual environment) instead of the
    runner's distro build, which flagged SC2015; the one
    `A && B || die` of `install.sh` became an explicit `if`.

- **Release chain (L7-c).** Decisions D-6, I-12; spec V1 INS-02, SEC-19,
  TST-19. Tests: `tests/security/test_v1_l7c_release.py`; the workflow
  itself only runs in GitHub Actions. Nothing has been published: no tag
  was pushed.
  - *Workflow.* `.github/workflows/release.yml` is rewritten. Triggers: a
    pushed `v*.*.*` tag; `workflow_dispatch` with `dry_run` (ticked by
    default); pull requests touching the chain (workflows, `Dockerfile`,
    `requirements.txt`, `pyproject.toml`, `scripts/docker-e2e.sh`,
    `scripts/release/`, `scripts/server-archive/`), which run it as a dry
    run. `plan` (`scripts/release/plan.sh`) fails on a tag that does not
    match `pyproject.toml` and sets `publish` to true only for a pushed
    tag, or a dispatch on it with `dry_run` unticked. Gates, all run on
    every event: `ci` (the whole `ci.yml`, now also `workflow_call`, with
    its real-backend matrix; its own docker-e2e skipped by the
    `skip-docker-e2e` input), `image`, `docker-e2e`, `image-index`,
    `server-archive` (the whole `server-archive.yml`, now also
    `workflow_call`), `archive-upgrade`, `wheel`, `desktop`, `bundle`.
    Only `publish-image` and `github-release` need `publish`, a `v` tag
    and the `maribakulj` owner; they alone hold write permissions
    (`packages`, `id-token`, `attestations`, `contents` for the release);
    every other job reads only. `ci.yml` and `server-archive.yml` declare
    `contents: read` and a concurrency group that names the calling
    workflow, so a call never cancels the workflow's own run.
  - *Image.* `linux/amd64` on `ubuntu-24.04` and `linux/arm64` on
    `ubuntu-24.04-arm`, built natively (no QEMU) by a BuildKit pinned by
    digest (`scripts/release/build-image.sh`): one OCI archive per
    platform, OCI labels, timestamps clamped to `SOURCE_DATE_EPOCH`, no
    BuildKit attestation; `silene selfcheck` in each. `oci_merge.py`
    joins them by digest into one OCI index (blobs copied unchanged and
    checked), which `push-image.sh` pushes with `skopeo copy --all
    --preserve-digests` and reads back by digest: on every run to a
    throwaway registry service, and on a tag the same index to
    `ghcr.io/<owner>/silene:<version>` (`latest` for a final release),
    refused if its digest differs from the verified one. The tag drops
    the `v` (`2.0.0`).
  - *SBOM, sums, provenance, signatures.* CycloneDX JSON by syft 1.57.2
    for each image platform and each server archive (`sbom.sh`; an
    archive is unpacked first). `bundle.py` writes `SHA256SUMS` over the
    archives, SBOMs, wheel, sdist and desktop installers, and refuses a
    bundle with a wrong sum, a file not listed, a name that is not a
    plain file name, an archive without its SBOM, or an SBOM that is not
    CycloneDX 1.4+ listing `silene-api`. On a tag: cosign 3.1.6 keyless
    `sign --recursive` of the image index, `attest --type cyclonedx` of
    each platform's SBOM, `sign-blob --bundle` of `SHA256SUMS` and each
    server archive (`*.sigstore.json`), each verified against the
    workflow identity; `actions/attest-build-provenance` for the image
    (pushed to the registry) and every file of `SHA256SUMS`; the release
    notes add the image digest.
  - *TST-19.* `plan` finds the newest final tag `vX.Y.Z` older than the
    release (any, off a tag). `docker-e2e` starts that release's image
    (built from its tag, with a warning, if it cannot be pulled), then
    the candidate on the same volume; `archive-upgrade` downloads that
    release's x86_64 archive, checks it against its `SHA256SUMS` and runs
    `test-systemd.sh` from it (assisted update, rollback). With no earlier
    release (today), or a release without a server archive, each says so
    in a `TST-19 skipped` warning; a tag without a GitHub release fails.
  - *docker-e2e.* The current image starts with its own `silene run`
    instead of `uvicorn`, so the start backs up before migrating (I-12):
    after an upgrade that changes the state schema, the script requires
    exactly one new `auto-*.silene-backup` that passes `verify()`, with
    `contains_secrets: false`, `reason: pre-update` and the previous
    schema, and the `Data migrated` line; with no schema change, no new
    backup. New `IMAGE` (an image already built: the release candidate)
    and `PREVIOUS_IMAGE` (a published previous release).
  - *Platform signing.* The `desktop` job signs only when
    `SIGN_MACOS`/`SIGN_WINDOWS` are true: a publishing tag run whose
    `APPLE_CERTIFICATE_P12` / `WINDOWS_CERTIFICATE_PFX` secret exists
    (`secrets` cannot appear in `if:`). macOS: temporary keychain, notary
    profile, `briefcase package --identity`; Windows: `signtool sign`
    then `verify /pa`. Otherwise the unsigned packaging runs, with a
    notice. Secrets pass through `env:` only. Not run yet: no certificate.
  - *Pinning.* syft, cosign (version and SHA-256 per architecture) and
    BuildKit (digest) in `scripts/release/tools.lock`, installed by
    `install-tools.sh`; the registry service by digest; `build==1.6.1`,
    `briefcase==0.4.8` (also in `desktop-package.yml`); third-party and
    attestation actions by commit SHA, `actions/*` by major version as in
    the other workflows. The two ShellCheck findings of the old
    `release.yml` (SC2035, SC2086) are gone with it.
  - *Local.* `make release-dry-run` (`scripts/release/dry-run.sh`
    [`--e2e`] [`--no-registry`]): this machine's architecture, image,
    archive, SBOMs, index pushed to a throwaway registry, verified bundle
    under `build/release`; signs and publishes nothing.
  - *Fixed.* A backup's manifest recorded the state database's schema as
    `0` (its `user_version`); it now records the highest version of its
    `schema_version` table (the mirror keeps `user_version`).
  - *Docs.* INSTALL, *Verifying a release* (cosign `verify-blob` and
    `verify`, `sha256sum -c`, `gh attestation verify`, SBOM) and *Release
    dry run*; `docs/signing.md` rewritten (keyless part, secrets of each
    platform, how the steps are gated); README.

- **Desktop preview installers (L7-d).** Decisions D-6, I-12, I-19,
  I-24, I-25. Tests: `tests/security/test_v1_l7d_desktop.py`; the
  installers themselves are only built and tested in GitHub Actions.
  - *Fixed (CI).* `briefcase create windows MSI` failed (`Invalid format
    'MSI'`): with Briefcase 0.4.8 the output format is `app` and MSI is a
    packaging format, `briefcase package windows app -p msi`. The macOS
    build failed on the configuration: the app `silene` had no source
    package `silene` (`sources = ["app"]`); a thin
    `packaging/desktop/silene` package (not in the wheel) now hands over
    to `app.desktop:main`. `briefcase package macOS app` without `-p pkg`
    would have produced a `.dmg`; the signed path gets `-p pkg` too.
    `briefcase create linux -p AppImage` was invalid (`-p` belongs to
    `package`), and the AppImage itself does not build (see below).
  - *Configuration.* `[tool.briefcase]`: PEP 639 `license = "Apache-2.0"`
    and `license-files = ["LICENSE"]` (the old `license.file` table was
    deprecated), `authors` instead of `author`/`author_email`; Windows
    `system_installer = false` (per-user MSI, no elevation, under
    `%LOCALAPPDATA%\Programs`); macOS `universal_build = false` (arm64).
    Briefcase installs wheels only; pywebview's `proxy-tools` exists only
    as an sdist, so `scripts/desktop/build-wheels.sh` builds its wheel
    (pinned 0.1.0) into `build/desktop-wheels` before `create`, and
    `requirement_installer_args` hands that directory to pip.
  - *No Linux desktop package.* Briefcase 0.4.8 calls AppImage
    unreliable, its AppImage template does not even render here
    (`host_arch` missing), and its manylinux base (AlmaLinux) has neither
    the Debian package names nor WebKitGTK 4.1 the configuration asked
    for. The Linux matrix entry, the `linux` sections of
    `[tool.briefcase]` and the AppImage of the release bundle are
    removed; Linux is the server archive and the OCI image.
  - *Install test (release gate, I-24).* After packaging, on the same
    runner with the build tree moved away: `scripts/desktop/install-test-windows.ps1`
    (`msiexec /i /qn ALLUSERS=2 MSIINSTALLPERUSER=1 /l*v`, per user;
    files checked under `%LOCALAPPDATA%\Programs`, none under Program
    Files) and `install-test-macos.sh` (`sudo installer -pkg … -target /`,
    receipt and files checked). Then, with a `PATH` where no `python`,
    `python3`, `py` or `pip` resolves (and no `PYTHON*` variable):
    `--selfcheck` must exit 0 with `"fts5": true`; a headless launch on
    `127.0.0.1:8765`; the assistant probed with curl (sign-in page,
    sign-in with the admin key read from its file, setup wizard form,
    `/v1/livez`; `probe.sh`); stop (SIGTERM on macOS, graceful shutdown
    checked); uninstall (`msiexec /x`; bundle removed and receipt
    forgotten), the user data kept. Logs uploaded as
    `install-test-logs-<OS>`.
  - *Workflows.* `desktop-package.yml` runs on pull requests touching the
    desktop app (`app/desktop.py`, `packaging/desktop/`,
    `scripts/desktop/`, `pyproject.toml`…) and on demand, reads no secret
    and signs nothing; `release.yml`'s `desktop` job runs the same steps
    and its pull-request paths now include the desktop files. Runners
    pinned (I-24): `windows-2025`, `macos-15`, and `ubuntu-24.04` in
    `ci.yml` too (a gate `release.yml` calls). Artefacts:
    `silene-<v>-preview-windows-x64.msi`,
    `silene-<v>-preview-macos-arm64.pkg`; the bundle requires both. The
    signing steps of L7-c are unchanged and still gated by their secrets
    (I-25 moves them out of `desktop` in a later step).
  - *Launcher.* `app/desktop.py` backs up before migrating at start, like
    `silene run` (I-12): a failed migration is restored and the start
    refused with the reason (dialog, or stderr when headless); a running
    instance refuses it. The server is `app.main:app` with its lifespan,
    so a restore marker (I-19) suspends the publication before the first
    request; `proxy_headers=False` as in `silene run`. A server that does
    not start (lifespan refused) no longer opens a window on a dead
    address. New options: `--selfcheck` (`silene selfcheck --json`),
    `--headless` or `SILENE_DESKTOP_HEADLESS=1` (no window, dialog or
    one-time link), `--port` (refused when busy).
  - *Docs.* INSTALL, *Desktop bundle* rewritten (technical-evaluation
    preview, unsigned; tested runners; per-user MSI; SmartScreen and
    Gatekeeper bypass, knowingly; data kept on uninstall; options) and
    *Release dry run* (dispatch before tagging, I-24); README;
    `docs/signing.md`; `docs/first-launch.md`; plan, *Écarts L7-d*.

- **Conformant publication chain (L7-e, part 1).** Decisions I-20, I-21,
  I-22, I-23, I-25, applied in the order of I-30. Tests:
  `tests/security/test_v1_l7e_publication.py` (new; the scripts run
  against fakes of `gh`, `cosign`, `skopeo`, `docker` and GitHub's
  documented answers in `tests/fixtures/github/`),
  `test_v1_l7c_release.py` and `test_v1_l7d_desktop.py` rewritten where
  the decisions name them. The signed and publishing paths have not run:
  they need the `release` environment, the signing accounts and a tag.
  - *No secret in `desktop` (I-25, I-30).* The `desktop` gate always
    builds and tests unsigned installers and reads no secret: the
    `SIGN_MACOS`/`SIGN_WINDOWS` variables, the macOS keychain, notary and
    `--identity` steps and the Windows Authenticode step with its PFX
    certificate secrets are gone from it. It exposes the `artifact-id` of
    the Windows installer it uploaded.
  - *Protected `release` environment (I-22).* `publish-image` and
    `github-release` become one `publish` job (`contents`, `packages`,
    `id-token`, `attestations` in write). `publish`, `sign-windows` and
    `sign-macos` alone carry `environment: release`; no other job reads a
    secret, and `publish` reads only `GITHUB_TOKEN`. On a publishing run,
    `plan` (now with `actions: read`) runs
    `scripts/release/check-environment.sh` before any job names the
    environment: it fails, naming the setting, when the environment is
    missing, has no required reviewer, or does not restrict its
    deployments. A `gates` job succeeds only when every gate did; the
    signing jobs and `publish` start after it. The run summary announces
    the approvals.
  - *Transient draft (I-21).* `scripts/release/github-release.sh`
    replaces `softprops/action-gh-release`: the release is created as a
    draft with its files, downloaded again by its id into an empty
    directory and checked (same file list and bytes as the bundle, every
    Sigstore bundle verified with the identity pinned on the tag,
    `sha256sum --strict -c SHA256SUMS`), then published by the same job
    as its last step, pre-release per the version, *latest* for a final
    version only.
  - *Tag push only, idempotent re-run (I-20).* The `dry_run` input is
    removed: `workflow_dispatch` has no input and never publishes, and
    `plan.sh` no longer reads `DRY_RUN` (publish only for a pushed tag).
    `publish` and the signing jobs require `github.event_name == 'push'`.
    Re-running the failed jobs of a tag run is idempotent: a published
    release for the tag stops `publish` before anything is pushed
    (`preflight`); `scripts/release/registry-state.sh` skips the push of a
    version already in the registry with the verified digest and refuses
    another digest; drafts left by a failed attempt are deleted and
    recreated. The image and blob signatures are verified against this
    very tag's identity.
  - *Strict TST-19 (I-23).* `plan.sh` finds the previous release among the
    published final releases of the reference repository
    (`maribakulj/mini-GLAM-API`, image `ghcr.io/maribakulj/silene`), not
    among git tags or the run owner's releases, and outputs it with its
    signing identity; TST-19 is skipped only before the first release.
    `docker-e2e.sh` pulls `PREVIOUS_IMAGE` in three spaced attempts, then
    fails with the likely causes, and with the new `PREVIOUS_IDENTITY`
    verifies it with `cosign verify` by registry digest before running
    that digest; `release.yml` no longer sets `PREVIOUS_REF` (kept for
    `ci.yml`'s upgrade from `main`). `scripts/release/previous-archive.sh`
    downloads the previous archive, `SHA256SUMS` and its Sigstore bundle,
    verifies the signature then the sum, and fails when any is missing.
  - *Signing jobs (I-25).* `sign-windows` (Ubuntu) submits the
    `desktop-Windows` artifact the gate tested to SignPath
    (`SignPath/github-action-submit-signing-request` pinned by commit,
    v3.2; organization, project and policy in variables,
    `SIGNPATH_API_TOKEN` in the environment), checks that an Authenticode
    signature came back and uploads the signed MSI; it runs only when
    `vars.SIGNPATH_PROJECT_SLUG` is set. `sign-macos` (macOS, when
    `vars.MACOS_SIGNING == 'developer-id'`) builds the app again, then
    imports the Developer ID certificates, packages with `--identity`
    and the new `--installer-identity` (`APPLE_INSTALLER_IDENTITY`),
    notarizes, and checks the signature, the stapled ticket and
    Gatekeeper. `install-test-windows-signed` (Authenticode `Valid` and
    timestamped) and `install-test-macos-signed` rerun the L7-d install
    test on the signed installers, with no secret. `publish` swaps the
    signed installers in under the same names, recomputes and verifies
    `SHA256SUMS`, then attests and signs; the release notes say for each
    installer whether it is signed. `plan` freezes the choice
    (`sign_windows`, `sign_macos`) and refuses inconsistent variables.
    Reference copy of the SignPath artifact configuration:
    `scripts/release/signpath-artifact-configuration.xml`.
  - *Docs.* `docs/signing.md` rewritten (no signing secret at repository
    level, the `release` environment and its approvals, the publish
    sequence, SignPath for Windows, Developer ID in `sign-macos`,
    variables); INSTALL, *Verifying a release* (approval, draft, signed
    installers), *Release dry run* (dispatch before tagging) and the new
    *Re-running a release*; README; plan, *Écarts L7-e*.

- **Linux workstation, licence, desktop cookie and display (L7-e, part
  2).** Decisions I-26, I-27, I-28, I-29. Tests:
  `tests/security/test_v1_l7e_desktop.py` and
  `tests/security/test_v1_l7e_workstation_license.py` (new);
  `test_v1_l7d_desktop.py`, `test_v1_l0bis.py`,
  `test_sprint21_windows_polish.py` and `test_v1_l7a_server_archive.py`
  adjusted to the stoppable server and the new script.
  - *Linux workstation (I-26).* No Linux desktop package: the
    workstation path is the server archive in user mode. The
    `server-archive` workflow (a release gate) runs the new
    `scripts/server-archive/test-user-mode.sh` in the same containers as
    the offline install (Ubuntu 22.04 and 24.04, Debian 12, Rocky Linux
    9; x86_64 and aarch64): an ordinary account extracts the archive in
    its home, `bin/silene selfcheck --json` with no Python on the `PATH`
    reports `"fts5": true`, `bin/silene start --no-browser --port 8765`
    serves and `scripts/desktop/probe.sh` signs in with the key file
    `start` names, Ctrl+C stops it, and nothing under `/etc`, `/opt` or
    `/var/lib` nor in the extracted archive has changed. The test found
    one gap, fixed: without `/etc/silene/silene.env`, `bin/silene` used
    the current directory as `SILENE_HOME` (the lock file and the data
    landed in the extracted archive); it now uses
    `${XDG_DATA_HOME:-~/.local/share}/silene`, like `silene-desktop` on
    Linux. INSTALL, *Linux workstation*; first-launch (Linux); README
    (artifact table); the site's Linux card.
  - *Apache-2.0 everywhere (I-27).* `LICENSE` grants the rights;
    `[project]` now declares `license = "Apache-2.0"` and
    `license-files = ["LICENSE"]` (PEP 639, `setuptools>=77` in
    `[build-system]`; the lockfiles are unchanged), the image label
    `org.opencontainers.image.licenses` says `Apache-2.0`, the image
    carries `/usr/share/doc/silene/LICENSE` (checked by `docker-e2e.sh`
    with the installed package's `License-Expression`), the server
    archive carries `LICENSE` at its root, and the `wheel` job of
    `release.yml` checks `License-Expression: Apache-2.0`,
    `License-File: LICENSE` and the file in the wheel. CONTRIBUTING,
    the site and the README *License* section name the Apache License
    2.0. The dated audit is not rewritten.
  - *Desktop session cookie (I-28).* `app/auth/session_cookie.py`
    decides the `Secure` attribute of the admin session cookie
    wherever it is set or cleared (sign-in, one-time link, sign-out,
    rotation): it is left out only when the process is the desktop
    launcher's (an in-memory flag on the container that `app.desktop`
    alone sets, before uvicorn starts, never read from a variable or the
    configuration), the server listens on and was reached on a loopback
    address, the request passes I-17's loopback exception (loopback
    `Host` and raw peer, no relay header), no `network.public_base_url`
    is declared and `SameSite` is `strict` or `lax`. `launch` refuses a
    host that is not a loopback literal (`0.0.0.0`, `localhost`…).
    `probe.sh --desktop` (macOS) and the Windows install test check the
    sign-in's `Set-Cookie` (`HttpOnly`, `SameSite=Strict`, no `Secure`);
    without `--desktop`, `probe.sh` requires `Secure`. New launcher
    option `--webview-check`: the real window on the one-time link,
    checked by `evaluate_js` (page path, the wizard's form), one JSON
    line that never holds the link, exit 0 or 1; it runs in the install
    tests of the `desktop` gate and `desktop-package.yml`
    (`macos-15`, `windows-2025`), and a window that cannot open fails
    it.
  - *No window, no dialog (I-29).* The windowed launcher's uvicorn now
    runs as a `uvicorn.Server` it can stop. When neither the window nor
    a dialog can be shown, it logs `desktop_no_display`, writes on
    `sys.__stderr__` that nothing is served, with
    `silene-desktop --headless` and where the admin key is (never the
    link), stops the server, frees the instance lock and exits with
    `3` (`EXIT_NO_DISPLAY`). macOS: the `osascript` dialog counts as
    shown once started, and stays on screen past 10 s; Windows: a
    `MessageBoxW` that returns 0 is a failure. Exit codes 1, 2 and 3 in
    INSTALL and first-launch.
- **L7 review fixes.** The independent review of lot L7, item by item.
  Tests: `tests/security/test_v1_l7_review_update.py`,
  `test_v1_l7_review_install_sh.py` (install.sh sourced and run with its
  privileged steps stubbed), `test_v1_l7_review_release.py`, additions
  to the L7-b network, L7-d and L7-e desktop tests;
  `scripts/server-archive/test-systemd.sh` now runs a pending migration,
  a new version that cannot start and both rollbacks under systemd.
  - *Assisted update.* `update apply` reads `update migrate` strictly:
    only the codes that guarantee unchanged data restart the previous
    version; a migrate killed or crashing after announcing its backup
    (`{"status": "backup_taken"}`, printed before the first step) is
    restored by `apply`, without one the service stays stopped (exit
    3). The new systemd unit is installed by `apply` once the migration
    succeeded (`--unit-file`, `--unit-path`; atomic rename,
    `daemon-reload`), the old one put back before the previous version
    restarts; a new version whose start fails (Type=exec) is rolled back
    like an unhealthy one (`start_failed`). The health check brackets
    IPv6 literals, probes a wildcard listener over the loopback, names
    the declared public host in `Host` off the loopback, and never
    raises. Contract `silene-update` version 2.
  - *Restore.* `update migrate` and `update restore` read only
    `storage.sqlite_path` from the raw YAML (a leftover `proxy:` block no
    longer crashes them); an unreadable file is a JSON
    `update_config_unreadable`. `update restore` writes the publication
    marker before any file (a marker it cannot write restores nothing,
    exit 4) and reports a placement error as `update_restore_failed`.
    New `update mark-restored`.
  - *install.sh.* `--rollback` takes the most recent upgrade between the
    two versions, report or copy: a newer report without a backup puts
    nothing back, never an older copy; a pre-upgrade copy put back is
    marked with the previous version's `update mark-restored` (I-19),
    and the rollback stops when the mark fails. The exit code of `update
    apply` is read with its report's `status`: any other pair is an
    unknown state, never "data restored". The archive is checked against
    its manifest before its CLI runs as root; old copies are pruned as
    `silene`; the functions can be sourced (tests).
  - *Network.* `Via` is a relay header (the loopback exception no longer
    admits a request relayed by Apache or Varnish); every
    `X-Forwarded-For` line is read, in order, right to left.
  - *Desktop.* The headless launcher maps a server that did not start to
    exit 1 (uvicorn's own 3 collided with "no display"). The macOS
    dialog reads its script on stdin (the link never in `ps`), with
    AppleScript quoting; an `osascript` that fails at once is not shown
    (I-29 applies). `--webview-check` bounds each web-view call, reports
    the last error of `evaluate_js` and the window's events, falls back
    to `run_js` (same DOM check, no bridge), and adds what the
    in-process server served (one-time link, wizard with the session
    cookie, stylesheet, loopback) as evidence, not as a verdict.
  - *Release chain.* `latest` (image and GitHub release) follows the
    highest published final version (`github-release.sh latest`), not the
    last one published. Every `cosign verify`/`verify-blob` (workflow,
    scripts, INSTALL) pins `--certificate-github-workflow-trigger push`.
    Every action of `release.yml` is pinned by commit; Briefcase and its
    dependencies are installed by hash
    (`scripts/desktop/briefcase-requirements.txt`), the proxy-tools sdist
    built by hash without build isolation. The `wheel` job installs `build` and its
    dependencies by hash (`scripts/release/build-requirements.txt`), without
    an unpinned `pip` upgrade. `docs/signing.md`: the tag
    ruleset and the protection of `main` the maintainer must set.
  - *Kubernetes.* `deploy/k8s/silene.yaml` runs
    `ghcr.io/maribakulj/silene:<this version>`, not
    `mini-GLAM-API:latest`.

### V1 conformity, lot L2-S: Solr

Plan [docs/plan-v1.md](./docs/plan-v1.md) L2-S; decision D-7. Tests:
`tests/security/test_v1_l2s_solr.py`, `tests/security/test_v1_l2s_fuzz.py`,
`tests/real_backend/test_fuzz.py`, `tests/security/test_v1_l2_contracts.py`,
`tests/security/test_v1_l2s_registry_wizard.py`,
`tests/security/test_v1_l2_detection.py`, `tests/security/test_v1_l2_registry.py`,
and the real-backend suite on Solr 9.11.0 and 10.1.0.

- **Solr adapter (L2-S-a).** New `backend.type: solr`
  (`app/adapters/solr/`): `backend.url` is the Solr server without
  `/solr`, `backend.index` the core (standalone) or collection
  (SolrCloud); Solr 9.x and 10.x. Read-only (`GET` then; searches are
  `POST` since the review fixes below). Silene fixes
  `defType=edismax`, `qf`, `q.op=AND`, `mm=100%` and `uf=-*`; the public
  text is escaped word by word (operators, quotes, wildcards, local
  params `{!` and `field:` reach Solr as plain words; phrase search is
  not supported) and no Solr parameter is ever taken from a request.
  Publication scope, filters and flags are `fq` clauses with the `term`
  parser, one value per clause (several values: a `bool` of `term`
  clauses by parameter reference); date filters are ranges Silene
  builds; facets use the JSON Facet API; every sort ends on the
  tie-breaker. Solr has no result window: Silene applies its own,
  10 000, reported as `max_depth` and refused before sending
  (`400 unsupported_operation`). The OAI-PMH harvest pages with
  `cursorMark` on (datestamp, tie-breaker, uniqueKey), never with a deep
  `start`. Capabilities and field scan come from the schema API and
  Luke; detection, health, readiness, sources and alias layout from the
  admin APIs; errors are classified into the seven connector kinds, and
  a `partialResults` answer is `unavailable`, never a short page. A URL
  ending in `/solr`, an unsafe core name and `auth.mode: api_key` are
  refused at configuration time. The shared HTTP layer (retries,
  timeouts, auth, client lease) moved from the Elasticsearch adapter to
  `app/adapters/http_engine.py`, unchanged.
  The real-backend suite is engine-neutral: a per-engine harness
  (`tests/real_backend/_engines.py`) creates, seeds and drops the test
  indices or cores (Silene never writes to an engine), and every test
  either runs on every engine or names why it is engine-specific. CI
  runs it on `solr:9.11.0` and `solr:10.1.0` (standalone,
  `--user-managed`) with the configset `tests/real_backend/solr/configset`.
  The registry profile (qualification and ranges), the support level
  (D until then) and the wizard are lot L2-S-b.
- **Registry, detection, levels, checks and wizard (L2-S-b).** The Solr
  profile names the `solr` adapter and is **certified** on 9.11.0 and
  10.1.0 (CI jobs *Integration (Solr 9.11)* and *(Solr 10.1)*, synthetic
  records and canaries, 2026-12-15), with closed ranges `9.11 ≤ v < 10`
  and `10.1 ≤ v < 11`; a test ties the tested versions to the
  `solr:X.Y.Z` images of `ci.yml`. A Solr in range is level B (an engine
  caps at B); 8.x, 9.10, 10.0 or 11 is C; a refused system information is
  D. Detection requires the whole shape of `/solr/admin/info/system`
  (`responseHeader.status` 0, `mode`, `solr-spec-version` and
  `lucene-spec-version`): the corpus gains recorded Solr 9.11 and 10.1
  answers, Solr 8 (recognised, then `unsupported`) and eight negatives (a
  search answer, a core list, the admin page, an error envelope, foreign
  Lucene keys, lookalikes), still with zero false positives. The
  capability check reads Solr's own terms: a sort, the tie-breaker or the
  OAI datestamp on a multi-valued field is blocking (Solr 9 and 10 would
  sort on min/max silently); sorts and facets need docValues or an
  indexed, uninvertible, untokenized field (`solr_not_sortable`, with a
  Solr message); filters and the visibility predicate need an exact
  (untokenized) field, docValues or not. The engine wizard offers Solr,
  refuses an address ending in `/solr` (with the corrected one) and an
  API key in plain words, records the system information as registry
  evidence, names the core or collection and lists the cores at the scan;
  discovery probes `localhost:8983` at `/solr/admin/info/system` and now
  spends the CON-03 budget (requests, concurrency, timeout, deadline).
  `silene check-backend` prints the engine and version and fails on an
  unsupported one; the terminal hints name Solr. The strict expected
  failure of the real suite on the Solr level is gone.
- **Fuzzing TST-11 / SEC-12 (L2-S-c).** A seeded corpus of hostile
  inputs (`tests/_fuzz.py`: local params `{!`, macros `${`, `$param`
  references, qualifiers, wildcards, operators in every case, `&`, `=`,
  `#`, `%00`, `%26`, control characters, bidirectional marks, Unicode
  spaces, astral characters, long strings) goes through search, facets,
  suggestions, records, OAI-PMH arguments and request ids. Behind a
  mocked Solr (`tests/security/test_v1_l2s_fuzz.py`) every request sent
  is re-parsed independently: `GET` only, Silene's parameter names only,
  fixed parameters once and unchanged, the user text in `q` only, fully
  escaped and unchanged once unescaped, filter values only after a
  `{!term f=...}` block, `$` references to `silene_q*` only, the scope
  on every search, no 5xx. On the real engines
  (`tests/real_backend/test_fuzz.py`, Solr 9.11 and 10.1, Elasticsearch
  8.15, OpenSearch 2.19) no canary or private record comes out, a record
  answers only under its own id, and no error is a 5xx or
  `backend_rejected_request`; on Solr, `debug=query` shows user text
  parsed as plain terms on the approved fields and every filter value as
  one literal term. Two fixes: Solr expanded `${name}` and
  `${name:default}` macros in every parameter, so `/v1/records/${x:pub-0}`
  answered record `pub-0` under an id that is not its own and a filter
  value `${silene_q0}` made Solr refuse the query (a 502): Silene now
  sends `expandMacros=false`, and its facets travel in the `json`
  parameter (`{"facet": ...}`), since Solr reads the `json.facet`
  shorthand only with macro expansion on; a query string over Jetty's 8 KiB (many
  long filter values, within Silene's limits) was a `502
  backend_rejected_request` and is now the caller's `400
  unsupported_operation` (superseded by the review fixes below).
- **L2-S review fixes.** Tests: `tests/security/test_v1_l2s_review.py`,
  the read-only invariant `tests/_solr_wire.py`, and new real-backend
  tests on Solr 9.11 and 10.1 (and, engine-neutral, Elasticsearch 8.15 and
  OpenSearch 2.19). (1) Searches are now `POST /solr/<core>/select` with
  a form body (`application/x-www-form-urlencoded`, the same
  parameters, `json` facets, `cursorMark` and `expandMacros=false`
  included); probes (schema API, Luke, admin information and status)
  stay `GET`. Jetty refused request lines over 8 KiB: ten filter values
  of 256 accented letters, fifty of 256 ASCII letters, or a publication
  scope of about a hundred collections made every search, facet, record
  and OAI request fail; they are served now on every engine. The only
  size limits left are Solr's form body (`formdataUploadLimitInKB`, 2 MiB
  by default; the widest public query stays far below) and
  `maxBooleanClauses` (1024 terms per query; thirty collections of fifty
  values exceed it): either is a `400 unsupported_operation` with a
  neutral message (a `414` or `431` is no longer special), and the
  capability check now runs one scoped `rows=0` search on Solr before
  publishing, so a scope Solr cannot serve is a blocking
  `scope_too_large` issue instead of a publication that fails
  everywhere. The fuzz invariant is "read-only": `GET` for probes, `POST`
  only to `/select` with no parameter in the URL, never `/update` nor a
  writing admin action. (2) A real-backend test already pins that
  `/v1/records/${x:pub-0}` is a 404 and a `${x:book}` filter matches
  nothing; D-7 records `expandMacros=false` as a precision. (3) A
  `cursorMark` over 1024 characters (an 800-character ARK or URI) broke
  the harvest with `502 invalid_data`: the cap is now
  `MAX_CHECKPOINT_TEXT` (1200, `app/connectors/contracts.py`), what a
  resumption token still carries at its widest; the token's payload may
  use all of its 2048 characters, and a longer position (two long sort
  values: a tie-breaker apart from the uniqueKey) fails with a typed
  `500 invalid_configuration` naming the cause, as does any token
  Silene would refuse, rather than a list that breaks at its second
  page. (4) The adapter's own identification (level check,
  `check-backend`, wizard) requires the whole shape detection requires.
  (5) Without `config-read`, the alias layout is "not verified" and the
  health reports the core's readiness with a note, instead of failing
  the capability check. (6) The docs no longer say Solr facets a text
  field as empty: it facets it by its words. (7) Suggestions on an
  untokenized Solr field are a literal prefix of the whole value (the
  `prefix` parser), as `match_phrase_prefix` on an Elasticsearch
  `keyword`; on tokenized text the words of the prefix are all required,
  not necessarily adjacent. (8) Terms facets ask `refine: true` (exact
  counts across SolrCloud shards). (9) Field names, harvest bounds, date
  bounds and cursors are matched whole (`fullmatch`): a trailing newline
  is refused. (10) Collection names read from `LISTALIASES` are checked
  as Solr names before they reach a URL; an invalid one leaves the alias
  "not verified".

### V1 conformity, lot L4: Omeka S vertical slice

Plan [docs/plan-v1.md](./docs/plan-v1.md) L4; spec V1 §7.1-7.2 (MAP-01,
MAP-02, MAP-04). Tests: `tests/security/test_v1_l4_omeka.py`,
`tests/security/test_v1_l4_mapping.py`, `tests/security/test_v1_l4_wizard.py`.

- **Omeka S connector (L4-b).** New source kind `omeka_s`: the base
  URL of an Omeka S site, read anonymously through its REST API
  (`app/sync/omeka.py`). Items are paged with `page`/`per_page` sorted
  by id (Omeka S ignores `offset`/`limit`, found on a real instance),
  every page must carry `Omeka-S-Total-Results`, and a read whose pages
  do not add up to it fails (`409 source_changed`; see the review fixes
  below for withdrawals). A synchronisation is
  `full` or `rebuild` only (`400 full_only`: Omeka S does not date its
  deletions). Only public values are read; `o:title`, which can show a
  private first title, links to other resources, media and thumbnails
  are never read. Detection confirms Omeka S by its `Omeka-S-Version`
  header and the shape of `/api/items` (registry profile `omeka-s`,
  mapping profile `omeka-s-dcterms-v1`, shipped with the package).
- **Qualification harness (L4-a).** A synthetic, seeded, CC0 data set
  (`scripts/qualification/make_dataset.py --seed 20261214`, 240 records
  of which 88 carry `SILENECANARY` markers in private places), scripts
  that install Omeka S 4.2.1 and 4.1.1 on PHP and MariaDB and populate
  them, fixtures recorded from both instances
  (`tests/fixtures/omeka_s/`) and the `qualification` workflow that
  runs the qualification suite against both versions.
- **Qualification suite (L4-e).** `tests/qualification/omeka_s`, run
  by the `qualification` workflow against Omeka S 4.2.1 and 4.1.1:
  detection, a full synchronisation storing exactly the public items,
  a canary sweep of every public surface and of the store (TST-07,
  TST-21), a visibility toggle at the source (TST-08), deletions at the
  source (TST-16, `SILENE_QUAL_DESTRUCTIVE=1`) and a resumed
  synchronisation; a JSON report per version (`SILENE_QUAL_REPORT`).
- **Omeka S certified 4.1 ≤ v < 4.3.** The first CI run of the
  qualification workflow passed all six tests on 4.2.1 and 4.1.1, TST-16
  included: the registry lists both as tested versions, and a test ties
  them to the workflow matrix. The workflow's paths are now set in a step
  (GitHub refuses the `runner` context in a job's `env`).
- **Mapping proposal by sample (L4-c, MAP-01, MAP-02).** `app/mapping/`:
  `POST /admin/v1/imports/{id}/proposal?limit=` reads a bounded sample
  of an OAI-PMH or Omeka S source (100 records, up to 500) the way a
  synchronisation reads it (same parsers, anonymous Omeka S client,
  private values dropped by `flatten_item`), without writing, logging or
  keeping it; a file source answers `409 sample_unavailable` (Silene
  keeps no uploaded file). Each field path is profiled: types, presence,
  absent / empty / `null`, cardinality, distinct values, three examples
  of 80 characters at most, and value patterns (dates such as `1850?`,
  `ca. 1700` or `[18..]`, timestamps, URIs, ARK, ISBN, ISSN, DOI,
  language codes). A rule is proposed per public field: from the
  registry mapping profile first (`profile_verified`, or `absent` when
  its path holds no value in the sample), otherwise from names (French
  and English synonyms) and values together (`strong_heuristic` when
  both agree; `ambiguous`, with nothing prefilled and the alternatives
  listed, when several paths match or only one kind of evidence does;
  `absent`). Categories with their reasons, no probabilities.
- **Preview before activation (MAP-04).** The proposal maps the sample
  through a candidate configuration (the proposed fields approved for
  display in the candidate only): up to 10 before/after pairs, records
  outside the published scope shown as `excluded` without their content
  (and left out of the field profile),
  and a report of the records that fail (each caught, never a 500),
  empty identifiers, identifier collisions and paths of mixed types.
- **Applying a proposal.** `POST /admin/v1/imports/{id}/proposal/apply`
  takes the operator's rules (`{"fields": {public_field: rule}}`),
  checks them on a fresh sample and applies them through `apply_config`.
  It replaces `mapping` and never touches `publication.fields`: the
  response lists the mapped fields not yet approved for display. An
  unknown field, an invalid rule, a required field reading nothing in
  the sample or a configuration left invalid answers
  `422 mapping_invalid`.
- **Omeka S assistant (L4-d, spec V1 §5).** `/admin/ui/setup/omeka`,
  linked from the setup wizard, in English and French: *address* (the
  site, a public site under `/s/<site>` or its `/api`, checked by the
  registry's anonymous, bounded detection; anything but a confirmed or
  probable Omeka S answers `422 not_omeka_s` and sets nothing up),
  *information to show* (the first time: mirror mode unpublished, the
  anonymous API declared as the public scope, the `omeka-s-dcterms-v1`
  profile, nothing approved for display, one `omeka_s` source; then the
  L4-c proposal on a fresh sample with records before and after, and
  only the ticked fields mapped and approved, in one `apply_config`),
  *copy* (a full synchronisation job on a self-refreshing page, a
  failure shown in plain words with *Run the copy*) and *publication*
  (private by default, partners or public, once the copy matches the
  configuration: `409 sync_pending`, `409 mirror_empty`). It never
  replaces a publication served from an engine
  (`409 publication_in_service`) nor takes over other sources
  (`409 other_sources_declared`). Logic in `app/admin_ui/omeka_wizard.py`,
  routes in `app/admin_ui/omeka_routes.py`; `apply_mapping` takes the
  operator's approvals optionally, so rules and approvals apply as one
  candidate. INSTALL.md: installing Silene locally in front of an
  Omeka S site.
- **L4 review fixes.** A full Omeka S run never withdraws a record still
  public at the source: an item deleted during the read shifts the next
  pages and one item went unread; each published record a run did not
  read is now asked for again by id (`id[]=`, 50 per request, found on
  Omeka S 4.1.1 and 4.2.1) before activation, and one the API still
  shows anonymously joins the new generation (at most 100,000 checked
  within an hour, else the run fails and withdraws nothing; a resumed
  run does not read its pages again). The item read no longer fails when
  the count moves (busy sites); it still fails when its pages do not add
  up to the last count, and the item sets and classes must not move.
  Omeka S values are read by their shape (`@id`: a URI, `@value`: a
  literal), so Custom Vocab URIs, Value Suggest free text and
  `valuesuggestall:` values are no longer dropped; any value with a
  `value_resource_id` still is. Detection probes `/api/items?per_page=1`
  (Omeka ignores `limit`) and judges a list cut at the probe's 256 KiB
  cap on its first item, or on `Omeka-S-Version` when that item was cut.
  A mapping sample has one 120 s deadline for all its requests and
  `Retry-After` waits, and reads only the item sets and classes its
  items refer to, by id. An `omeka_s` source's address is normalised
  (`…/api`, `…/api/items` cut back) and refused with credentials, a
  query string or a fragment (`422` admin API, `400` imports page).
  `SPECS.md` §24.2 documents `backend_unavailable` as `502` for a
  source read by an import or a sample. The qualification workflow also
  runs on changes to the sync, the store, the mapping, the mirror
  adapter, the public API and the Omeka S assistant. The recorded-fixture
  tests now assert what Omeka S hides anonymously (a private value,
  media, link or item set absent from the answer) instead of a canary
  those answers never held.

### V1 conformity, lot L3: the store Silene owns

Plan [docs/plan-v1.md](./docs/plan-v1.md) L3; decisions D-1, D-2, DP-9,
I-4 to I-8 and I-14 in [docs/decisions-v1.md](./docs/decisions-v1.md).
Tests: `tests/security/test_v1_l3_store.py`, `tests/security/test_v1_l3_mirror.py`,
`tests/security/test_v1_l3_jobs.py`, `tests/security/test_v1_l3_sync.py`.

- **Mirror store (L3-a, decision D-1).** `app/store/`: one SQLite file,
  `SILENE_HOME/data/mirror.sqlite3` (`SILENE_MIRROR_DB_PATH` to move
  it), 0600 in a 0700 directory, WAL, incremental auto-vacuum, foreign
  keys. Its schema is versioned by `PRAGMA user_version`: forward
  migrations, each atomic; a newer schema is refused. Generations are
  invisible until a single transaction activates them and retires the
  previous one, whose rows are purged in batches; public reads use
  read-only connections. SQLite 3.37+ with FTS5 is required (explicit
  error otherwise), one process per `SILENE_HOME` (instance lock on
  `silene.lock`), and a home on a network share (NFS, SMB, sshfs, AFP,
  Windows remote drive) is refused. New command `silene selfcheck
  --json`.
- **Mirror adapter and writer (L3-b).** `MirrorWriter` (the store's
  `OwnedIndexWriter`) receives the public projection only, indexes the
  fields the publication approves, and writes a page, its deletions and
  its checkpoint in one transaction dated with its start time (DP-9).
  Invalid records and a `public_id` held by another record go to
  quarantine (identifier, code, field path; never the content; 10 000
  per generation), never overwrite. A tombstone is written only for an
  identifier an activated generation served (I-7), on deletion in place
  or when a full replacement no longer holds it. `MirrorAdapter` reads
  the active generation only: the scope as exact-value clauses (an
  unknown field matches nothing), text as quoted words ANDed with no
  FTS5 operator (at most 32), `bm25` ranking with a stable tie-breaker,
  exact totals and facets, prefix suggestions by frequency.
- **Job executor (L3-c, spec V1 §10.2, decision I-4).** One worker thread
  runs one write job at a time for the instance; jobs persist in the
  state database (migration 15) through `queued`, `running`, `paused`,
  `validating`, `ready`, `activated`, `failed` and `cancelled`, with
  counters, checkpoint, at most 20 errors (never record content) and a
  partial-success flag. Pause and cancel are cooperative, between two
  pages; a job found running at start-up becomes `failed (interrupted)`
  and resumes at its checkpoint. A failed activation leaves the job
  `ready`. New endpoints `GET /admin/v1/jobs[/{id}]` and `POST
  /admin/v1/jobs/{id}/pause|resume|cancel|activate`. One executor
  lives as long as the process: a configuration reload no longer
  rebuilds it (which marked the running job interrupted and could run
  it twice), and the start-up recovery runs once; moving the state
  database while a job is unfinished answers `409 jobs_unfinished`.
  Stopping Silene pauses the running job; activating waits 5 s at most
  for a running job (`409 executor_busy`); an interrupted job can be
  cancelled. A source with an unfinished job, or an interrupted
  `full`/`replace`/`rebuild` that can resume, takes no other one: run,
  upload, scheduler, maintenance and delete (API and UI) answer
  `409 source_busy`, the check and the submit or deletion under one lock
  shared with the scheduler. An uploaded file is removed when its job
  ends, when it cannot be queued, and when the job is found interrupted
  at start (`failed (upload_interrupted)`, not resumable: upload it
  again). Tests: `tests/security/test_v1_l3_jobs_review.py`.
- **Synchronisation into the store (L3-d, decisions D-2, I-5 to I-8).**
  Imports are no longer frozen: with `backend.type: mirror` (L3-e1;
  `mirror` block: `max_records` 300 000, `visibility_max_age_hours` 24,
  `overlap_seconds` 300, `page_size` 200), `POST
  /admin/v1/imports/{id}/run` and the UI *Run now* queue a `mirror_sync`
  job (`202 {"job_id"}`), and the scheduler queues due sources. OAI-PMH:
  `full` builds a new generation, `incremental` harvests in place from
  the last harvest minus an overlap (a day at day granularity);
  `deleted` headers delete (and the documents an EAD record produced);
  `Retry-After` honoured up to 120 s, five times; a repeated resumption
  token stops the harvest; `badResumptionToken` answers
  `bad_resumption_token`. Files: `POST /admin/v1/imports/upload` takes
  the raw body (200 MiB, `413 payload_too_large`) and an explicit mode,
  `replace` or `upsert` (keeps what the file omits; a record it now
  marks out of the public scope is deleted, as in every mode), for a
  declared file source
  (L3-e5; formats `csv`, `dc_xml` new, `marcxml`, `marc`, `lido`, `ead`); the file is kept 0600 under
  `SILENE_HOME/tmp` only until the job ends. Each record is projected
  before it is stored: outside the visibility predicate (unknown: deny)
  or every collection it is not stored (and deleted if it was), only
  display-approved fields are kept, unmappable records count as
  invalid; an undeclared visibility refuses the job. An empty full
  result never unpublishes (`empty_generation`); `mirror.max_records`
  bounds the store (`mirror_full`). `import_runs` is gone (migration
  16): a source's history is its jobs (`GET /admin/v1/imports/{id}/runs`).
- **Public service on the store (L3-e, decision I-15).** `backend.type:
  mirror` replaces `mirror.enabled`: the public API, `readyz` and
  OAI-PMH read Silene's own store and never call an engine; that
  backend takes no URL, index or credentials, and publishing it needs
  an active generation (`409 mirror_empty`). A stored record is read
  back with only the fields the live publication displays, and the scope
  is the published collections. Each generation keeps the fingerprint
  of the projection it was built with: once the publication changes,
  every public read answers `503 publication_rebuilding` until a local
  rebuild (a withdrawal) or a resynchronisation (anything else; a file
  source must be uploaded again) catches up; incremental and upsert jobs
  refuse another projection (`409 resync_required`), and a change in the
  middle of a job fails it (`projection_changed`). Visibility freshness:
  a full synchronisation is queued at 75 % of
  `mirror.visibility_max_age_hours`; past it the publication is
  suspended (`publication_suspended`) and resuming or publishing
  answers `409 visibility_stale` (file sources are exempt).
  `/admin/v1/status` reports each source's state. OAI-PMH on the store:
  `deletedRecord=persistent`, datestamps are commit times that change
  only when the public content does, sets are the published
  collections and each record header names its published sets
  (`setSpec`; a deletion keeps none), deletions are listed in every list
  (sets included), a list waits up to 5 s for a synchronisation still
  committing (`503 store_busy` with `Retry-After` otherwise), and the
  whole endpoint answers 503 while the store must not serve. Every read
  of the store (a search's count, page and facets; an OAI page;
  GetRecord) runs in one read transaction, so an activation or a purge
  in between never mixes two generations; an OAI list is counted on its
  first page only (the resumption token carries `completeListSize`) and
  pages on a `(datestamp, identifier)` cursor per source. Two published
  records sharing an id answer `500 store_corrupt`. `oai.datestamp_field` and
  `oai.direct_completeness_acknowledged` are direct-mode settings. Tests:
  `tests/security/test_v1_l3_serving.py`, `tests/security/test_v1_l3_reads.py`.
- **Sources (L3-e5, decision I-15).** A file is uploaded to a declared
  file source (`POST /admin/v1/imports/upload?source_id=&mode=`), whose
  kind gives the format, MARC flavour and CSV encoding; a file source
  needs no path (new kind `dc_xml_file`), an OAI-PMH source answers
  `409 run_required`. Deleting a source retires its generations and
  leaves a tombstone for each identifier it served; it is refused while
  one of its jobs is unfinished (`409 source_busy`), and maintenance
  retires a generation whose source no longer exists. A `public_id`
  that another source already publishes goes to quarantine
  (`public_id_collision`), on write and at activation: the first
  published keeps it, so a public id has one record at most. Request
  validation errors no longer echo the submitted values.
- **Legacy import entry points removed.** `app.importers.run_import`,
  `run_status`, `ImportDispatchResult` and the `ingest*` functions that
  pushed documents to an engine through a `bulk_index` callable
  (`oaipmh.ingest` with its `iter_records` loop, `lido.ingest_file`,
  `ead.ingest_file`, `marc.ingest_marc_file`, `marc.ingest_marcxml_file`,
  `csv_importer.ingest_csv_file`) are gone. The format parsers stay and
  feed `app/sync`, which writes to Silene's own store; their tests now go
  through `app.sync.harvest` and `app.sync.files`. The page and time
  limits of a harvest (audit P3.9: 10 000 pages, 6 hours) moved to
  `app.sync.harvest.harvest_pages`.
- **Performance run and TST-16 (L3-f, decision I-14).** `python -m app.perf`
  loads a deterministic synthetic catalogue (250 000 records by default)
  into a fresh store, serves it with `uvicorn`, drives it at 5 requests/s
  (cold phase, then warm), and writes a JSON and Markdown report:
  configuration, load time, store size, p50/p95/p99, peak memory, and the
  targets of spec V1 §15.1. New nightly workflow `Performance (nightly)`
  (`.github/workflows/perf-nightly.yml`) keeps the report as an artifact,
  labelled as a GitHub runner measurement. TST-16 scenarios: a full
  synchronisation cut off mid-harvest resumes at its checkpoint with
  honest counters and no duplicate, its half-written generation never
  visible; a repeated incremental changes nothing (same datestamps); a
  tombstone exists only for a served id and goes when the record comes
  back. AGENTS.md: the only write is Silene's own store.
- **Store and synchronisation hardening (L3 review).** A record counts
  as served only while the publication is open (`private`, `partners`
  or `public`): applying a configuration and each job tell the store,
  opening it marks what is visible as served, and only a served id may
  leave a tombstone, so a record written and withdrawn before
  publication leaves no public trace (I-7). A tombstone is kept per
  public id: a record that publishes another identifier leaves one for
  the old id. A new generation's datestamps are settled at activation:
  one kept from the earlier content holds only if the previous
  generation still shows it, so a change made in place while a full
  was built is never dated back. The write watermark holds until the
  commit. A file `upsert` deletes a record the file now marks out of
  the public scope (I-8 refined by I-7). A resumed full, replace or
  rebuild starts from the store's checkpoint, written with the data; a
  local rebuild pages by row id instead of an offset;
  `mirror.max_records` counts every source; the projection fingerprint
  tells `true` from `"true"`; a deleted OAI record's children are found
  by an index range. Indexes `documents(gen_id, datestamp, public_id)`
  and `tombstones(deleted_at, public_id)` serve the OAI cursor.
  The first 250 000-record run found relevance ranking computed by a
  correlated `bm25` subquery (one full-text match per hit, p95 above
  27 s); the store now ranks in the full-text scan (warm p95 88 ms
  simple, 201 ms with facets; `docs/perf/mirror-250k-2026-12.md`).

### V1 conformity, lot L2: connector contracts

Plan [docs/plan-v1.md](./docs/plan-v1.md) L2; arbitrations in
[docs/decisions-v1.md](./docs/decisions-v1.md). Tests:
`tests/security/test_v1_l2_contracts.py`, `tests/security/test_v1_l2_0.py`,
`tests/security/test_v1_l2_levels.py`, `tests/security/test_v1_l2_capabilities.py`, `tests/security/test_v1_l2_aliases.py`, `tests/security/test_v1_l2_snapshot.py`, `tests/security/test_v1_l2_review.py`,
and typed contracts on real Elasticsearch and OpenSearch.

- **Typed connector contracts (L2-a).** Adapters return `SearchPage`
  (documents, total, whether the total is exact, facets), `HarvestPage`
  through `begin`/`next` with opaque checkpoints, and `Capabilities`
  measured on the source (`max_result_window` for ES/OpenSearch). No
  module outside `app/adapters` reads `hits`, `_source` or
  `aggregations` any more.
- **Closed error taxonomy.** Every connector failure is a
  `ConnectorError` of one of seven kinds; a kind fixes its public codes.
  New codes: `backend_access_denied` (502, the source refused our
  credentials), `backend_quota_exceeded` (503, the source answered 429;
  previously reported as `backend_unavailable`) and
  `security_undetermined` (503).
- **Connector registry (L2-b, CON-01/CON-02).** One YAML profile per
  engine, protocol, application and file format in
  `app/connectors/registry/profiles/`, shipped with the package,
  validated at startup by a strict, versioned schema: closed and
  justified version ranges, tested versions with date, CI job and
  dataset. `docs/compatibility.md` is generated from it
  (`python -m app.connectors.registry`); a test fails when it is stale.
- **Detection (L2-c, spec V1 §6.2, CON-03 to CON-05).** Pure detectors
  per registry signature classify a source as `confirmed`, `probable`,
  `protocol_recognized`, `auth_required`, `unsupported` or `unknown`;
  a 401/403 is never evidence of a product, and a tagline or a product
  name in an HTML page is not a signature. Probes are bounded (16
  requests, 4 concurrent, 2 s each, 10 s in all, configurable), carry no
  credentials and follow no redirect. Addresses are normalised (HTTPS by
  default for a remote host, installation sub-path kept, no secret in
  the URL). New admin endpoint `POST /admin/v1/setup/identify`. Zero
  false positives on a corpus of recorded engine roots and negatives
  (`tests/fixtures/detection/`).
- **Support levels A-D (L2-d, spec V1 §2.1, decision I-2).** A pure
  `support_level(detection, entry, capabilities, visibility)` grades the
  source; the single apply path measures it before publishing. D (no
  usable connector, access refused, no visibility proof) is refused, C
  (experimental, out-of-range or unknown version, a capability the
  registry promises missing) is refused unless
  `publication.level_override` acknowledges it. New code
  `support_level_refused` (400). Registry entries declare the
  `capabilities` they promise. The dashboard shows the level, its reasons
  and the generic fallback of a non-certified profile, with a *Check the
  source now* button and a Security zone; a serving publication found at
  D is suspended with `publication.suspension_reason`. New endpoints
  `GET /admin/v1/support-level` and `POST /admin/v1/support-level/check`.
- **Missing capability refused, never answered empty (L2-e, CON-06).**
  Capabilities are measured on the source once per adapter (retried
  after 30 s when it cannot be asked), only once the caller is authorized
  (the instance OpenAPI included) and the request valid, and never while
  nothing is published. A
  capability the source lacks disappears from `/v1/schema` (new
  `unavailable` list) and from `/v1/openapi.json`, which now documents
  this instance's query parameters (sorts, facets, filters, collections
  as enums); a request that needs it answers `400 unsupported_operation`
  with the capability. A page beyond the source's `max_result_window` is
  refused the same way.
- **One frozen state per request (L2-g, decision DP-12, OPS-02).** A
  middleware pins the container's state for every `/v1/*` request;
  `ContainerState` carries its own configuration (`container.config`),
  which request code reads instead of the shared manager. A
  `publication_epoch` moves with any publication change and any key
  status, capability or rotation change; data routes revalidate before
  emitting and answer `503 publication_changed` (`Retry-After: 1`). A
  request leases its adapter; a retired adapter closes when drained, and
  at the latest 30 s after the reload.
- **L2 review fixes.** A least-privilege engine account (no cluster
  `monitor`: 403 on the root) is identified from its indices'
  `index.version.created` (product proven, version a floor) and graded B
  with the version unverified, C past every supported range; a 401 or a
  refused index is D, so revoked credentials suspend a publication
  (decision I-2). A state and its publication epoch are pinned together.
  `/v1/openapi.json` gives the instance contract only past the
  publication gate and never calls the backend for anyone else. A level
  C acknowledgement is stamped with the source and reasons it covers
  (`level_override.source`). An unqualified connector is level C.
  `reassess` suspends only the configuration it assessed (`409
  conflict` otherwise) and runs off the event loop. The wizard refuses
  credentials over clear HTTP before probing, and records the registry
  detectors' verdict as evidence. A fractional discovery budget is
  refused.
- **Aliases over several indices (L2-f, decision DP-10).** The
  publication check reads `GET <index>/_alias` (administration only) and
  returns non-blocking warnings: the alias covers several indices
  (identifier uniqueness across them cannot be verified), some indices
  lack the identifier field, or alias metadata is not readable (403: not
  verified). New adapter probe `alias_layout`.
- **Credentials only over TLS (CON-05).** A backend with credentials on a
  plain `http://` address other than loopback is refused at validation,
  including on a private Docker network. The wizard's *Detect* button
  now probes loopback only; docker-compose names need
  `SILENE_DISCOVERY_HOSTS`.
- **Imports frozen (decision D-2).** Silene no longer writes to the engine
  it reads: `bulk_index` leaves the adapters, `container.ingest` and the
  `imports` configuration block are gone, running a source answers `409
  imports_unavailable`, and the scheduler no longer starts.
  `SILENE_SCHEDULER` and `SILENE_SCHEDULER_TICK_SECONDS` are no longer
  read. Parsers keep their tests; they will feed Silene's own store.
- **Update check opt-in (decision D-8).** `maintenance.release_check`
  (default `false`), with a toggle in the dashboard's *Maintenance*
  card. `SILENE_DISABLE_RELEASE_CHECK` is removed. When on, the request
  carries `User-Agent: Silene` only and is cached for 24 hours; when off,
  `update_available` is `null` (unknown).
- **`/metrics` always protected (decision DP-11).** In every environment
  it needs the admin key or the `SILENE_METRICS_TOKEN` bearer token.
  Example scrape job: `ops/prometheus/prometheus.yml`.
- **OAI-PMH in direct mode (decision DP-9).** Enabling the provider over
  a directly-read engine requires `oai.direct_completeness_acknowledged:
  true`: incremental harvests are complete only if the indexer stamps
  records when they become searchable.

### V1 conformity, lot L1: publication policy

One boundary between the public and the backend (spec V1 §8, plan
[docs/plan-v1.md](./docs/plan-v1.md) L1, decisions D-3 and D-4). Tests:
`tests/security/test_v1_l1_publication.py`, and canary records on real
Elasticsearch and OpenSearch in
`tests/real_backend/test_publication_canary.py`.

#### Changed — read before upgrading

- **A fresh install publishes nothing** (INS-05). The new `publication`
  block starts `unpublished`: every public route but the probes answers
  `503 unpublished` without calling the backend.
- **`publication` replaces** `auth.public_mode`, `allowed_sorts`,
  `allowed_facets`, `allowed_include_fields`, `collection`,
  `query_fields.search_fields`, `query_fields.suggest_field` and the
  profile switches `allow_raw_fields` / `allow_debug_translation`, all
  removed. The block holds:
  - `status`: `unpublished`, `private` (keys with `preview`), `partners`
    (any partner key), `public` (anonymous callers get
    `anonymous_capabilities`, `search` by default) or `suspended`;
  - `scope`: the declared visibility (`field_predicate` or
    `verified_public_surface` with its evidence; any serving status
    needs one, SEC-01) and the collections, each an alias/index or a
    field predicate (D-3);
  - `fields`: per public field, the approved uses `display`, `search`,
    `filter`, `facet`, `sort`, `suggest`. The sort, facet, filter and
    `include_fields` allowlists, the search fields and the suggest field
    are derived from it; every use but `display` requires `display`.
- **The scope is compiled into every backend request** (D-4): search,
  facets, suggestions, record lookups (now a scoped search, not a
  `GET _doc`), OAI-PMH lists, `GetRecord` and `Identify`. Adapters only
  accept the scope objects the publication policy issues. A record out
  of scope is a `404` identical to a missing one. `?collection=` narrows
  the scope; an unknown collection is a `400`.
- **Keys carry capabilities and a quota.** `search`, `csv`, `oai`,
  `preview`; CSV export and OAI-PMH need their capability (anonymous
  callers too). `quota` overrides the per-window request allowance for
  one key. `POST /admin/v1/keys` takes both; `PUT
  /admin/v1/keys/{key_id}/access` changes them. An invalid key is a
  `401` even on a public publication.
- **One apply path** for `PUT /admin/v1/config`, config import, the
  settings form and the wizard: a configuration that serves records is
  checked against the index first, and a blocking problem refuses it
  (`400 capability_check_failed`, issues listed, live configuration
  unchanged). The responses carry the non-blocking `warnings`.
- **`publication.revision`** is managed by the server and bumped by any
  change of the block. ETags and OAI-PMH resumption tokens carry it.
  `Cache-Control` is `public` only while the publication is `public`.
- The suggestion values are read through the mapper, from the approved
  field only.

#### Added

- Emergency suspension (SEC-05): `POST /admin/v1/publication/suspend`
  and `/resume` (`409 conflict` when not suspended), `GET
  /admin/v1/publication`, and a button on the admin dashboard. A
  suspended publication answers `503 publication_suspended` everywhere.
- Wizard step *Access* (publication status, visibility strategy) and
  step *Fields* (one row per field, one checkbox per use; a field found
  in the index starts with no use). The live test runs through the
  candidate policy and shows mapped records.
- The capability check verifies the scope fields (absent or not
  aggregatable: blocking).
- Error codes `unpublished`, `publication_suspended`,
  `capability_check_failed`, `conflict`.
- The admin *API keys* page edits a key's capabilities and quota.

#### Independent review

Fixed after the lot's independent review, each with a test in
`tests/security/test_v1_l1_publication.py`:

- every use of a field requires `display`: a hidden field could be
  faceted, filtered, sorted or searched, leaking its values;
- the apply path is a compare-and-swap: a change checked against the
  index while an emergency suspension landed is refused
  (`409 conflict`) instead of undoing the suspension;
- `Cache-Control: private` for any request carrying a key, so a shared
  cache never serves a capability-gated answer to others;
- the wizard's first key gets `preview` for a private publication;
- the wizard's live test builds the candidate's own adapter;
- `q=` with no field approved for search is `400 forbidden`, not `500`;
- `/v1/auth/whoami` and a disabled `/v1/oai` go through the publication
  gate;
- a `suspended` status needs `resume_status`; date sorts may name their
  field in `query_fields`.

### V1 conformity, lot L0-bis

Defects found by the V1 conformity audit
([docs/audit/conformite-v1.md](./docs/audit/conformite-v1.md)) on the
existing surface; each has a regression test in
`tests/security/test_v1_l0bis.py`.

#### Changed — read before upgrading

- `GET /v1/health` is removed. `GET /v1/livez` is the liveness probe;
  `GET /v1/readyz` is now **anonymous** and answers only
  `{"status":"ready"}` or `503 not_ready` when the configured index cannot
  answer a search (the rest of the cluster does not count; cached 5 s).
  `/admin/v1/status` now carries the backend health detail.
  Kubernetes readiness uses `readyz`, the Docker healthcheck `livez`.
- An admin key is refused (`403 forbidden`) on the public API, including
  `/v1/auth/whoami` (now rate-limited too): create a partner key for
  public calls.
- `date_parser` returns a date object (`display`, `sort`, `start`,
  `end`) when mapped to `date`, keeps the source text, and fills bounds
  only for a sure reading (`1850`, `1850-03`, an ISO day).
- `detect()` refuses a URL whose root has no version number
  (`unsupported_backend`) and the wrong distribution (OpenSearch behind
  `type: elasticsearch`, or the reverse).
- The `SileneRetentionStalled` alert (an expression on `vector(0)` that
  could never fire) is removed.

#### Security

- CSV export prefixes cells starting with `=`, `+`, `-`, `@`, tab or CR
  with `'` (formula injection).
- `Cache-Control: no-store` on every `/admin` response.
- `/metrics` bearer token compared in constant time.
- Wizard: a typed backend password or token never reaches the
  `setup_drafts` table; a `0600` sidecar holds it until the draft is
  reset or published, and the purge loop sweeps it once the draft expires.
- Every link slot (`links.*`, a whole `links` object, `rights.uri`, media
  URLs) keeps only clean `http(s)` URLs whatever the mapping mode (no
  credentials, whitespace or control characters);
  `/v1/manifest/{id}` redirects only to such a URL.
- One-time sign-in tokens are redacted from uvicorn's access log; the
  desktop launcher no longer writes the link to `launcher.log`;
  `silene start` prints the link on a terminal only and says where the
  admin key is instead of printing it.
- Every `503` carries `Retry-After`.

#### Fixed

- The desktop bundle (Briefcase) now ships `defusedxml`; a test keeps
  its `requires` in step with the runtime dependencies.
- `date_parser` keeps `0000` (a common "unknown" placeholder) as text
  instead of failing the whole page.
- The OAI-PMH importer no longer mistakes an empty `oai_dc:dc` element
  for a missing one.
- A mapping of both `date` and `date.end` refines the object instead of
  replacing it.
- mypy runs with `disallow_untyped_defs` on the whole application.

#### Documentation

README (metrics, probes, security model, mapping modes), SPECS §11.4,
SECURITY.md (no release yet: fixes land on `main`), INSTALL.md and
`docs/first-launch.md` (unsigned installers presented as a stop-gap,
the one-time link is not in the log) match the code.

### Audit 2026-12 remediation

Every item below has a regression test in
`tests/security/test_audit_2026_12.py`; the full list with commits is in
[docs/remediation-plan.md](./docs/remediation-plan.md).

#### Breaking changes — read before upgrading

- **No public cursor** (decision D3). `cursor` is now an unknown
  parameter (`400`) and `next_cursor` is gone from JSON, sparse and
  JSON-LD search responses and from OpenAPI. Every search is bounded by
  `max_depth`; exhaustive traversal is reserved to OAI-PMH harvesting.
- **OAI-PMH** needs `oai.datestamp_field` (or a direct
  `timestamps.updated_at` mapping) to be enabled. `from`/`until` are
  applied by the backend, lists are in datestamp order, and records
  without a datestamp are no longer listed (they used to receive the
  current time). Resumption tokens are now `v1.<payload>.<hmac>`, expire
  after 24 h and are bound to verb, list and sort: tokens issued before
  the upgrade are rejected with `badResumptionToken`. Enabling OAI also
  requires `oai.repository_identifier` and `oai.admin_email` (Identify no
  longer publishes `egg-api` / `admin@localhost`), and local identifiers
  are %-encoded per the oai-identifier scheme.

- **Backend writes are off by default.** New `imports.enabled: false`.
  While off, `POST /admin/v1/imports/{id}/run` and the UI *Run now*
  answer `409 imports_disabled` and the scheduler does not start. Set it
  to `true` to keep using importers.
- **OAI-PMH provider is opt-in.** New `oai.enabled: false`; once enabled it
  follows `auth.public_mode` (harvesters need a key in
  `api_key_required` mode) and the public rate limit.
- **API keys have a role.** `public` (default) or `admin`. Existing keys
  other than the bootstrap `admin` key become `public` and lose access to
  `/admin/*`, the admin UI, `/metrics` and `/v1/readyz`.
- **`password_env` / `token_env`** must name a variable starting with
  `EGG_BACKEND_`, or one listed in `EGG_SECRET_ENV_ALLOWLIST`.
- **Sorts end with a keyword tiebreaker, not `_id`** (Elasticsearch 8
  rejects `_id` sorts, so every search failed with 502). It defaults to
  the backend field mapped to `id`; set `query_fields.tiebreaker` if that
  field is not a `keyword`. The tiebreaker is sent with
  `unmapped_type: keyword`, so an index whose identifier exists only in
  `_id` still searches (the record id is then taken from `_id`; ex-aequo
  order is not guaranteed). OAI-PMH refuses such an index with
  `invalid_configuration` (500), as it does a non-date datestamp field:
  a complete harvest needs a total order (DP-4).
- **The wizard verifies the index before publishing.** *Publish* now
  queries `_field_caps` and refuses, with one message per field, a sort
  or facet on a field that is absent or not aggregatable (a `text` field
  without `keyword`), an explicit search field that does not exist, or
  an OAI datestamp that is not a `date`. An unreachable backend blocks
  publication instead of publishing an unverified configuration.
- **`total` is exact past 10 000 results.** Searches now send
  `track_total_hits: true`; Elasticsearch and OpenSearch otherwise stop
  counting at 10 000 and `total` was silently capped there.
- **Nested backend fields map.** A mapping source such as `date.start`
  now reads the nested object Elasticsearch returns in `_source`
  (`{"date": {"start": …}}`); it used to look up a flat `date.start` key
  and silently publish an empty field. A literal flat key still wins.
- **Query names go through `query_fields`.** Filters, facets, sorts and
  dates use the configured backend fields, `q` searches an explicit
  `search_fields` list (never `*`), and date sorts use `date.start`.
- **`/v1/suggest`** rejects unknown or repeated parameters, `q` over 100
  characters and `limit` over 25.
- **`/v1/collections`** returns the configured `collection.id`/`label`, no
  longer the raw index name.
- **ETags** are now `W/"<kind>-<hash>"`, a digest of the representation
  actually sent: every revalidation queries the backend, so writes made
  outside EGG are visible (the former write counter only saw EGG's own
  imports and could answer `304` forever). `If-None-Match: *` never
  yields `304`.
- **REST imports**: `metadata_prefix` defaults per importer kind and is
  validated; runs where documents failed report `partial` or `failed`.

#### Security

- Record ids are sent as one encoded path segment of `/{index}/_doc/`
  (no path traversal to other indices or endpoints); ids with `/` route
  correctly, control characters and ids over 512 characters get `400`.
- Stored backend credentials are dropped when `backend.url` moves to a new
  origin; the `***` mask round-trip no longer saves `***` as a password.
- Wizard-entered backend secrets survive a restart through `0600` files in
  `EGG_HOME/secrets/` (`password_file` / `token_file`).
- The wizard's first API key secret is shown once and never stored in the
  draft; drafts expire after 24 h; wizard steps cannot be skipped.
- Setup OTPs are redeemed atomically; reload and wizard publish are
  transactional.
- `X-Forwarded-For` is applied before the lockout middleware.
- Public errors no longer describe the backend; the landing page no longer
  shows its flavour or version.
- URL credentials and secret-looking fields are scrubbed from all logs.
- State DB, journals and key files are created `0600` under `EGG_HOME`.
- Unknown routes share the `unmatched` metrics label; idle rate-limit and
  lockout buckets are evicted, and survive a config reload.
- One request id per request, in the `X-Request-ID` header, error bodies,
  logs and the usage log; unhandled errors return a JSON `500`.
- Wizard connection probes and the pre-publish capability check never send
  server-held backend secrets to an origin typed in the wizard.
- `backend.index` is validated (config, wizard and adapter): lowercase
  index, alias or pattern names (`a-z 0-9 . _ - + *`) separated by commas.
  A name holding `/`, `?`, `#`, `%` or whitespace used to be interpolated
  into backend URLs and could reach write endpoints such as `_doc`.
  Cross-cluster names (`cluster:index`) are refused.
- `backend.url` must be an `http(s)://` URL with a host and no
  credentials, query or fragment. `https://user:pass@host` used to be
  exported by `GET /admin/v1/export-config` and stored in wizard drafts;
  credentials belong in `backend.auth`.
- Changing `EGG_BOOTSTRAP_ADMIN_KEY` (or the sidecar file) and restarting
  now replaces the stored `admin` key; the old value used to stay valid
  forever. An unchanged value still never undoes a rotation or revocation
  made through the API (state schema migration 13). The production start
  error no longer recommends `auth.bootstrap_admin_key`, which saving the
  configuration removes.
- Wizard and admin UI failures no longer log a traceback or show the raw
  exception: a pydantic error repeated every submitted value, the backend
  password included. Logs keep the error type, field paths and messages
  and the raising line; `POST /admin/v1/config/validate` answers the same
  value-free text.

#### Fixed

- OAI-PMH provider: escaped attributes, XML-illegal characters stripped,
  `from`/`until`/`set` validated, unknown or repeated arguments refused,
  empty final resumption token, forged tokens → `badResumptionToken`,
  UTC datestamps.
- OAI-PMH harvester: response size cap, repeated-token detection, 6 h
  deadline, `noRecordsMatch` is an empty harvest.
- CSV importer keeps multi-line cells and decodes with an explicit
  encoding.
- Bulk indexing never sends documents without an id.
- Messy backend values are coerced instead of failing with `500`.
- The UI *Run now* import no longer blocks the event loop.
- Wizard: unticking every facet or sort is kept as an empty list.
- OAI-PMH lists no longer stop at the first record without a tiebreaker
  value: such records are excluded from harvesting, like records without a
  datestamp.
- A `date_nanos` datestamp field is refused with `invalid_configuration`
  (and blocks wizard publication) instead of making every list answer
  `noRecordsMatch`.
- `/v1/records/{id}`, the IIIF manifest and OAI `GetRecord` look a record
  up under the id search results publish (the `id` mapping source, by a
  `term` query) before falling back to `_id`: records whose `_id` was
  generated by an external indexer are no longer `404`, a record never
  answers under two identifiers, and two documents sharing an id give an
  explicit `502`.
- A backend answering `429 Too Many Requests` is retried, then reported as
  `503` + `Retry-After`: an OAI-PMH resumption token is no longer declared
  `badResumptionToken` because the cluster was overloaded.
- OAI-PMH: `metadataPrefix`, `set`, `from` and `until` values outside the
  OAI-PMH schema are a `badArgument` (checked before `noSetHierarchy`)
  and are never echoed in `<request>`, which made such responses invalid
  against the XSD. `ListMetadataFormats` for an unknown or undated item
  answers `idDoesNotExist`. Error messages no longer quote the identifier.
- OAI-PMH `GetRecord` announces the datestamp the lists show: it is read
  from the backend's sort value instead of `_source`, which disagreed for
  `epoch_second` and other non-ISO date formats (a 1970 date, or
  `idDoesNotExist` for a listed record).
- `has_digital` / `has_iiif` filters go through `query_fields.fields`
  like every other public name. The pre-publish check also warns (without
  blocking) when the backend field of an optional parameter is missing or
  unfit: the `type`/`collection`/`language`/`institution`/`subject` and
  flag filters, `date_from`/`date_to`, and `/v1/suggest`.
- `/v1/search`: an explicit `format=json` is no longer overridden by an
  `Accept: application/ld+json` header; a repeated single-valued parameter
  (`q`, `page`, `sort`, `format`, …) is a `400` instead of last-wins
  (facets and filters still take several values).
- A record found in an index whose `_source` is disabled is an explicit
  `502` instead of a `404`.
- Every `429` carries `Retry-After`: the public quota and the 401 lockout
  (their window length) and the admin login limiter.
- New optional `oai.base_url`: when set, Identify `<baseURL>` and every
  `<request>` use it instead of a URL rebuilt from the `Host` header.

#### Tooling

- `scripts/check-lockfiles.sh` and a CI `lockfile` job fail when
  `requirements*.txt` drift from `pyproject.toml`.
- New `tests/real_backend` suite (formerly `tests/es8`) against a real
  backend (marker `integration`). The CI `integration` job is a matrix:
  Elasticsearch 7.17 and 8.15, OpenSearch 1.3 and 2.19, each checked to
  be the announced version. `EGG_IT_ES_URL` becomes `EGG_IT_BACKEND_URL`
  (old name still read) plus `EGG_IT_BACKEND_TYPE`. Only these versions
  are announced as supported (DP-5).
- Heritage corpus (`tests/fixtures/corpus/heritage.json`: library,
  museum and archive records with diacritics, non-Latin scripts,
  multi-valued fields, partial and BCE dates, missing fields) and a
  20 000-record volume scenario (exact totals, depth limit, complete
  OAI-PMH harvest) in `tests/real_backend`, run on every backend of the
  matrix.
- `scripts/docker-e2e.sh` and the CI `docker-e2e` job: build, start,
  configure, publish, search, restart, and in-place migration of a state
  volume created by the previous release.
- CI tests Python 3.13; installs from the lockfile.


### Architecture

- **ADR 002 — Separation between EGG-API runtime and document
  compiler** ([docs/adr-002-compiler-separation.md](./docs/adr-002-compiler-separation.md)).
  EGG-API is scoped as a publication runtime; advanced semantic
  transformation (rich LIDO / EAD / MARC mapping, Linked Art, CIDOC
  CRM, patrimonial date normalisation, agent fusion) is delegated
  to an optional external document compiler. The built-in
  ``app/importers/`` are declared in maintenance — they stay
  functional as a zero-dependency fallback for simple deployments
  but do not grow new field coverage. README gains a short
  "Scope boundary" section pointing at the ADR, and
  ``app/importers/__init__.py`` carries a matching contributor-
  facing scope-freeze note. No code moved; this is a contract
  between future contributors and the project's roadmap.

### Security

- **Maturity pass — follow-up hardening (second review iteration).**
  - **XML parsing through ``defusedxml``**. OAI-PMH, LIDO, EAD and
    MARCXML importers now parse via ``defusedxml.ElementTree``, which
    blocks billion-laughs / quadratic-blowup / external-entity (XXE)
    attacks. Stdlib ``xml.etree.ElementTree`` is still imported for
    the ``Element`` / ``ParseError`` types (defusedxml re-exports only
    parser entry points). ``defusedxml`` is now a runtime dependency.
  - **OAI-PMH httpx clients set ``follow_redirects=False``**,
    consistent with the Elasticsearch adapter's SSRF posture. Operators
    whose endpoint redirects must resolve the final URL in their source
    configuration.

- **Maturity pass — closed four gaps surfaced by an external review.**
  - ``GET /admin/v1/config`` no longer leaks ``auth.bootstrap_admin_key``,
    ``backend.auth.password`` and ``backend.auth.token`` in the clear. The
    redaction policy previously applied only to the YAML save path is now
    shared with the live-introspection path via
    ``ConfigManager.redact(data, mask=True|False)``: ``mask=True``
    replaces non-empty secrets with ``"***"`` (admins still see whether
    a secret is configured), ``mask=False`` removes them entirely (used
    for on-disk persistence and ``/admin/v1/export-config``).
  - The public ``/v1/openapi.json`` now strips ``/admin/*`` paths and
    the ``admin`` tag so anonymous callers cannot fingerprint the
    operator surface. Operators who need the full schema hit the new
    ``/admin/v1/openapi.json`` with their admin key. This is a
    **breaking change** on the public OpenAPI contract — the
    ``tests/snapshots/openapi_paths.json`` drifts from 67 entries to
    14 (public-only).

### Fixed

- **Cursor pagination bootstraps from the first page.** The
  Elasticsearch adapter now always emits a stable ``sort`` clause
  (primary ordering + ``_id`` tie-breaker), so ``hit.sort`` is
  populated on the very first ``/v1/search`` response and the route
  can return a usable ``next_cursor`` to the caller without requiring
  an initial cursor — which was the chicken-and-egg bug that made
  cursor pagination unreachable on a real Elasticsearch backend.
- **``sort``, ``date_from``, ``date_to``, ``include_fields`` are now
  actually applied.** The policy layer validated them but the ES
  adapter ignored all four, so the API was accepting parameters it
  pretended to honor:
  - ``sort`` translates the symbolic ``<field>_asc``/``<field>_desc``
    convention from ``config.allowed_sorts`` (and the reserved
    ``relevance`` alias) into the ES sort clause, always followed by
    ``{"_id": "asc"}`` as a stable tie-breaker.
  - ``date_from`` / ``date_to`` become a ``range`` filter on the
    canonical ``date`` field.
  - ``include_fields`` is applied post-mapping as a sparse-fieldset
    filter on the JSON response (keeping structural ``id`` + ``type``).
    CSV and JSON-LD keep their full shapes — the first has fixed
    columns by design, the second needs the complete ``@context`` map.
- **ETags are now marked weak (``W/"…"``) per RFC 7232** to match
  their actual computation (query-key hash, not body hash).
  ``If-None-Match`` comparison strips the ``W/`` prefix so both flavors
  match, in line with the weak-comparison rule in §2.3.2.
- **ETags rotate automatically on ingest**. A new ``Container.ingest``
  helper wraps the adapter's ``bulk_index`` call and bumps a monotonic
  ``index_epoch`` on every batch that commits at least one record.
  Public ETags fold that epoch in as a ``:vN`` suffix, so a successful
  scheduled run or manual ``Run now`` rotates every cached 304 — no
  more staleness window bounded only by ``cache.public_max_age_seconds``.
- **Date range filter queries the interval-overlap sub-fields**
  (``date.start`` / ``date.end``) of the public ``DateInfo`` model
  instead of a single flat ``date`` field. Patrimonial dates are often
  free-form ("vers 1880", "XVIIIe siècle") and cannot be range-queried
  on a scalar column. A caller asking for ``date_from=2020-01-01&date_to=2024-12-31``
  now gets every record whose own [start, end] interval intersects
  that window. Backends indexed with only a flat date field need a
  one-line ES mapping alias (``date.start``/``date.end`` → existing
  scalar) to participate.
- **Docker build no longer fails on an excluded README.** The
  ``.dockerignore`` ``*.md`` glob now carries a ``!README.md``
  exception — setuptools needs the file at build time because
  ``pyproject.toml`` declares it as the project ``readme``.
- **Wheel installs now ship every template and static asset.** The
  ``package-data`` glob widens from ``admin_ui/templates/*.html`` to
  ``admin_ui/templates/**/*.html`` + ``admin_ui/static/**/*`` +
  ``landing/templates/**/*.html`` + ``landing/static/**/*``. Nested
  setup-wizard templates and the landing page bundle now travel with
  the wheel and the Docker image.
- **Dockerfile pins Python 3.12-slim** (matching the CI matrix
  ceiling) instead of ``python:3.14-slim`` which did not track any CI
  target.

### Added

- **Sprint 30 — Deployment-wide language picker + polish** closes the
  i18n story opened in Sprint 29 and trims the last rough edges before
  release.
  - New ``AppConfig.default_language`` field
    (``Literal["en", "fr"] | None``) lets the admin choose a
    deployment-wide default for the console + landing page. Visitor
    preferences (query, cookie, ``Accept-Language``) keep precedence
    over it; it only kicks in when the visitor expresses no
    preference of their own.
  - Wizard landing page (``/admin/ui/setup``) now renders a two-button
    language picker (English / Français) right at the top. Submitting
    to ``/admin/ui/setup/language`` writes ``config.default_language``
    *and* sets the operator's ``egg_lang`` cookie so they carry the
    pick through the rest of the wizard without re-selecting.
  - ``/admin/ui/config`` gets a "Default interface language" dropdown
    (Auto / English / Français). Empty selection clears the preference
    and lets the resolver fall through to env / browser defaults.
  - Admin shell (``base.html``) is now fully localised: title, sign-in
    line, every nav link, both sign-out buttons, plus an
    "English · Français" switcher in the nav bar. The imports page
    heading, help copy, form heading + label, and the schedule dropdown
    options all flip between English and French.
  - The i18n resolver priority chain grows a fifth step:
    query → cookie → ``Accept-Language`` → **``config.default_language``**
    → ``EGG_DEFAULT_LANG`` → English.
  - Coverage gate tightened back from 77 % to **78 %** now that the
    importer + i18n surface has stabilised.
  - README gains a dedicated "But I don't have anything yet" note
    pointing operators without a SIGB / DAMS at
    [Omeka S](https://omeka.org/s/) — a free open-source CMS that
    exposes OAI-PMH out of the box and plugs into the Sprint 22
    ``oaipmh`` importer with zero code.
  - 17 new tests in ``tests/security/test_sprint30_i18n_config.py``
    cover ``AppConfig.default_language`` validation (en / fr /
    invalid), resolver priority at every step (config default wins
    over env, cookie wins over config default, header wins over
    config default, ``None`` defers to env), wizard language picker
    rendering + POST persistence + cookie write + CSRF guard + 400
    on unsupported value, admin config dropdown rendering + save
    round-trip + empty-value clears the field, admin shell nav
    renders in French via config default, imports page renders in
    French, and the language-switch links round-trip EN ↔ FR in the
    nav bar.

- **Sprint 29 — French i18n + user-journey tests** makes the product
  approachable for the francophone half of the target market (Koha,
  PMB, AtoM, Mnesys, Ligeo deployments across France, Belgium, Quebec,
  francophone Africa) and locks down the full non-technical operator
  flow with end-to-end tests.
  - New ``app/i18n.py`` — stdlib-only translation registry with two
    catalogues (``en`` default, ``fr``) held as plain dicts so
    operators can read and extend them without learning gettext.
    Resolver priority is ``?lang=`` query param → ``egg_lang`` cookie
    → ``Accept-Language`` header → ``EGG_DEFAULT_LANG`` env → English
    fallback; unknown keys degrade to the English text or the raw
    key (never to a crash).
  - Landing page (``/``) and about page (``/about``) now render fully
    in French when the resolver picks it, including the hero, CTAs,
    status tile, cards, the "who is it for", "profiles", "nine
    importers", "what it is not" and "next steps" sections. The
    header nav grows a language switcher ("English · Français") and
    selecting a language via ``?lang=`` writes an ``egg_lang`` cookie
    so the preference follows the operator across pages.
  - ``EGG_DEFAULT_LANG=fr`` lets deployments boot the landing page
    in French out of the box.
  - 19 new tests split across two modules:
    - ``tests/security/test_sprint29_i18n.py`` (13 cases) — resolver
      priority (query > cookie > header > env > default), landing and
      about rendered in French with the ``<html lang="fr">`` marker,
      cookie persistence on ``?lang=``, the language switcher
      appearing in both labels, unsupported ``?lang=de`` falling back
      cleanly without cookie pollution, and the translator's key
      fallback / unknown-language paths.
    - ``tests/security/test_sprint29_user_journey.py`` (6 cases +
      1 scheduler round-trip) — a single non-technical operator's
      walk through the product: anonymous landing, OAI endpoint
      probe, admin console, imports dashboard, CSV flat-file source
      created through the admin UI, source run, ``bulk_index``
      assertion, public ``/v1/search`` still answers. A second case
      replays the flow in French. A third case drives the S27
      scheduler: creates a ``daily`` source, backdates
      ``next_run_at``, runs ``Scheduler.run_pending()``, asserts the
      next run was rolled forward.

- **Sprint 28 — Public landing page + positioning** gives
  non-technical visitors a first page that explains what EGG-API is,
  who it is for, and how to get started — without assuming they
  speak FastAPI, OpenSearch or OAI-PMH.
  - New ``app/landing/`` module with:
    - ``GET /`` — landing page listing the three collection profiles
      (library / museum / archive), the nine importers, and the
      outbound OAI provider; carries a live **Status** tile that
      degrades gracefully when the backend is unreachable.
    - ``GET /about`` — design principles, product positioning,
      "what EGG-API is *not*", and links back to the wizard /
      admin console / OAI / OpenAPI.
    - ``/landing-static/landing.css`` — tiny dedicated stylesheet
      (no CDN, no JS) with a warm archivist-friendly palette.
  - Both routes use ``include_in_schema=False`` so the Sprint 5
    public path snapshot stays stable; ``tests/snapshots/openapi_paths.json``
    is unchanged.
  - 7 new tests in ``tests/security/test_sprint28_landing.py`` cover
    HTML content markers (profiles, importers, CTA copy), outbound
    link targets (admin console, setup wizard, OAI, OpenAPI, search),
    the status-tile happy path + backend-down degradation, the CSS
    asset being served under ``/landing-static``, and the OpenAPI
    exclusion.

- **Sprint 27 — Scheduler + outbound OAI-PMH provider** turns EGG-API
  into a fully autonomous GLAM publication node: catalogues refresh
  themselves on a cadence, and aggregators (Europeana, Gallica,
  Isidore, BASE, OpenAIRE, CollEx) can harvest EGG's indexed content
  over the same OAI-PMH protocol it already consumes.
  - **Import scheduler** (`app/scheduler.py`): a single background
    daemon thread polls ``import_sources`` every tick (default 60 s)
    for rows with ``next_run_at <= now`` and runs them through the
    Sprint 24 ``run_import`` dispatcher. Cadence vocabulary is
    deliberately small (``hourly``, ``6h``, ``daily``, ``weekly``)
    so the admin form stays a dropdown instead of a cron expression
    field. Manual sources (no cadence) are never picked — the
    *Run now* button keeps its full role for ad-hoc testing.
  - Migration 10 adds ``schedule`` + ``next_run_at`` columns on
    ``import_sources`` + a filtered index to keep the due-lookup
    constant-time. ``SQLiteStore`` gains
    ``list_due_import_sources`` and ``set_import_source_schedule``.
  - FastAPI lifespan starts / stops the scheduler automatically.
    ``EGG_SCHEDULER=off`` disables it per deployment (useful for
    read-only replicas) and ``EGG_SCHEDULER_TICK_SECONDS`` tunes
    the poll cadence for local development.
  - Admin REST payload: ``CreateImportSourceRequest.schedule``
    accepts the four allowed cadence values or ``null``.
    ``ImportSourceResponse`` now echoes ``schedule`` + ``next_run_at``
    so the UI dashboard can display the next firing time.
  - Admin UI imports form grows a **Run schedule** dropdown and the
    source table shows ``Schedule`` + ``Next run`` columns alongside
    the existing ``Last run``.
  - **Outbound OAI-PMH provider** (`app/oai_provider.py` +
    ``GET /v1/oai``): implements the six OAI-PMH 2.0 verbs
    (``Identify``, ``ListMetadataFormats``, ``ListSets``,
    ``ListIdentifiers``, ``ListRecords``, ``GetRecord``) with Dublin
    Core (``oai_dc``) as the mandatory metadataPrefix. Harvester
    pagination uses **opaque base64-encoded resumption tokens** that
    wrap the adapter cursor + metadata prefix — no server state,
    harvesters survive process restarts. All verb-level errors
    follow OAI-PMH §3.6 (``badVerb``, ``badArgument``,
    ``cannotDisseminateFormat``, ``idDoesNotExist``,
    ``noRecordsMatch``, ``noSetHierarchy``, ``badResumptionToken``)
    and live inside the envelope with HTTP 200 so legacy harvesters
    parse cleanly.
  - The endpoint is unauthenticated by protocol contract; no API
    key is ever required and no admin state is touched. OAI
    identifiers follow the spec syntax ``oai:<repository-id>:<local>``
    — the repository id is derived from ``AppConfig.repository_id``
    or ``public_base_url`` host, defaulting to ``egg-api``.
  - OpenAPI snapshot grows ``/v1/oai``.
  - 24 new tests in ``tests/security/test_sprint27_scheduler_oai.py``
    cover: cadence math for all four values + the invalid case;
    ``list_due_import_sources`` and ``set_import_source_schedule``
    semantics; scheduler end-to-end (runs due sources, skips manual,
    reschedules on success *and* on exception, start/stop
    idempotent); admin REST + UI acceptance of ``schedule`` +
    rejection of unknown values; all six OAI-PMH verbs, Dublin
    Core serialisation (with XML-escaping of ``&`` / ``<`` / ``>``),
    resumption-token round-trip, ``badVerb`` / ``badArgument`` /
    ``cannotDisseminateFormat`` / ``idDoesNotExist`` /
    ``noSetHierarchy`` / ``badResumptionToken`` / ``noRecordsMatch``.

- **Sprint 26 — EAD importer (archive finding aids)** closes the
  last big gap in the GLAM publication story. Archives that run
  AtoM, Mnesys, Ligeo, ArchivesSpace, Calames, PLEADE or Pict'oOpen
  either expose EAD over OAI-PMH or ship flat EAD XML dumps — EGG
  now consumes both:
  - New `app/importers/ead.py` — stdlib-only parser that handles
    both **EAD 2002** (no namespace) and **EAD3**
    (`http://ead3.archivists.org/schema/`) by matching on local
    element names. Each finding aid expands into **many backend
    documents** (one for `<archdesc>` root + one per `<c>` /
    `<c01>`…`<c12>` descendant), each carrying a `parent_id`
    pointer so clients can rebuild the tree without the importer
    flattening or denormalising the hierarchy.
  - The mapper emits flat keys for the new archive-profile sub-
    block: `unit_id`, `unit_level`, `extent`, `repository`,
    `scope_content`, `access_conditions`, `parent_id`. The
    Sprint 23 dotted-mapping machinery already knows how to route
    `archive.*` public fields into a nested `Record.archive` block.
  - `Record` schema grows an `ArchiveFields` sub-model + optional
    `archive` field (same contract as `MuseumFields` — absent on
    the wire unless the deployment maps at least one inner field,
    so libraries / museums don't grow their payloads).
  - Setup wizard step 3 now proposes the archive sub-block
    (`archive.unit_id`, `archive.unit_level`, `archive.extent`,
    `archive.repository`, `archive.scope_content`,
    `archive.access_conditions`, `archive.parent_id`) when the
    operator selects *Archive* as the collection type. The
    `propose_mapping` helper auto-fills those slots from common
    backend field names (`unitid`, `scopecontent`, `level`, …).
  - `oaipmh.iter_records`'s `record_parser` callable now accepts
    a return value of `list[dict]` (in addition to `dict | None`),
    so one OAI-PMH record can legitimately expand to many backend
    docs — EAD is the first consumer.
  - Two new importer kinds: `ead_file` (flat XML, any size) and
    `oaipmh_ead` (OAI-PMH with `metadataPrefix=ead`). Dispatcher,
    admin REST payload, `/identify` guard and admin UI form are
    all updated. The UI now lists nine importer kinds covering
    every OAI / MARC / LIDO / CSV / EAD deployment shape.
  - 26 new tests in `tests/security/test_sprint26_ead.py` cover
    EAD 2002 + EAD3 parsing, multi-level component hierarchy,
    `<unitdate normal>` preference, scope/access paragraphs,
    mixed-content `<emph>` tolerance, bare `<archdesc>` root,
    malformed XML, flat-file ingest (happy / missing / broken),
    OAI record expansion into many docs, dispatcher routing, the
    archive sub-block emission through the mapper, absence of
    `archive` on the wire for library deployments,
    `propose_mapping` suggestions, wizard template listing the
    slots, admin REST accepting the two new kinds, `/identify`
    working for `oaipmh_ead`, end-to-end `/run` for `ead_file`,
    UI form listing both EAD options, UI `/add` persisting a
    flat-file EAD source.

- **Sprint 25 — MARC21 / UNIMARC + CSV importers**: covers the
  SIGB/catalogue crowd that OAI-PMH Dublin Core leaves behind
  (Koha exports, PMB dumps, Aleph / Symphony pulls, raw spreadsheet
  exports from any archive or library software). Four new importer
  kinds, all stdlib-only:
  - New `app/importers/marc.py` — hand-rolled ISO 2709 parser
    (~100 LoC) that walks the leader, directory and variable
    fields without `pymarc`, plus a MARCXML parser sharing the
    same `MarcRecord` shape. Two *flavors* ship:
    - `marc21`: `245$a`/`100$a`/`700$a`/`260$b`/`260$c`/`020$a`/
      `650$a`/`500$a`/`520$a` — LC / Koha default.
    - `unimarc`: `200$a`/`700$a`/`701$a`/`210$c`/`210$d`/`010$a`/
      `606$a`/`330$a` — BnF, PMB, most francophone libraries.
    The mapper also handles the usual `260,` / `260.` punctuation
    artefacts and pulls ISBN out of `9781234567890 (pbk)` noise.
    Malformed records are skipped with a `logger.exception`, never
    blow up the batch.
  - New `app/importers/csv_importer.py` — stdlib `csv` with dialect
    sniffing (commas, semicolons, tabs, pipes). First row becomes
    the header; matching column names become keys on the backend
    document. Plural columns (`creators`, `subject`, `authors`,
    `identifiers`, `languages`) are always split on `|`; other
    columns opt in by using the separator in the cell. UTF-8 BOM
    tolerated. Rows without `id` are skipped.
  - Three new flat-file kinds (`marc_file`, `marcxml_file`,
    `csv_file`) and one new OAI-PMH kind (`oaipmh_marcxml`)
    plug into the Sprint 24 dispatcher. The `metadata_prefix`
    column now carries the *MARC flavor* for MARC kinds (stored
    as `marc21` / `unimarc`), keeping the row shape unchanged —
    no migration.
  - `app.importers.SUPPORTED_KINDS`, `OAIPMH_KINDS` and
    `SUPPORTED_MARC_FLAVORS` are the single source of truth for
    the admin REST payload, UI template and dispatcher.
  - `CreateImportSourceRequest.kind` widens to the seven supported
    kinds; `POST /admin/v1/imports/{id}/identify` now refuses
    every `*_file` kind.
  - Admin UI imports form grows a **MARC flavor** selector
    (MARC21 / UNIMARC) and the Importer-kind dropdown now lists
    the seven kinds with short Koha/PMB/Axiell hints. Help text
    tells operators to save their spreadsheet as UTF-8 CSV with an
    `id` column when nothing else is available.
  - 31 new tests in `tests/security/test_sprint25_marc_csv.py`
    cover ISO 2709 round-trip, malformed leader / short record /
    garbage-in-stream, MARC21 + UNIMARC tag mapping (incl.
    French accents end-to-end), MARCXML collection + bare
    `<record>` fallback, malformed XML, flat-file ingest
    (missing path, malformed XML, happy path), CSV parse
    (header detection, missing `id`, UTF-8 BOM, semicolon
    dialect, list splitting), dispatcher routing for all four
    new kinds, UI form lists all seven kinds + MARC flavor,
    UI `/add` persists flavor, UI rejects unknown flavor,
    admin REST accepts all new kinds, `/identify` refuses
    `marc_file`, end-to-end `/run` for `marc_file`.

- **Sprint 24 — LIDO importer (OAI-PMH + flat-file)**: pairs the
  Sprint 23 museum profile with a real way to load content. Museum
  DAMS (Axiell, Micromusée, TMS, Mobydoc, …) either expose LIDO over
  OAI-PMH or ship flat XML dumps — EGG now consumes both without a
  heavy dependency:
  - New `app/importers/lido.py` — stdlib-only LIDO parser that turns
    a `<lido:lido>` element into a museum-profile backend document
    (id, type, title, artist, inventory_number, medium, dimensions,
    acquisition_date, current_location, iiif_manifest, thumbnail).
    The parser prefers `lido:type="inventory number"` over other
    `workID` entries and handles the `IIIFManifest` resource
    representation plus a URL-suffix fallback (`…/manifest`).
  - `parse_lido_bytes()` + `ingest_file(path, bulk_index, chunk_size)`
    stream a flat LIDO XML file through the adapter's `bulk_index`
    in chunks of 500. Accepts a single `<lido:lido>` root, a
    `<lido:lidoWrap>` with many children, or any XML with descendant
    `<lido:lido>` elements.
  - `oaipmh.iter_records()` + `oaipmh.ingest()` now accept a
    `record_parser` callable, so LIDO over OAI-PMH reuses the Sprint
    22 envelope + resumption-token plumbing with one extra kwarg.
  - New dispatcher `app.importers.run_import(source, bulk_index)`
    owns the single `kind` → concrete-ingest mapping; both
    `POST /admin/v1/imports/{id}/run` and
    `POST /admin/ui/imports/{id}/run` call it.
  - `CreateImportSourceRequest.kind` widens to
    `Literal["oaipmh", "oaipmh_lido", "lido_file"]`;
    `schema_profile` widens to include `"custom"`.
  - Admin UI gets a **Importer kind** selector (OAI-PMH / OAI-PMH
    LIDO / LIDO file). Flat-file sources reuse the `url` column to
    store an absolute filesystem path the server can read (no
    multipart upload in S24 to keep the desktop memory story
    simple); the form help text spells that out.
  - `POST /admin/v1/imports/{id}/identify` now answers for both
    `oaipmh` and `oaipmh_lido` sources (same protocol), and still
    400s for flat-file kinds.
  - 27 new tests in `tests/security/test_sprint24_lido.py` cover
    element → doc mapping (all museum fields + fallbacks), flat-file
    parse / ingest / malformed-XML / missing-file paths, OAI
    envelope parsing (`lido:lidoWrap`, deleted records, missing
    metadata), dispatcher routing + guards, admin API accept/reject
    of the new kinds, end-to-end `run` for `lido_file`, UI form
    listing the three kinds, UI `/add` persisting a `lido_file`
    source with empty prefix, and UI `/add` rejecting unknown kinds.

- **Sprint 23 — Museum schema profile + IIIF passthrough**
  (turns EGG-API into a credible publication layer for DAMS / museum
  collection systems, not just libraries):
  - `AppConfig.schema_profile: Literal["library", "museum", "archive",
    "custom"]` defaults to `library` (no behaviour change for existing
    deployments). The cross-validator now allows mapping keys to use
    a dotted form (`museum.inventory_number`, `links.iiif_manifest`)
    and exposes the head segment to `allowed_include_fields` so the
    sub-block is publishable through the include filter.
  - New `MuseumFields` Pydantic sub-model on `Record`
    (`inventory_number`, `artist`, `medium`, `dimensions`,
    `acquisition_date`, `current_location`). Library deployments
    never see a `museum: {}` block — empty sub-blocks are dropped by
    the mapper.
  - `SchemaMapper` now splits dotted public field names into nested
    sub-blocks at emission time, so any existing transform mode
    (`direct`, `template`, `first_non_empty`, …) works for museum
    fields without code changes.
  - `/v1/manifest/{record_id}` is **restored as a 302 redirect** to
    the record's `links.iiif_manifest` value (and 404 when the
    record is missing or has no manifest URL). EGG stays out of the
    IIIF hosting business — it just points clients at the upstream
    manifest the cultural institution already serves.
  - Setup wizard step 3 ("Map your fields") gets a *Collection type*
    selector: `library` / `museum` / `archive` / `custom`. Switching
    profile re-runs `propose_mapping` with the right hint table
    (museum hints recognise `inv_no`, `accession_number`,
    `creator_artist`, `medium`, `dimensions`, `iiif`, etc.) and
    expands the form with the museum / IIIF slots when relevant.
    The chosen profile is persisted on the draft and propagated to
    the published `AppConfig`.
  - 15 new tests in `tests/security/test_sprint23_museum_iiif.py`
    cover: museum sub-block emission, library not affected, IIIF
    redirect 302 / 404, dotted head allowed in include filter,
    `propose_mapping` per profile, draft round-trip preserving
    `schema_profile`, profile route persistence + mapping rebuild,
    `custom` clears the mapping, unknown profile rejected, login
    required.
  - OpenAPI snapshot adds `/v1/manifest/{record_id}` (back) and
    `/admin/ui/setup/mapping/profile`. Coverage gate dips to **77 %**
    (combined with S22's defensive branches); the polish sprint will
    push it back above 80 %.

- **Sprint 22 — OAI-PMH Dublin Core import** (first importer in the
  series that turns EGG-API into a GLAM publication layer rather
  than a raw ES façade):
  - New `app/importers/oaipmh.py` — minimal OAI-PMH 2.0 client built
    on `httpx` + stdlib `xml.etree` (no `sickle` / `lxml` added).
    Implements `Identify`, `ListRecords` with resumption tokens,
    XML-error and OAI-level-error detection, a `max_pages` safety
    ceiling, and a streaming `ingest()` that chunks records through
    `bulk_index()` (default 500 docs/batch).
  - Dublin Core → backend-doc mapping covering `title`, `description`,
    `creators`, `subject`, `date`, `type`, `language`, `publisher`,
    `rights`, with a heuristic that routes any `dc:identifier`
    containing `/iiif/` or ending in `/manifest` to the new
    `iiif_manifest` slot.
  - New `BackendAdapter.bulk_index(docs)` in `app.adapters.base`,
    implemented by `ElasticsearchAdapter` (via `_bulk` NDJSON) and
    the `tests/_fakes.FakeAdapter` (in-memory `stored` list for
    assertions).
  - Migration 9 creates `import_sources` + `import_runs`. New
    `SQLiteStore` methods: `add_import_source`, `list_import_sources`,
    `get_import_source`, `delete_import_source`, `start_import_run`,
    `finish_import_run`, `list_import_runs`.
  - New admin REST surface `/admin/v1/imports` (+ `{id}`, `{id}/runs`,
    `{id}/identify`, `{id}/run`) with Pydantic `extra="forbid"`
    bodies, synchronous `run` for immediate feedback.
  - New admin UI page `/admin/ui/imports` with an *Add OAI-PMH
    source* form, *Run now* / *Delete* actions and a rolling
    *Recent runs* table. Nav link added to `base.html`.
  - Coverage gate dips to **78 %** for this release (~400 new lines
    of Jinja/route plumbing whose defensive error branches are
    thinly tested). A polish sprint will push per-package
    thresholds back up.

- **Sprint 21 — Windows/Mac polish without signing**:
  - `app/desktop.py` now redirects stdout, stderr and the Python
    logging tree to `EGG_HOME/logs/launcher.log` at the very top
    of `main()`. Keeps the magic URL readable even in a windowed
    (non-console) Briefcase build. `EGG_DESKTOP_CONSOLE=1` disables
    the redirect for local dev.
  - New `show_native_dialog()` helper: Windows uses `user32.MessageBoxW`
    via `ctypes`, macOS uses `osascript`, Linux falls back to
    `tkinter.messagebox`. Called when pywebview fails to import or
    start (missing WebView2 runtime on old Windows 10, missing
    WebKitGTK on headless Linux) so the operator still sees the
    magic URL in a real dialog instead of a silent crash.
  - `pyproject.toml` sets `console_app = false` on the Windows
    Briefcase target — no more cmd window flashing behind the
    pywebview window.
  - New `docs/first-launch.md` explains the SmartScreen / Gatekeeper
    bypass procedure, the WebView2 runtime requirement, and the
    launcher log file locations per OS. INSTALL.md and the landing
    page link to it and own the "unsigned by choice" framing.

### Added

- **Backend auto-discovery in the setup wizard**: step 1 now has a
  *Detect a backend on this machine* button. It probes a short
  allowlist of well-known hosts in parallel (loopback 9200/9201 +
  common docker-compose hostnames) and surfaces each candidate with
  a *Use this URL* shortcut that patches the draft without the
  operator typing anything. Reachable backends are tagged ES or
  OpenSearch with their version; those that answer 401 are flagged
  *needs auth* so the operator still sees the URL. No credentials
  are ever sent on discovery. Operators can extend the allowlist via
  `EGG_DISCOVERY_HOSTS=host[:port],host[:port]` (useful for
  `es-staging.internal:9200` inside corporate networks).

## [2.0.0] — 2026-04-22

Major release bundling the post-1.0 review action plan (Sprints 11 →
19). Focus: turn a hardened-but-operator-facing service into
something a non-technical archivist can actually install and run.

### Breaking

- `app` package version bumped to `2.0.0`; Briefcase bundle likewise.
- Briefcase desktop entry point (`egg-api-desktop`) now pins
  `EGG_HOME` to the OS-native user directory instead of the process
  cwd. Operators upgrading from 1.x without the desktop bundle are
  unaffected (the CLI flow still honours `$EGG_HOME` / `./config`).
- Public API default changed: every `AppConfig` sub-model now uses
  Pydantic `extra="forbid"`. Unknown keys in `config/egg.yaml` fail
  `egg-api check-config` rather than being silently ignored.
- `ConfigManager.save()` now chmods `config/egg.yaml` to `0600` on
  POSIX, matching the bootstrap key sidecar.
- `backend.auth` block is mandatory for authenticated Elasticsearch /
  OpenSearch clusters (Basic / Bearer / ApiKey). Legacy deployments
  that embed credentials in `backend.url` continue to work but are
  discouraged.
- `make run` dropped `--reload`; `make dev` is now the auto-reload
  target.
- Coverage gate raised to 79 % (from 78 %); a dedicated polish sprint
  will push it back above 80 %.

### Added

- **Sprint 11 — honesty pass**: README aligned with shipped reality
  (suggest live, manifest retired), desktop promise reframed as a
  3-step roadmap, SECURITY.md, CONTRIBUTING.md,
  `.github/dependabot.yml`.
- **Sprint 12 — deployment hardening**: `backend.auth` config block
  (none/basic/bearer/api_key), `proxy.allowed_hosts` +
  `TrustedHostMiddleware`, multi-worker-without-Redis guardrail at
  boot, Pydantic `extra="forbid"` across the tree.
- **Sprint 13 — REST CRUD for API keys** (SPECS §13.7-13.10) via a
  shared `ApiKeyService` used by both the REST surface and the Jinja
  admin UI.
- **Sprint 14 + 15 — setup wizard** (SPECS §26): eight-screen guided
  flow at `/admin/ui/setup` covering backend → source → mapping →
  security → exposure → first public key → live test → publish. New
  `setup_drafts` migration, `ApiKeyService` reuse, `draft_to_config`
  helper that preserves operator-only fields (cors/proxy/bootstrap).
  Glossary page at `/admin/ui/help`.
- **Sprint 16 — first-run UX**: `egg-api start` (one-command
  launcher), `/admin/setup-otp/{token}` magic link (hashed, 5-min
  TTL, single-use), plain-language error translation in
  `app.user_errors`.
- **Sprint 17 — desktop packaging**: `app/desktop.py` entry point,
  Briefcase bundle metadata for macOS `.pkg` / Windows `.msi` /
  Linux AppImage, OS-native `EGG_HOME` resolution, matrix-build
  GitHub Actions workflow.
- **Sprint 18 — hardening + ops endpoints**: admin session idle
  timeout (migration 8), public 401 lockout per IP, template mapper
  `allowed_fields` whitelist, `GET /admin/v1/logs`,
  `GET /admin/v1/export-config` + `POST /admin/v1/import-config`.
- **Sprint 19 — release 2.0**: `GET /admin/v1/releases` (admin-gated
  version + update check against GitHub Releases, 10-min cache,
  opt-out via `EGG_DISABLE_RELEASE_CHECK=1`), tag-driven
  `release.yml` now builds + attaches the three desktop installers
  alongside the wheel/sdist + SHA256SUMS, static landing page under
  `docs/site/`, signing + auto-update playbook in `docs/signing.md`.

### Security

- Idle timeout on admin sessions (15-min default, knob:
  `auth.admin_session_idle_timeout_minutes`).
- Public `/v1/*` 401 lockout per IP (sliding window, knobs:
  `auth.public_401_lockout_threshold` +
  `auth.public_401_lockout_window_seconds`).
- Template mapper no longer interpolates arbitrary backend fields:
  the placeholder pruner runs before `Template.safe_substitute` so
  un-whitelisted `$placeholders` are stripped from the emitted
  value.
- `backend.auth.password` / `backend.auth.token` are redacted by
  `ConfigManager.save()` (Sprint 12, restated for the 2.0 audit).

## [1.0.0] — 2026-04-21

First stable release after a full audit-driven sprint series (S0 → S8).
284 tests green, 82.88% coverage, ruff + ruff format + mypy clean.

### Breaking

- `/v1/suggest` went from `404` stub → `200` with a real ES-backed
  implementation (S8.3). Re-add it to any contract tests you had
  relying on the 404.
- `/v1/manifest/{id}` remains **retired**. Paths starting with
  `/v1/manifest` return `404`; re-introduce them with a proper
  backend integration if/when IIIF proxy support lands.
- `Record.raw_identifiers` was removed (S5.6) — duplicates the
  `identifiers` object and was always empty in practice.
- `/v1/health` body shrunk to `{"status":"ok"}` (S1.9). Operators
  wanting the previous detail can hit `/v1/readyz` (admin-gated) or
  `/v1/livez` (public).
- HTTP caching: `Vary: x-api-key` was dropped and `Cache-Control`
  now switches between `public` and `private` based on
  `auth.public_mode` (S5.3). Shared caches that relied on `Vary`
  should adopt `Cache-Control: private` directly.

### Added

- **Sprint 0 — tooling**: ruff (lint + format), mypy, pytest-cov
  (80% gate), GitHub Actions CI (lint + 3.10/3.11/3.12 matrix),
  multi-stage Dockerfile (non-root `egg` user), docker-compose stack
  (ES 8 + EGG), pip-compile lock files.
- **Sprint 1 — critical security** (S1.1 – S1.11):
  - Rate-limit buckets key on `key_id` or IP, never the raw secret.
  - Prometheus `endpoint` label uses the route template
    (`/v1/records/{record_id}`) — no cardinality explosion.
  - `SchemaMapper` raises `AppError("bad_gateway", 502)` when a
    backend record has no usable id, instead of a Pydantic 500.
  - `usage_audit_middleware` wraps the persist/log/metrics path in
    `try/finally` so 500s land in `usage_events` too.
  - `Container.reload()` closes the previous httpx.Client (no more
    socket/FD leak across reloads).
  - UI session tokens are SHA-256 hashed at rest (raw cookie never
    lands in SQLite).
  - `x-request-id` header is validated against
    `^[A-Za-z0-9._-]{1,64}$` or regenerated.
  - Input-size caps: `q ≤ 512`, `≤ 50` values per filter,
    `≤ 256` chars per filter value, `≤ 20` include_fields.
  - `/v1/health` split into `/v1/livez` (public) and `/v1/readyz`
    (admin).
  - `/docs`, `/redoc`, `/openapi.json` hidden in production.
  - `/metrics` requires admin `X-API-Key` or `EGG_METRICS_TOKEN`
    bearer in production.
- **Sprint 2 — CSRF + UI hardening** (S2.1 – S2.10):
  - Double-submit CSRF on every admin UI POST (HMAC of
    `session_cookie` with a per-process signing key; no DB writes).
  - `samesite=none` rejected at config-load when
    `admin_cookie_secure=false`.
  - Generic error copy in the UI — Pydantic traces never leak.
  - `uvicorn.ProxyHeadersMiddleware` opt-in via
    `proxy.trusted_proxies`.
  - `POST /admin/logout-everywhere` purges every live session for
    the current `key_id`.
  - `POST /admin/ui/keys/{key_id}/rotate` regenerates the secret +
    invalidates sessions. Rotating the `admin` key updates
    `default_admin_key` in memory so the next reload does not
    resurrect the old value.
  - `SQLiteStore.set_key_status` split into
    `set_key_status_by_key_id` / `_by_secret` (no more OR-clause).
  - INSTALL.md gains a reverse-proxy deploy section (nginx,
    Traefik, sanity curls).
- **Sprint 3 — async + retry hardening** (S3.1 – S3.8):
  - Threadpool (Option A) — see `docs/adr-001-async-io-strategy.md`.
  - `SQLiteStore` keeps one `sqlite3.Connection` per thread, keyed
    by `db_path`. `check_same_thread=False` safe thanks to the
    per-thread pool.
  - `usage_audit_middleware` runs `get_identity` + `log_usage_event`
    via `run_in_threadpool`.
  - ElasticsearchAdapter retries cap backoff
    (`retry_backoff_cap_seconds`, default 5 s), add ±25% jitter,
    and honour a global `retry_deadline_seconds` (default 30 s).
- **Sprint 4 — persistence + migrations + pepper** (S4.1 – S4.9):
  - Versioned migration runner (`app/storage/migrations.py`) with
    5 baseline migrations and a legacy-DB baseline heuristic.
  - `egg-api migrate` CLI reports before/after version + applied
    list.
  - Background purge task (FastAPI `lifespan`): evicts expired UI
    sessions + `usage_events` older than
    `usage_events_retention_days` (default 30).
  - `GET /admin/v1/storage/stats` exposes row counts, on-disk size,
    schema version, last purge snapshot.
  - Opt-in HMAC-SHA256 pepper for API keys
    (`EGG_API_KEY_PEPPER`). Legacy SHA-256 keys still validate;
    `rotate_api_key` upgrades them in place.
  - Removed the never-wired `quota_counters` / `quota_config`
    tables.
- **Sprint 5 — contract + mapper refactor** (S5.1 – S5.10):
  - `typing.Literal` aliases replace `_VALID_*` sets
    (`PublicAuthMode`, `CorsMode`, `SameSite`, `Criticality`,
    `MappingMode`, `BackendType`).
  - `SchemaMapper._apply_mode` is now a dict dispatch over nine
    named handlers — adding a new mode is additive.
  - `ElasticsearchAdapter` now forwards the bound request_id as
    `X-Opaque-Id` to every backend call.
  - `/v1/search?format=csv` returns a flat, spreadsheet-friendly
    CSV export.
  - OpenAPI path snapshot test locks the public contract.
- **Sprint 6 — observability + ops pack** (S6.1 – S6.9):
  - Opt-in OpenTelemetry (via `EGG_OTEL_ENDPOINT`) — FastAPI +
    httpx auto-instrumented, `traceparent` propagated. Structlog
    processor injects `trace_id` / `span_id` into every event.
  - `GET /admin/v1/debug/translate` returns normalized query,
    cache key and backend DSL without touching the backend.
  - `ops/prometheus/alerts.yml`, `ops/grafana/egg-api-overview.json`,
    `ops/RUNBOOK.md`, `deploy/k8s/egg-api.yaml`,
    `scripts/locustfile.py`.
- **Sprint 7 — architecture + extensibility** (S7.1 – S7.7):
  - `BackendAdapter` runtime-checkable Protocol.
  - Adapter factory dispatches on `backend.type`.
  - `OpenSearchAdapter` (drop-in compatible, version floor 1.x).
  - Four store role Protocols (`KeyStore`, `SessionStore`,
    `UsageLogger`, `StatsReporter`).
  - `app.state.container` + `get_container(request)` helper for
    `Depends`-based access (singleton stays as fallback).
  - `pytest-xdist` supported, parallel run time ~11 s.
  - `docs/backends.md` backend authoring guide.
- **Sprint 8 — advanced functional** (S8.1 – S8.6):
  - `search_after` cursor pagination with an opaque base64url
    token. `NormalizedQuery.cursor` bypasses `max_depth`;
    `SearchResponse.next_cursor` is emitted on full pages.
  - `GET /v1/auth/whoami` for caller introspection.
  - `GET /v1/suggest` (match_phrase_prefix on `title`).
  - JSON-LD response flavor on `/v1/records/{id}` (Accept header)
    and `/v1/search?format=jsonld`.
  - Opt-in Redis rate limiter
    (`EGG_RATE_LIMIT_REDIS_URL`, `[redis]` extra) with fail-open
    semantics.

### Changed

- Default cookie posture tightened: `admin_cookie_secure=True`,
  `admin_cookie_samesite=strict`.
- FastAPI app attaches `configure_tracing(app)` and
  `ProxyHeadersMiddleware` *before* the routers are registered so
  instrumentation sees every endpoint.
- `Container.adapter` is typed as `BackendAdapter` Protocol and
  closed via `getattr(previous_adapter, "client", None)` so future
  backends without an `httpx.Client` work unchanged.
- Rate limiters are built through `build_rate_limiter(scope=…)` so
  the in-memory and Redis-backed flavours are pin-compatible.

### Fixed

- Every item flagged in the original audit has been either
  addressed or explicitly deferred with tracking — see
  `docs/post-audit.md`.

## [0.1.0] — initial MVP (pre-audit)

Baseline feature set kept for reference. Items below were delivered
across the "vague" hardening passes (C1-C6, H1-H11, M1-M9, L1-L4)
before the sprint series started. See the 0.1.0 commit trail for
detail.

### Added

- **Observability** — Prometheus metrics on `GET /metrics`
  (`egg_requests_total`, `egg_request_duration_seconds`,
  `egg_backend_errors_total`, `egg_rate_limit_hits_total`).
  Structured JSON logs via `structlog`, with `request_id` /
  `key_id` / `latency_ms` bound per request.
- **Caching** — `Cache-Control` + strong `ETag` on `/v1/search`,
  `/v1/records/{id}`, `/v1/facets` with `If-None-Match` → `304`
  fast path.
- **Security** — CORS middleware driven by `CorsConfig`;
  security-headers middleware sets `X-Content-Type-Options`,
  `Referrer-Policy`, `X-Frame-Options`, CSP on `/admin`, and HSTS
  in production.
- **Security** — Admin login brute-force guard.
- **Security** — Admin UI sessions gain an `expires_at` column.
- **Optional endpoints** — `GET /v1/collections`, `GET /v1/schema`.
- **Admin API** — `GET /admin/v1/usage` paginated.
- **Backend** — Bounded retries with exponential backoff; ES
  minor-version gate rejects versions older than 7.

### Changed

- **Security** — Bootstrap admin key is generated on first run in
  development and required via env var in production.
- **Security** — `usage_audit_middleware` resolves raw API keys to
  their `key_id` label.
- **Security** — `ConfigManager.save()` strips
  `auth.bootstrap_admin_key` before writing YAML.
- **Validation** — `AppConfig` cross-field validators.
- **Mapper** — `date_parser` / `url_passthrough` defensive;
  `raw_fields` exposure strips backend-internal keys.
- **Backend** — `httpx.Client` uses `follow_redirects=False`.
- **Storage** — Hot-path indexes on `api_keys`, `usage_events`,
  `ui_sessions`.
- **Admin UI** — Key labels must match
  `^[a-zA-Z0-9_.-]{1,64}$`.

### Fixed

- `QueryPolicyEngine.compute_cache_key` no longer raises
  (Pydantic v2 regression).

### Internal

- `Container.reload()` serialized by a `threading.RLock`.
