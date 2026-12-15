# Qualification harness

Decision D-5 in [docs/decisions-v1.md](../../docs/decisions-v1.md): a
profile is qualified only against the real software, at a pinned version,
populated with the synthetic dataset `silene-synthetic-v1`. The workflow
[`.github/workflows/qualification.yml`](../../.github/workflows/qualification.yml)
runs it in CI (one job per profile and version); the same scripts run
locally.

## Dataset

```sh
python scripts/qualification/make_dataset.py --seed 20261214 --out /tmp/silene-synthetic-v1.json
```

CC0, standard library only, deterministic: the same seed gives the same
bytes and the same fingerprint (`fingerprint_sha256`, printed on stderr).
Only the generator is in the repository.

240 records: 200 public, 20 private, 10 public with a non-approved field
(`internal_note`), 10 edge cases (`edge_cases`: ARK with `/` and `%`,
Unicode NFC and NFD, dates `1850`, `1850?`, `ca. 1700`, `[18..]`,
multi-valued fields, missing title). Three collections, one private.

Every private thing carries a canary, `SILENECANARY` + 12 hexadecimal
characters: `grep -r SILENECANARY` over any Silene output finds a leak, and
`canaries[].label` in the dataset says which thing leaked. The one expected
exception is `internal_note`, public in the source and never approved by a
mapping.

`roles` marks the records tests look for: `private_item`,
`private_value`, `private_media`, `private_primary_media`,
`private_first_title`, `link_to_private`, `linked_from_public`,
`in_private_collection`, `unapproved_field`, `toggle_visibility` (TST-08)
and `delete` (TST-16).

## Omeka S (4.2.1 and 4.1.1)

```sh
export SILENE_QUAL_WORKDIR=/tmp/silene-qualification   # never inside the repository
scripts/qualification/omeka_s/mariadb_local.sh        # sandbox only; CI uses mariadb:11.4
scripts/qualification/omeka_s/install.sh 4.2.1        # prints the URL (port 8421; 4.1.1: 8411)
python scripts/qualification/omeka_s/populate.py \
    --dataset /tmp/silene-synthetic-v1.json --instance-dir "$SILENE_QUAL_WORKDIR/omeka-4.2.1"
python scripts/qualification/omeka_s/record_fixtures.py \
    --dataset /tmp/silene-synthetic-v1.json --instance-dir "$SILENE_QUAL_WORKDIR/omeka-4.2.1"
scripts/qualification/omeka_s/stop.sh 4.2.1
```

- `install.sh` downloads the official archive, checks its pinned SHA-256,
  writes `config/database.ini`, starts `php -S` with a router (the
  `.htaccess` rewrite), installs by a scripted POST to `/install`, and
  inserts a bootstrap API key in SQL. The key serves `populate.py` only:
  Silene reads anonymously. Throwaway credentials go to
  `credentials.json` (mode 600) in the instance directory, and
  `instance.env` lists the variables the tests read.
- `populate.py` creates item sets, items, values (private ones with
  `is_public: false`), `resource:item` links and HTML media through the
  REST API, and writes `omeka-ids.json` (dataset id -> Omeka `o:id`).
  Idempotent: records already present are kept.
- `record_fixtures.py` writes anonymous responses into
  `tests/fixtures/omeka_s/<version>/`, filtered to the dataset's records.

Both versions install and run on PHP 8.3.

## Qualification suite (lot L4-e)

```sh
set -a; . "$SILENE_QUAL_WORKDIR/omeka-4.2.1/instance.env"; set +a
export SILENE_QUAL_DATASET=/tmp/silene-synthetic-v1.json
export SILENE_QUAL_OMEKA_IDS="$SILENE_QUAL_WORKDIR/omeka-4.2.1/omeka-ids.json"
export SILENE_QUAL_REPORT=/tmp/qualification-report-omeka_s-4.2.1.json
pytest -m qualification --no-cov -p no:randomly tests/qualification/omeka_s
```

Without `SILENE_QUAL_OMEKA_URL` every test is skipped. The suite checks:

- detection (`confirmed`, the installed version);
- a full synchronisation: exactly the public items stored, each with its
  public title, and no `SILENECANARY` anywhere in the store;
- TST-07/TST-21: a crawl of every public surface (search in JSON,
  JSON-LD and CSV, facets and their filters, every record, manifests,
  suggestions, OAI-PMH lists and records, headers included) finds no
  canary, after a control proving Omeka's own anonymous API does show
  some (`internal_note`, and `o:title` when the first title is private);
- TST-08: items made private at the source leave search and records and
  become `deleted` in OAI-PMH after a full synchronisation, then come
  back once public again (the items are restored in any case);
- TST-16, only with `SILENE_QUAL_DESTRUCTIVE=1`: items deleted at the
  source leave the store with a tombstone, are re-created by
  `populate.py` (which rewrites `omeka-ids.json`) and served under their
  new ids;
