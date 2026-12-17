# Deferred TODOs (explicitly out of current scope)

Items historically listed here as "deferred" have since landed:
OpenSearch and Solr adapters, admin UI, persistent API key store, Redis rate
limiting and cache, OAI-PMH provider + importers,
IIIF manifest redirect. Keep this file as the ground-truth list of
what is *still* deliberately deferred.

- TODO: First-class IIIF proxy. The current ``/v1/manifest/{id}``
  endpoint is a stable 302 redirect to the upstream manifest URL
  held in ``links.iiif_manifest``. A full proxy that rewrites image
  service URLs, caches manifests and signs access tokens is a
  larger piece of work.
- TODO: Encrypted backups (spec V1 OPS-04, decision I-10). A
  `.silene-backup` never holds a secret, so a restore on another
  installation asks for the source credentials again. An encrypted
  variant that carries the secrets too waits for a pilot's need and an
  ADR (decision I-10: `cryptography`, AES-GCM and scrypt); no
  cryptographic dependency is added before.
- TODO: Upload of a backup from the console. `POST
  /admin/v1/backups/upload` takes the archive as the raw request body;
  the Maintenance page shows the backups folder to copy an archive into
  instead. The setup assistant's form parser
  (`app/admin_ui/assistant/upload.py`, L6-f) could carry it.
- TODO: Selective harvesting (decision I-37). The setup assistant
  copies the whole source and publishes the collections ticked;
  harvesting only some OAI-PMH sets or Omeka S item sets, as an option
  of the expert configuration, waits for the volume measurements of
  lot L8.
- TODO: SRU direct mode (decision I-40). An SRU source is read in mirror
  mode only (lot L5-a): searching an SRU server live, with CQL built by
  Silene from public queries, waits until after V1. Also deferred: the
  `scan` operation, and SRU 2.0 (outside the supported range).
- TODO: Koha items (lot L5-d, decisions I-32, I-44, I-46). The Koha
  connector never reads items (952, 995): publishing them is a widening
  whose confirmation must name the reconciliation delay of the
  `OpacHiddenItems` rules. The reader (`app.sync.koha.record_document`,
  `include_items`) and the format choice (`choose_prefix`, `409
  koha_items_unavailable`) are ready; the source setting, its
  confirmation screen and an item mapping are not.
- TODO: AtoM beyond Dublin Core (lot L5-g, decision D-5). The AtoM
  profile reads `oai_dc` only: EAD 2002 over OAI-PMH (`oai_ead`, the
  hierarchy below a collection root, which AtoM's Dublin Core does not
  carry) and digital objects are outside the V1 qualification. The
  simple assistant reads an AtoM site as a generic OAI-PMH repository
  (level B); an AtoM path in the assistant (the profile, its sets
  chosen as collections) waits until after V1.
- TODO: Generic OAI-PMH beyond Dublin Core (lot L5-c, decision I-48).
  The generic connector is qualified on `oai_dc` with the `oai-dc-v1`
  profile; the MARCXML, LIDO and EAD kinds over OAI-PMH use the same
  harvester but are not qualified on a real repository, and the suite
  checks only the OAI-PMH envelope of a MARC answer (no MARC21slim
  schema in `tests/fixtures/xsd`). The AtoM job (lot L5-f) and the
  CollectiveAccess job (lot L5-h) run the same suite.
- TODO: CollectiveAccess at level A (lots L5-h, L5-i, decision I-45). In
  Providence 2.0.12 the dedicated role cannot be made read-only (GraphQL
  `Edit` accepts its writes) and no answer the account reads names the
  version: the profile stays C until the maintainer revises I-45 (or a
  later Providence offers both). Also deferred: a CollectiveAccess path
  in the simple assistant (the account, the access codes, a support
  sheet for creating the role; the expert imports page and the API are
  the way in), media files of representations, incremental reads (the
  GraphQL search lists no deletion), and CollectiveAccess's user
  interface write points, which the harness did not exercise.
- TODO: A PMB profile (lot L5-j0, decisions D-5, I-43, I-47). The PMB
  8.1.1.8 harness runs in CI and the generic OAI-PMH connector is
  qualified on PMB's outgoing OAI connector; PMB has no profile of its
  own yet (detection signature, proof of version, level A possible), and
  no lot of the plan carries it. Also for the maintainer: PMB's default
  base URL (`ws/connector_out.php?source_id=N`) carries a query string,
  which Silene refuses (OAI-PMH 2.0 §3.1.1); an installation needs a
  rewrite rule (INSTALL.md) until that is decided. The forge is not
  always reachable from GitHub's runners: the CI caches the pinned
  archive (I-50); a mirror is needed only if two nightly runs in a row
  end « not run » with an empty cache.
- TODO: Distributed load on the source (decision I-61). Each public
  caller has its own share of calls at once and one caller's time-outs
  never open the breaker, but three callers or more (several IPv4
  addresses, several IPv6 /64) can still fill
  `backend.max_concurrent_requests`, and two can still open the breaker
  with time-outs. A distributed attack is for an application firewall in
  front of Silene, outside V1. Also deferred: a share per key for a
  partner serving many users through one key, and a bounded truncation
  (`*`) common to the three engines, should a user ask for it.
