# Operating Silene

This guide is for the person who keeps Silene running. The commands are
those of `silene`; every one has its page in the console as well. The
full reference is [README, Operator CLI](../../../README.md#operator-cli)
and [INSTALL](../../../INSTALL.md).

## Where Silene keeps its data

Everything lives under `SILENE_HOME` (`/var/lib/silene` on a server):
the configuration versions, the state database (keys, jobs, usage), the
copy of your records (the mirror store), the backups and the secrets.
`SILENE_HOME` must be on a local disk: a network share is refused.
`silene print-paths` shows the paths in use; `silene selfcheck` checks
what the store needs.

## The dashboard

The console opens on a dashboard of seven zones: publication, source,
collections, synchronisation, usage, security and maintenance. Each
indicator is *ok*, *advice*, *incident* or *unknown*, with the date it
was measured and the action to take. *ok* always means a check ran;
what was not measured stays *unknown*.

## Synchronisation

With a copy (Omeka S, OAI-PMH, SRU, files), Silene reads the source on a
schedule and serves its own copy. A synchronisation can be paused,
resumed or cancelled; one interrupted by a crash resumes at its last
checkpoint. Silene checks again within 24 hours what is still public at
the source (files excepted): past that delay, it suspends the publication rather than
serve a record that may have become private.

## Configuration versions and rollback

Each change of the configuration is a numbered version. The *History*
page, or `silene config revisions` and `silene config rollback N`, go
back to an earlier one by writing a new version with its content. A
rollback that would expose more than today asks for an explicit
confirmation. See [INSTALL, configuration revisions](../../../INSTALL.md#configuration-revisions-seed-and-rollback).

## Backup and restore

- `silene backup create` (or *Maintenance* in the console) writes a
  `.silene-backup` archive, the service running or not, the copy of your
  records included unless you pass `--without-mirror`.
- `silene backup verify NAME` checks every file of an archive.
- `silene backup restore NAME` restores it, on this computer or on a
  fresh one. After a restore, the publication stays suspended until you
  resume it: check first, publish again second.
- Silene never deletes a manual backup; the dashboard advises when they
  take too much room.

A backup holds no credential of your source: they are entered again
after a restore on another installation.

## Updates

An update first backs up the data, then migrates it; a failed migration
restores the backup. On a server, `install.sh --upgrade` installs the
new version beside the old one and can roll back to it. See
[INSTALL, updating and rolling back](../../../INSTALL.md#updating-and-rolling-back-decision-i-12).

## Publishing on a network

On a server, the *Network* page declares the public address, HTTPS and
the reverse proxy you trust; Silene then refuses any other address. The
proxy examples (Caddy, nginx, Apache, Traefik) are in
[INSTALL, reverse proxy](../../../INSTALL.md#deploying-behind-a-reverse-proxy).

## Monitoring

- `/v1/livez` says the process answers; `/v1/readyz` that it can serve.
- `/metrics` (Prometheus) needs the administration key or a dedicated
  token.
- The logs are one JSON line per request, without secrets.
- The usage log, shown on the *Usage* page, is kept 30 days by default.

## Suspending, unpublishing and removing

The dashboard's suspension stops every public surface at once, until you
resume. The *Remove Silene* page unpublishes, revokes every partner key,
stops the jobs, deletes the copy (deleted records then answer as deleted
to aggregators) and exports your data. See
[INSTALL, removing Silene](../../../INSTALL.md#removing-silene).

## Limits

- One server, one configuration, one institution: no multi-tenant.
- The copy is a SQLite file: one Silene process per `SILENE_HOME`.
- Pagination stops at the depth of the security profile (2 000 records
  by default); OAI-PMH is the way to harvest everything.
- Performance is measured on 250 000 synthetic records on a CI runner,
  not on the reference workstation: see [docs/perf](../../perf/mirror-250k-2026-12.md).
- Disk: plan three times the size of the copy on the disk of
  `SILENE_HOME` (a full synchronisation builds the new generation beside
  the active one, and a backup is one more copy). Measured: 755 MB for
  250 000 synthetic records.
- After the machine restarts, the first searches read the copy from the
  disk and can take several seconds on a large catalogue; the usual speed
  comes back after them.
- Reading a search engine live, Silene sends it at most
  `backend.max_concurrent_requests` searches at once (5 by default,
  expert configuration), per Silene process: with several workers, the
  source receives up to workers × that value (`/admin/v1/status` shows
  it). A call that finds no free place within a second answers
  `503 backend_saturated`. After `backend.circuit_breaker.failure_threshold`
  failures in a row (5), Silene stops calling the source for
  `open_seconds` (30 s), then tries once. Searches slower than the
  time-out stop it only when they come from two callers at least: one
  caller with costly searches slows itself down, not everyone. Each
  public caller has at most `rate_limit.public_max_inflight` requests
  running at once (2), per process.
