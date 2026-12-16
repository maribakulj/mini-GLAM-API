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

`pytest` exits 0 when every test is skipped (an instance's URL missing):
such a step would be green and qualify nothing. So each `pytest -m
qualification` step of the workflow is followed by
`check_report.py REPORT`, which fails unless the report says
`"qualified": true` and every test passed (in CI nothing is skipped: a
destructive test skipped is a TST-16 not proven). A harness step
(preflight, Koha's SRU sentinel: `QUALIFIES = False`, `qualified: false`
by design) is checked with `--harness`: every test passed, every one a
harness check. The browser steps (the simple assistant, Omeka S and
Koha) load the qualification conftest as a plugin
(`-p tests.qualification.conftest`; `tests/browser` has its own) to
write their own report, `qualification-report-browser-*.json`, checked
the same way. Checking the report rather than failing on a missing URL
when `CI` is set keeps the unit CI's browser job, which collects the
qualification browser tests without an instance, as it is, and catches
any other cause of an all-skipped step.

Omeka S 4.1.1 answers `500` to `DELETE /api/items/{id}` for an item with
media although the item is deleted (a Doctrine error while rendering the
answer): the harness checks the deletion with a keyed `GET` (`404`).

## SRU, on Zebra 2.2.7 (lot L5-a)

```sh
sudo apt-get install idzebra-2.0-utils=2.2.7-1.1build1 \
    idzebra-2.0-common=2.2.7-1.1build1 \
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

## Koha 25.11.11, with koha-testing-docker (lot L5-b)

```sh
export SILENE_QUAL_WORKDIR=/tmp/silene-qualification   # never inside the repository
export SILENE_QUAL_DATASET=/tmp/silene-synthetic-v1.json
scripts/qualification/koha/install.sh marc21           # or unimarc; 15 to 25 minutes
set -a; . "$SILENE_QUAL_WORKDIR/koha-marc21/instance.env"; set +a
SILENE_QUAL_REPORT=/tmp/qualification-report-koha-preflight-marc21.json \
    pytest -m qualification --no-cov -p no:randomly \
    tests/qualification/koha/test_preflight_koha.py tests/qualification/koha/test_sru_sentinel_koha.py
python scripts/qualification/koha/record_fixtures.py \
    --instance-env "$SILENE_QUAL_WORKDIR/koha-marc21/instance.env"   # optional
# The simple assistant in a browser (lot L5-d), before any change.
SILENE_TEST_BROWSER=required pytest -m "browser and qualification" --no-cov -p no:randomly \
    tests/browser/test_l5d_qualification_koha.py
# The Koha profile (lot L5-d), with the preflight and the sentinel; its
# last tests change records at the source (koha.sh mutate).
SILENE_QUAL_DESTRUCTIVE=1 SILENE_QUAL_REPORT=/tmp/qualification-report-koha-25.11.11-marc21.json \
    pytest -m qualification --no-cov -p no:randomly tests/qualification/koha
# The generic OAI-PMH suite (lot L5-c) last: it starts from the state the
# descriptor says, and changes records too.
SILENE_QUAL_DESTRUCTIVE=1 SILENE_QUAL_REPORT=/tmp/qualification-report-oai-generic-koha-25.11.11-marc21.json \
    pytest -m qualification --no-cov -p no:randomly tests/qualification/oai_generic
scripts/qualification/koha/koha.sh logs marc21         # into $DIR/logs
scripts/qualification/koha/stop.sh marc21
```

Koha is qualified on 25.11, in MARC21 and in UNIMARC, one instance per
flavour (decision I-46). The harness is koha-testing-docker (KTD), as D-5
says, with everything pinned in `koha/koha.sh` (I-48, I-49):

- Koha at tag `v25.11.11-1` (commit `7a92d045b19e`, checked after a
  shallow clone of the official repository's GitHub mirror, and
  `Koha.pm` declaring `25.11.11.000`);
- KTD at commit `7eb2fcdf1f09` (branch 25.11): its
  `docker-compose-light.yml`, `run.sh` and templates;
  koha-misc4dev at commit `b216e7de97bc` (main), mounted over the
  image's copy;
- images by digest: `koha/koha-testing:25.11-bookworm` (the image list
  `sha256:27fa7f2d…`, pushed 2026-11-26; the tag is rebuilt every month),
  `mariadb:10.5` and `memcached:1.6` (KTD's defaults). Each is pulled in
  three attempts, Docker Hub, `mirror.gcr.io` (same digest), Docker Hub;
  `docker login` happens only in the workflow, and only if the secret
  `DOCKERHUB_TOKEN` exists (with the variable `DOCKERHUB_USERNAME`).
  A pull rate limit ends the run with exit 75 and a purged digest with
  76: the JSON report says `not_run` and why, no version is recorded,
  and neither counts as a harness failure (I-48).

Run it as a non-root user: KTD gives Koha's instance user the caller's
uid, and Apache refuses to serve as root. One instance at a time on a
host: KTD publishes ports 8080 (OPAC) and
8081 (staff interface), the harness 9998 (Zebra's public Z39.50/SRU
server, turned on through KTD's `koha-sites.conf` template:
`ENABLE_SRU`, for lot L5-e's sentinel).

- `koha/project.py` projects the dataset for one flavour, without
  changing its fingerprint: `records.xml` (MARCXML, items included),
  `setup.sql`, `koha-oai.yaml`, `deleted.txt` and `projection.json`
  (cases, sets and where each canary lives in Koha's database). Every
  record carries its dataset id in 035$a (UNIMARC 001 is Koha's
  biblionumber). The cases:
  - the 20 private records: 15 suppressed from the OPAC (942$n = 1,
    `OpacSuppression`), 5 loaded then deleted (`deletedbiblio`,
    `OAI-PMH:DeletedRecord` = `persistent`);
  - a private media is a hidden item (item type `SLNRES`, rule
    `OpacHiddenItems: itype: [SLNRES]`) whose public note holds the
    canary; a public media, or a record without media, a visible item
    (`SLNDOC`, library `SLN`); 243 items;
  - `internal_note` is the first item's non-public note: MARC21 952$x,
    hidden at the OPAC by Koha's default framework; UNIMARC 995$z, which
    it does not hide (with `include_items`, Koha's OAI-PMH serves it);
  - a private value is a subfield hidden at the OPAC: MARC21 541$a
    (hidden by the default framework), UNIMARC 317$a (made hidden by
    `setup.sql`);
  - collections are OAI sets through 977$a, except the private one
    (Koha's sets have no visibility; its two canaries are listed as not
    projected); `silene-v1-retraits` holds only the deleted records;
  - a patron (`SILENE-P0001`) has a canary in its circulation note,
    derived from the label `koha:patron:borrowernotes` like the
    dataset's own.
- `setup.sql` sets the preferences (`OAI-PMH`, `OAI-PMH:archiveID`,
  `OAI-PMH:DeletedRecord`, `OAI-PMH:ConfFile`, `OpacSuppression`,
  `OpacHiddenItems`, `OpacHiddenItemsHidesRecord`), adds 942$n to the
  UNIMARC default framework (a fresh UNIMARC install has no such row,
  bug 38330 maps it on upgrades only), the library, item types, patron
  category and patron, and the sets with their mappings.
  `koha-oai.yaml` gives Koha's own three formats, with
  `include_items: 1` for `marc21` and 0 for `marcxml`.
- `koha/install.sh` (`koha.sh install`) clones the sources, pulls the
  images, writes KTD's `.env` (`SKIP_L10N=yes`, the runner's uid) and
  starts KTD; once `/ktd_ready` exists it runs `koha/container/setup.sh`
  in the container: `setup.sql`, `bulkmarcimport.pl`, the deletions
  (`delete_biblios.pl`), `build_oai_sets.pl` (deleted records
  included), a full Zebra rebuild and KTD's restart. `export_ids.py`
  then maps dataset ids to biblionumbers (`koha-ids.json`, sample data
  left out, every record checked live or deleted as projected), and
  `instance.env` lists the variables the tests read.
- `koha/record_fixtures.py` writes `tests/fixtures/koha-25.11.11/<flavour>/`:
  OAI-PMH answers by set and by case, two errors, the OPAC home page
  (CSRF tokens redacted) and SRU answers, each answer checked to name only
  dataset records.

The preflight suite (`tests/qualification/koha/test_preflight_koha.py`,
skipped without `SILENE_QUAL_KOHA_OAI_URL`) is a harness check
(`QUALIFIES = False`): its tests must pass, are listed in the report's
`harness_checks`, and qualify nothing by themselves (`qualified: false`
when they run alone). It runs before any change: its counts are the
installed projection's. It checks, in Koha's database through
`koha-mysql`, that every canary is where the projection put it (and the
deleted ones nowhere else), the preferences, the framework rows, the
items by type, the suppressed records and the sets; then that OAI-PMH
answers `Identify` with `deletedRecord` `persistent`, that the OPAC
carries the version's asset suffix (`_25.1111000`) on at least two
assets, and that SRU answers `explain`. What `GetRecord` answers for a
suppressed and a deleted record goes to the report as facts.

The SRU sentinel (lot L5-e, `tests/qualification/koha/test_sru_sentinel_koha.py`,
decision I-41) runs with the preflight and is a harness check too: it
asks Zebra's public server, anonymously, for each suppressed record by
`rec.id` and finds it, canaries included, and finds every item's
non-public note (952$x, 995$z) (bug 42952); the OPAC-hidden subfield and
hidden items go to the report as facts. Should it fail on a tested line
(bug 42952 fixed there), decision I-41 is to be revised.

## The Koha profile's suite (lot L5-d)

`tests/qualification/koha/test_qualification_koha.py` (skipped without
`SILENE_QUAL_KOHA_OAI_URL` and `SILENE_QUAL_OAI_REPOSITORY`) qualifies
the Koha profile on the instance: detection `confirmed` at the installed
version from the OPAC's and the OAI-PMH addresses (I-43), the profile's
level (C while the entry is experimental, A once certified on this line
and flavour) and the generic fallback's (B); a full synchronisation of a
`koha` source (MARCXML chosen by namespace, the instance's flavour, its
mapping profile) storing exactly what Koha serves, in its sets, with the
dataset's titles, no barcode and no canary; the canary crawl of every
public surface; the other flavour refused; a run interrupted at its third
page resumed at its checkpoint. With `SILENE_QUAL_DESTRUCTIVE=1`, last:
942$n set (`mutate hide`), withdrawn at the next incremental (TST-08);
the record's items hidden by an `OpacHiddenItems` rule (`mutate
hide-items`: the rule changes, not the record, whose datestamp is
recorded as a fact), withdrawn by the full reconciliation (I-44), the
rule restored (`show-items`); a deletion at the source withdrawn
(TST-16). It takes its records from the end of the descriptor's
`mutable` list.

`koha.sh mutate` keeps the descriptor current
(`oai_repository.py apply`): each change moves the record between
`public`, `hidden` and `deleted` and takes it out of `mutable`, so the
generic suite, run after it in the same job, starts from what Koha
serves then. The browser test (`tests/browser/test_l5d_qualification_koha.py`)
takes the simple assistant from screen 0 to the go-live with the OPAC's
address, in French and English: version confirmed, flavour proposed and
confirmed, every set published (the set of withdrawn records, empty at
the source, accepted knowingly), and the public API answering without a
canary.

## AtoM 2.10.2, with its development compose file (lot L5-f)

```sh
export SILENE_QUAL_WORKDIR=/tmp/silene-qualification   # never inside the repository
export SILENE_QUAL_DATASET=/tmp/silene-synthetic-v1.json
sudo sysctl -w vm.max_map_count=262144                 # Elasticsearch 7
scripts/qualification/atom/install.sh                  # 15 to 30 minutes
# instance.env is in the GITHUB_ENV format: "/;oai" is not shell-safe.
while IFS= read -r line; do export "$line"; done < "$SILENE_QUAL_WORKDIR/atom/instance.env"
SILENE_QUAL_REPORT=/tmp/qualification-report-atom-preflight.json \
    pytest -m qualification --no-cov -p no:randomly tests/qualification/atom/test_preflight_atom.py
python scripts/qualification/atom/record_fixtures.py \
    --instance-env "$SILENE_QUAL_WORKDIR/atom/instance.env"   # optional, before any change
# The AtoM profile (lot L5-g); its last tests change descriptions (atom.sh mutate).
SILENE_QUAL_DESTRUCTIVE=1 SILENE_QUAL_REPORT=/tmp/qualification-report-atom-2.10.2.json \
    pytest -m qualification --no-cov -p no:randomly tests/qualification/atom
# The generic OAI-PMH suite (lot L5-c) last, from the state the descriptor says.
SILENE_QUAL_DESTRUCTIVE=1 SILENE_DISCOVERY_TIMEOUT=10 \
    SILENE_QUAL_REPORT=/tmp/qualification-report-oai-generic-atom-2.10.2.json \
    pytest -m qualification --no-cov -p no:randomly tests/qualification/oai_generic
scripts/qualification/atom/atom.sh logs                # into $DIR/logs
scripts/qualification/atom/stop.sh
```

AtoM is qualified on 2.10.2 (decision D-5) with the development compose
file of its own repository (`docker-compose.dev.yml`), everything pinned
in `atom/atom.sh` (I-48, I-49):

- AtoM at tag `v2.10.2` (commit `02a70b8a4b23`, checked after a shallow
  clone, and `qubitConfiguration::VERSION` declaring `2.10.2`);
- images by digest, each the image list's, read on 2026-12-16:
  `php:8.3-fpm-alpine` and `composer:2` (the Dockerfile's `FROM` and
  `COPY --from`, rewritten to the digests in `Dockerfile.silene`),
  `nginx`, `percona/percona-server:8.4`, `memcached` and
  `docker.elastic.co/elasticsearch/elasticsearch-oss:7.10.2`. Docker
  Hub's are pulled in three attempts, Docker Hub, `mirror.gcr.io` (same
  digest), Docker Hub; Elastic's from its registry three times. Exit 75
  (pull rate limit) and 76 (purged digest) are « not run », as for Koha.
- AtoM's image is built from the repository's Dockerfile (composer and
  npm as its lock files say); `SILENE_QUAL_ATOM_IMAGE` names one built
  beforehand on a host whose containers cannot reach the downloads, and
  `SILENE_QUAL_ATOM_COMPOSE_EXTRA` adds a compose file last on a host
  that refuses what the compose file asks (memlock for Elasticsearch);
  the CI uses neither. The job worker and gearmand are not started: the
  harness runs no job.

One instance at a time on a host: port 63001 (nginx: the site and
`/;oai`), 63002 (Elasticsearch) and 63003 (MySQL) on the loopback.

- `atom/project.py` projects the dataset without changing its
  fingerprint: `descriptions.csv` for `csv:import` (legacy id = dataset
  id, kept in AtoM's keymap), `setup.sql` and `projection.json`. The
  cases: 215 published descriptions; 15 drafts (publication status
  draft); 5 non-communicable descriptions (published, read denied to the
  anonymous group in `acl_permission`); a private fonds in draft with 5
  descriptions; two published fonds, one with a series, so fonds ›
  series › item. 80 canaries are placed (titles, scope and content,
  access points, archivist's notes, notes AtoM keeps out of its Dublin
  Core); the media canaries are not projected (AtoM's digital objects are
  outside its OAI-PMH Dublin Core), and the file says so.
- `atom/install.sh` (`atom.sh install`) runs `atom/container/setup.sh` in
  the AtoM container: `tools:install`, `tools:atom-plugins add
  arOaiPlugin`, `csv:import`; then `setup.sql` through MySQL (OAI-PMH
  without authentication, repository code `silene`, 50 records per
  page, the anonymous group denied the non-communicable descriptions),
  the search index and caches rebuilt, PHP restarted. `export_ids.py`
  maps dataset ids to AtoM's (`atom-ids.json`: object id, OAI local
  identifier, slug, published), `oai_repository.py` writes the generic
  suite's descriptor, and `instance.env` lists the variables the tests
  read (in the `GITHUB_ENV` format).
- `atom.sh mutate modify|hide|show|delete` (dataset ids on stdin) runs
  `atom/container/mutate.php` through AtoM's own model (`tools:run`): a
  title suffix, back to draft, published again, a deletion; then updates
  the descriptor. It is the harness changing its own instance: Silene
  only reads AtoM.
- `atom/record_fixtures.py` writes `tests/fixtures/atom-2.10.2/`: the
  OAI-PMH answers by set and by case, two errors and the EAD export that
  proves the version, each answer checked to name only dataset records.

The preflight (`tests/qualification/atom/test_preflight_atom.py`,
skipped without `SILENE_QUAL_ATOM_OAI_URL`, `QUALIFIES = False`) checks,
in AtoM's database, that every canary is where the projection put it,
the OAI settings and the plugin, the permissions denied, the statuses
and the three levels of description; then `Identify` (`deletedRecord`
`no`) and the public proof of version.

**The version proof (I-43), the harness's conclusion.** Searched on the
2.10.2 instance, anonymously: AtoM's OAI-PMH answers (`Identify`,
`ListMetadataFormats`, `ListSets`, records, errors) name no version, nor
do the public pages, their assets (no version suffix) or the static
files (`package.json` says `0.0.0`). The EAD 2002 export of a public
description (`/<slug>;ead?sf_format=xml`, open to anonymous users like
the description itself) does: `<eadheader><profiledesc><creation>Generated
by Access to Memory (AtoM) 2.10.2 <date …>`, written from
`qubitConfiguration::VERSION`. It is a proof of the same origin as
`Identify` on `/;oai`, which proves the structure; the two together
confirm AtoM 2.10.2 (`detect` on the site's address: three waves of
probes, `Identify` with the other products' probes, then `ListRecords`
once `Identify` matched, then the export; under a second on the
instance). The export holds the description's
subtree: detection asks it for the last record of the first
`ListRecords` page that is not a collection root (an item, about 0.1 s;
a series of 55 items took 2 s on the instance). An AtoM whose OAI-PMH
is open but whose EAD export is refused (a theme, a proxy) is
`probable`: profile C, generic B.

What AtoM 2.10.2 serves over OAI-PMH, recorded by the suites as facts:

- `ListRecords` and `GetRecord` serve published descriptions the
  anonymous group may read; drafts, the private fonds and its
  descriptions, and the non-communicable descriptions answer
  `idDoesNotExist`;
- `ListIdentifiers` checks no permission: it lists the non-communicable
  descriptions' identifiers, datestamps and sets (no metadata);
- `deletedRecord` is `no`: a description deleted or put back in draft is
  absent from every list, its datestamp moved; one published again is
  listed with a new datestamp; changing a child does not change its
  parent's datestamp;
- sets are the published collection roots (`oai:<host>:<code>_<id>`);
  the Dublin Core names no parent (`dc:relation` names the repository);
  the first `dc:identifier` is the description's address;
- departures from the OAI-PMH schema (the descriptor's
  `xsd_deviations`): `xsi:type="dcterms:ISO639-3"` on `dc:language`
  with the `dcterms` prefix undeclared, a `cursor` attribute on the
  `<request>` of resumed lists, empty `<responseDate>` and `<request>`
  in error answers, and `repositoryIdentifier` an IP address on a
  loopback instance (`127.0.0.1`), which the identifier pattern refuses.

## The AtoM profile's suite (lot L5-g)

`tests/qualification/atom/test_qualification_atom.py` (skipped without
`SILENE_QUAL_ATOM_OAI_URL` and `SILENE_QUAL_OAI_REPOSITORY`) qualifies
the AtoM profile on the instance: detection `confirmed` at the installed
version from the site's and `/;oai`'s addresses with the two proofs, the
profile's level (C while experimental, A once certified on this line)
and the generic fallback's (B); a full synchronisation of an `atom`
source (Dublin Core, every set, `oai-dc-v1`) storing exactly what AtoM
serves, in its sets, with the dataset's titles and no parent, no
`GetRecord` when nothing is absent; every withheld description (draft,
non-communicable, private fonds) absent by direct `GetRecord`; the
canary crawl of every public surface; a description Silene serves and
AtoM's lists skip (a recorder drops it) asked again by `GetRecord` and
kept, and a `GetRecord` error failing the run with nothing withdrawn.
With `SILENE_QUAL_DESTRUCTIVE=1`, last: a published description put back
in draft (`mutate hide`) kept by the incremental, withdrawn by the next
full synchronisation after `GetRecord`, a tombstone kept, served again
once published (`mutate show`); a deletion withdrawn (TST-16).

## CollectiveAccess 2.0.12, from its tag archive (lot L5-h)

```sh
export SILENE_QUAL_WORKDIR=/tmp/silene-qualification   # never inside the repository
export SILENE_QUAL_DATASET=/tmp/silene-synthetic-v1.json
scripts/qualification/collectiveaccess/install.sh      # 3 to 5 minutes
set -a; . "$SILENE_QUAL_WORKDIR/collectiveaccess/instance.env"; set +a
SILENE_QUAL_REPORT=/tmp/qualification-report-collectiveaccess-preflight.json \
    pytest -m qualification --no-cov -p no:randomly \
    tests/qualification/collectiveaccess/test_preflight_collectiveaccess.py
python scripts/qualification/collectiveaccess/record_fixtures.py \
    --instance-env "$SILENE_QUAL_WORKDIR/collectiveaccess/instance.env"   # before any change
# The CollectiveAccess profile (lot L5-i); its last tests change objects (ca.sh mutate).
SILENE_QUAL_DESTRUCTIVE=1 SILENE_QUAL_REPORT=/tmp/qualification-report-collectiveaccess-2.0.12.json \
    pytest -m qualification --no-cov -p no:randomly tests/qualification/collectiveaccess
# The generic OAI-PMH suite (lot L5-c) last, on CollectiveAccess's provider.
SILENE_QUAL_DESTRUCTIVE=1 SILENE_DISCOVERY_TIMEOUT=10 \
    SILENE_QUAL_REPORT=/tmp/qualification-report-oai-generic-collectiveaccess-2.0.12.json \
    pytest -m qualification --no-cov -p no:randomly tests/qualification/oai_generic
scripts/qualification/collectiveaccess/ca.sh logs      # into $DIR/logs
scripts/qualification/collectiveaccess/stop.sh
```

Needs PHP 8.3 (curl, gd, intl, mbstring, mysqli, pdo_mysql, xml, zip,
bcmath), composer 2, docker and python3 on the host. Everything is
pinned in `collectiveaccess/ca.sh` (I-48, I-49):

- Providence's archive of tag `2.0.12` as GitHub serves it, by SHA-256
  (`04bc8895…`), the commit it was made from (`49f5d21cbfdb`, read with
  `git get-tar-commit-id`) and `__CollectiveAccess_Version__` in
  `app/version.php`;
- `collectiveaccess/composer.lock`: the tag has no lock file, so the
  harness keeps one; `composer validate` must find it current with the
  tag's `composer.json`, and `composer install --no-dev` installs what
  it locks;
- `mysql:8.0` by digest, pulled as for AtoM (exit 75 and 76 are « not
  run »).

PHP's built-in server serves the installation on 127.0.0.1:63101, the
database listens on 127.0.0.1:63103; one instance at a time on a host.
`ca.sh install` writes `setup.php`, `conf/app.conf` (GraphQL services
on, representations without a media file) and `conf/oai_provider.conf`
(provider `dc`, no sets, public code `1`, no privileged network,
deleted records shown), runs `caUtils install` (default profile) and
loads the `oai_dc` export mapping (`conf/oai_dc.csv`).

- `collectiveaccess/project.py` projects the dataset
  (`projection.json`): 220 public objects (`access` 1), 15 private (0),
  5 restricted (2); collections A and B public, a private one; objects
  related to private objects; representations, some restricted (no
  media file); the 88 canaries at their places (labels and descriptions
  of private objects, internal notes, provenance, notes, representation
  and collection labels). A title-less object gets CollectiveAccess's
  `[BLANK]` label (a label cannot be empty); a date Providence refuses
  is recorded in `ca-ids.json` (`dates_refused`).
- `php/populate.php` loads it through Providence's own models, then the
  role `silene_reader` (`can_use_graphql_services`,
  `can_search_ca_objects`, `can_search_ca_collections`,
  `can_search_ca_object_representations`) and the user
  `silene-reader`; `ca-ids.json` maps dataset ids to CollectiveAccess's.
- `probe.py` is the harness checking the dedicated account, never
  Silene: `write-points.json` and `version-search.json`.

What CollectiveAccess 2.0.12 shows, found on the instance:

- **The dedicated role is not read-only.** GraphQL `Edit` accepts its
  `add` and `edit` (an object `silene-write-probe` created and changed;
  the harness then removes it for good, `mutate purge`). `DataImport`
  (the `MetadataImport` write point) has an empty mutation type, for the
  administrator too. `Configuration`'s `configurationFile` refuses it
  and accepts the administrator (the control). The user interface's
  write points were not exercised (its forms need a session and CSRF
  token PHP's built-in server did not keep). Decision I-45: without a
  read-only role, the profile stays C.
- **No version readable by the account.** `Status.info` gives the API
  version (`1.0`), OAI-PMH `Identify` the toolkit's `2.0`, the health
  check (`/hc/index.php`) none without its key; the static `README.md`
  names « Providence version 2.0.12 », a page string, never a proof
  alone (I-43).
- **The access filter is the client's.** Without `checkAccess`, the
  dedicated account reads private objects, and the private collections,
  objects and representations related to public ones; with it,
  CollectiveAccess filters the objects and their related rows.
  Intrinsic `access` values of related rows come joined in one value
  (`delimiter` option: `1|0`), identifiers and labels one value each.
- **The OAI-PMH provider.** Identifiers `oai:<namespace>:<object_id>`;
  with `show_deleted`, private and deleted objects are deleted headers
  (`deletedRecord=transient`); any path below the provider's address is
  routed to it, and `<request>` names the provider's own address. Two
  protocol departures (the descriptor's `protocol_deviations`, each
  proven by the generic suite before it takes another route): an
  `until` given alone is ignored (the whole repository is listed), and
  a `from`/`until` window selects a record with any change in it while
  the header's datestamp is one of its changes, not always the last.

## The CollectiveAccess profile's suite (lot L5-i)

`tests/qualification/collectiveaccess/test_qualification_collectiveaccess.py`
(skipped without `SILENE_QUAL_CA_URL`) qualifies the profile on the
instance: its level (C) and the generic fallback's (B), identity
`probable` with no version; every request sends `checkAccess` and none
writes (only `Auth`, `Status`, `Search`); a full synchronisation of a
`collectiveaccess` source storing exactly the public objects with their
public collections and titles; Silene dropping what the filter should
have dropped (the harness reads the same objects without the filter);
a recorder that ignores `checkAccess` failing the job with
`source_access_breach`, nothing stored and the prior generation intact;
a widening (`[1, 2]`) publishing the restricted objects; the canary
crawl of every public surface; an object the search skips asked again
by id and kept. With `SILENE_QUAL_DESTRUCTIVE=1`, last: an object made
private (`mutate hide`) withdrawn by the next full synchronisation and
served again once public (`mutate show`, TST-08), and a deletion
withdrawn (TST-16).

## PMB 8.1.1.8, from the publisher's archive (lot L5-j0)

```sh
export SILENE_QUAL_WORKDIR=/tmp/silene-qualification   # never inside the repository
export SILENE_QUAL_DATASET=/tmp/silene-synthetic-v1.json
export SILENE_QUAL_DB_HOST=127.0.0.1 SILENE_QUAL_DB_PORT=3306 SILENE_QUAL_DB_ROOT_PASSWORD=…
scripts/qualification/pmb/install.sh                    # about a minute
set -a; . "$SILENE_QUAL_WORKDIR/pmb/instance.env"; set +a
# The generic OAI-PMH suite on PMB's outgoing OAI connector; its last
# tests change records (pmb.sh mutate).
SILENE_QUAL_DESTRUCTIVE=1 SILENE_DISCOVERY_TIMEOUT=10 \
    SILENE_QUAL_REPORT=/tmp/qualification-report-oai-generic-pmb-8.1.1.8.json \
    pytest -m qualification --no-cov -p no:randomly tests/qualification/oai_generic
scripts/qualification/pmb/pmb.sh logs                   # into $DIR/logs
scripts/qualification/pmb/stop.sh
```

Decision I-47 allowed one scripted attempt, on three conditions checked
first (2026-12-16):

- **The publisher's archive, without an account.** PMB Services' forge
  lists `pmb8.1.1.8.zip` (11/12/2026, 116 MB) with its SHA-256
  (<https://forge.sigb.net/projects/pmb/files>); it downloads anonymously
  from <https://forge.sigb.net/attachments/download/5640/pmb8.1.1.8.zip>.
  Version 8.1.1 is « compatibilité PHP8.3 »
  (<https://forge.sigb.net/versions/22>).
- **A licence that allows it.** CeCILL 2.1, GPL-compatible
  (`Licence_CeCILL_V2-1-fr.html` and `-en.html` in the archive,
  <https://cecill.info/licences/Licence_CeCILL_V2.1-fr.html>).
- **A pinned SHA-256.** `pmb.sh` pins the forge's (`1ac4ce35…`), checks
  it, then the version `includes/config.inc.php` declares (`8.1.1`,
  patch `8`).

The attempt succeeded. Needs PHP 8.3 (curl, dom, gd, iconv, intl,
mbstring, mysqli, xml, xsl, zip), the mysql client, curl, unzip,
sha256sum and python3; a MariaDB the caller provides (the `mariadb:11.4`
service in CI). No container, no third-party image (I-47). A failed
download is « not run » (exit 75, I-48): its report keeps each attempt's
error and whether the runner reaches the forge (HTTPS, HTTP) and GitHub.
The forge is not always reachable from GitHub's runners (runs
49824578313 and 49837594292: connections timed out on ports 443 and 80
while GitHub answered; run 49831788948 downloaded it in 4 s). So the CI
caches the pinned archive (I-50): `actions/cache` keyed on its SHA-256,
restored before the install, saved only after an install that verified
it, without `restore-keys`. `pmb.sh` checks every copy's SHA-256 again,
cached or not, and discards one that does not match. The job is « not
run » only when the cache is empty (a new pin, an eviction) and the
forge unreachable.

PHP's built-in server serves PMB on 127.0.0.1:63201 (`date.timezone`
UTC). `pmb.sh install` creates the database, posts PMB's installer form
(`tables/install_rep.php`: an existing database, the essential data, no
thesaurus), then `populate.py setup` goes through the administration's
own forms, as a browser posts them:

- the database update (`v5.34` to `v6.03`), then the minor changes;
- the status « Réservé (jeu synthétique) », hidden at the OPAC;
- `project.py`'s two UNIMARC files (ISO 2709, UTF-8) imported by
  « Imports > Notices » (`func_pmb`), the public one in the default
  status, the private one in the reserved status: 219 public records
  (the title-less one is refused by PMB's import) and 20 reserved;
  `internal_note` in 610$a (free keywords); private values, media,
  links to private records and the private collection are not projected
  (`projection.json` says why);
- a multi-criteria set of the records in the default status (the
  catalogue's search, then « Transférer dans un set »);
- the outgoing OAI connector's source: that set, 50 records a page,
  persistent deletions, datestamp = last change, records cached one
  second.

`oai_repository.py` writes the descriptor from what PMB's database
holds (each record found by its description, its status checked); the
install checks every canary in the database and that `Identify` answers.

What PMB 8.1.1.8 shows, found on the instance:

- **A base URL with a query string.** PMB offers
  `ws/connector_out.php?source_id=N`; OAI-PMH 2.0 (§3.1.1) defines a base
  URL as host, port and path, and Silene refuses one with a query (an
  HTTP client would drop it). The harness's router also answers at
  `ws/oai/N`, as an administrator's rewrite rule would, and the source
  declares that address. Whether Silene should accept PMB's default
  address is the maintainer's decision.
- **Records cached a day by default.** The source keeps each converted
  record, header included, for « Durée de vie des enregistrements dans le
  cache » seconds whatever its checkbox (an unticked box or 0 means
  86400): a record
  changed meanwhile keeps its old datestamp. The harness sets one second.
- **Deletions recorded by the repository only.** A record leaving the set
  is recorded as deleted when the repository refreshes the set (its cache
  lasts 0 seconds by default); the form's « Mise à jour manuelle »
  refreshes it without recording them. `pmb.sh mutate` therefore asks
  `Identify` once the cache has expired.
- **Dates in PHP's local time.** Datestamps, `responseDate` and the
  windows are PHP's local time marked `Z`: right only when PHP runs in
  UTC, as here.
- **Departures declared in the descriptor**, each proven by the generic
  suite: `from` and `until` read to the minute (`iso8601_to_unixtime`
  reads the seconds from the wrong variable; protocol departure
  `window_to_the_minute`: the suite lays its windows on minute boundaries
  and proves a record is listed from one second after its datestamp);
  `dcterms:created` inside `oai_dc:dc`; `pmb_xml_unimarc`'s `<notice>`
  without a namespace; a deleted record's `setSpec` before its
  `datestamp`, and in ListIdentifiers a deleted record as a whole
  `<record>`. Silene harvests with ListRecords in `oai_dc` and reads a
  header's children by name.

## The generic OAI-PMH suite (lot L5-c)

`tests/qualification/oai_generic` qualifies Silene's generic OAI-PMH
connector against any real repository a harness describes in a JSON
descriptor named by `SILENE_QUAL_OAI_REPOSITORY` (decision I-48: Koha,
AtoM, CollectiveAccess's provider and PMB's outgoing OAI connector here). `koha.sh install`
writes it (`koha/oai_repository.py`, `$DIR/oai-repository.json`): the
base URL, the OAI identifier of every dataset record and whether it is
public, hidden or deleted, the sets, the titles, every canary, the plain
public records the suite may change and the command that changes them,
and the repository's known departures from the OAI-PMH schemas, each
with its reason (Koha 25.11.11: a text `setDescription` in ListSets, and
on KTD's sample records a `dc:relation` with a `type` attribute and
`INVALID_METADATA` in `about`).

- An independent harvester validates every answer against the OAI-PMH,
  oai_dc and Dublin Core XSDs (`tests/fixtures/xsd`), Silene's own
  requests included; an error that no declared departure explains fails
  the suite. Metadata in a namespace whose schema is not shipped (the
  MARC formats, read only by the formats control) has its envelope
  checked, not its record, and the report says so.
- A repository's protocol departures (`protocol_deviations`: a code and
  its reason) change a route only once the suite has proven them:
  `until_alone_ignored` and `window_on_any_change` (CollectiveAccess
  2.0.12), `window_to_the_minute` (PMB 8.1.1.8: the incremental windows
  are laid on minute boundaries).
- `koha.sh mutate FLAVOUR modify|hide|show|delete|hide-items|show-items`
  (dataset ids on stdin) runs `koha/container/mutate.pl` in the Koha
  container: a title suffix, 942$n set or removed, a deletion (items
  first), the record's item barcodes added to or removed from the
  `OpacHiddenItems` rules (lot L5-d), then updates the descriptor. It is the harness
  changing its own instance: Silene only reads Koha. Tests that change
  the source run only with `SILENE_QUAL_DESTRUCTIVE=1`, last in the job.
- Silene harvests in mirror mode with the `oaipmh` kind and the
  `oai-dc-v1` profile, one collection per set; its report
  (`qualification-report-oai-generic-…json`) names the profile
  `oai-pmh`, line `2.0`, and the repository it ran against.
