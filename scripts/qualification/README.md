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