- a paused synchronisation resumes from its checkpoint page.

`SILENE_QUAL_REPORT` receives a JSON report: version, dataset
fingerprints, each test's outcome, facts (counts, pages, duration),
`qualified` (at least one test passed, none failed) and the CI run URL.
The workflow runs TST-16 (its instance is thrown away) and uploads the
report as an artifact.

Omeka S 4.1.1 answers `500` to `DELETE /api/items/{id}` for an item with
media although the item is deleted (a Doctrine error while rendering the
answer): the harness checks the deletion with a keyed `GET` (`404`).

## SRU, on Zebra 2.2.7 (lot L5-a)

```sh
sudo apt-get install idzebra-2.0-utils=2.2.7-1.1build1 \
    libidzebra-2.0-mod-dom=2.2.7-1.1build1 yaz=5.34.0-1build4   # Ubuntu 24.04
export SILENE_QUAL_WORKDIR=/tmp/silene-qualification   # never inside the repository
export SILENE_QUAL_DATASET=/tmp/silene-synthetic-v1.json
scripts/qualification/sru_zebra/install.sh            # prints the URL (ports 8210 and 8211)
set -a; . "$SILENE_QUAL_WORKDIR/sru-zebra/instance.env"; set +a
python scripts/qualification/sru_zebra/record_fixtures.py \
    --url "$SILENE_QUAL_SRU_URL" --bare-url "$SILENE_QUAL_SRU_BARE_URL"   # optional
export SILENE_QUAL_REPORT=/tmp/qualification-report-sru-zebra-2.2.7.json
pytest -m qualification --no-cov -p no:randomly tests/qualification/sru_zebra
scripts/qualification/sru_zebra/stop.sh
```

The generic SRU client is qualified as a protocol, in SRU 1.1 and 1.2;
Zebra is the server it runs against, never a profile (level B at most,
decision I-40). No Docker, no download: the packages come from apt at
exact versions, and the configuration is in `sru_zebra/conf/`.

- `project.py` projects the dataset into two MARCXML databases of one
  server: `public` (the 220 records with `public: true`) and `autre`
  (the 20 private records, with their canaries). A public record's
  private values and media are not projected; `internal_note`, the
  non-approved field, goes to MARC 590, which the server serves (and
  turns into `dc:source` in Dublin Core). The dataset's fingerprint does
  not change.
- `install.sh` checks the Zebra and YAZ versions, indexes both databases
  into one register with a shadow register (the tests withdraw and
  restore records while the server runs), and starts `zebrasrv` on
  `127.0.0.1`: port 8210 answers a ZeeRex explain (SRU 1.2; `cql.allRecords`,
  `rec.id`, schemas `marcxml` and `dc`, `maximumRecords` 50), port 8211
  the same databases with an explain that describes nothing. It writes
  `instance.env`. `stop.sh` stops the server it started (its pid file).
- `record_fixtures.py` writes the server's answers into
  `tests/fixtures/sru/zebra-2.2.7/` and the detection corpus
  (`tests/fixtures/detection/`).

Without `SILENE_QUAL_SRU_URL` every test is skipped. The suite checks,
in SRU 1.2 and 1.1 (a transport rewrites the version Silene asks for),
in Dublin Core and in MARCXML:

- detection: `protocol_recognized` from the real explain, without naming
  the software; nothing from the port whose explain describes nothing;
- a full synchronisation reads exactly `numberOfRecords` records (220),
  every record of `public` and none of `autre`, with their titles;
- a crawl of the public surfaces and a dump of the store hold none of
  `autre`'s canaries nor the `internal_note` ones, after a control
  proving the server does serve them;
- a record withdrawn from the index (`zebraidx delete`, then `commit`)
  leaves after a full run, with a tombstone since it was served, by
  difference and with the identifier index `rec.id`; restored, it comes
  back; synchronised while the publication is closed, it leaves no trace;
- the identifier index is checked before it is trusted: in SRU 1.1 the
  exact relation is `exact`, which this server maps to a search that
  silently finds nothing, so the run stops with `id_index_unusable` and
  withdraws nothing;
- a record in another schema than asked (`record_schema_mismatch`), a
  refused listing (`enumeration_refused`, level D) and an unknown
  database (`backend_rejected_request`) fail the run, withdrawing nothing.

Observed on this server, and handled by the client: an explain without a
`version` is answered in SRU 2.0; a `searchRetrieve` without
`maximumRecords` returns no record; an unknown `recordSchema` gives a
surrogate diagnostic (66) per record; `startRecord` past the end gives
diagnostic 61; an unknown database answers HTTP 404 with an HTML page;
`*` and `?` in a quoted term are masks unless escaped.
