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
- TODO: Generic OAI-PMH beyond Dublin Core (lot L5-c, decision I-48).
  The generic connector is qualified on `oai_dc` with the `oai-dc-v1`
  profile; the MARCXML, LIDO and EAD kinds over OAI-PMH use the same
  harvester but are not qualified on a real repository, and the suite
  checks only the OAI-PMH envelope of a MARC answer (no MARC21slim
  schema in `tests/fixtures/xsd`). AtoM and CollectiveAccess jobs (lots
  L5-f, L5-h) are to run the same suite and add their lines.
