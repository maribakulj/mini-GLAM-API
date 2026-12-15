# Koha 25.11.11 fixtures

Answers of a real Koha 25.11.11 (tag `v25.11.11-1`), started by
koha-testing-docker in the `Koha 25.11.11 (marc21)` and
`Koha 25.11.11 (unimarc)` jobs of `qualification.yml`, loaded with the
Koha projection of the synthetic dataset `silene-synthetic-v1` (CC0), and
recorded by `scripts/qualification/koha/record_fixtures.py`; see
[scripts/qualification/README.md](../../../scripts/qualification/README.md).
They were taken from the jobs' artifacts (run
[49636705672](https://github.com/maribakulj/mini-GLAM-API/actions/runs/49636705672),
commit `4be9e55`), not from a developer's machine.

**They qualify nothing** (decision D-5). They are for the Koha profile's
unit tests (lot L5-d) and the SRU sentinel (lot L5-e); Koha is qualified
only by the workflow against a live instance.

Every answer names records of the dataset only: the recorder refuses an
answer that names another record (koha-testing-docker loads its own
sample records, which are never recorded), and lists filter the sets to
the dataset's. Koha's identifiers are `KOHA-OAI-TEST:` and the
biblionumber, which depends on the sample data loaded before the dataset:
`manifest.json` maps each file to the dataset ids it names, and gives the
cases, the request of each file and the instance's URLs. The OPAC page's
CSRF tokens (its meta and its forms' fields) are replaced by `REDACTED`:
the recorder of commit `4be9e55` replaced the meta's only, and the forms'
were replaced in the same way before the commit; everything else is byte
for byte.

One directory per MARC flavour, `marc21/` and `unimarc/`, with the same
files:

- `oai-identify.xml`, `oai-list-metadata-formats.xml`,
  `oai-list-sets.xml` (the dataset's sets only);
- `oai-list-records-marc21-silene-v1-col-a-page1.xml` and `-page2.xml`
  (a resumption token), `oai-list-records-oai_dc-silene-v1-col-b-page1.xml`,
  `oai-list-identifiers-marcxml-silene-v1-col-b-page1.xml`;
- `oai-list-identifiers-marc21-silene-v1-retraits.xml` and
  `oai-list-records-marc21-silene-v1-retraits.xml`: the set that holds
  only deleted records;
- `oai-get-record-<format>-<case>.xml`, a record per case: `public`
  (`marc21`, `marcxml`, `oai_dc`), `opac-hidden-subfield`, `hidden-item`
  (`marc21` with items, `marcxml` without), `item-nonpublic-note`,
  `suppressed`, `deleted`, `edge-01` to `edge-04`;
- `oai-error-bad-verb.xml`, `oai-error-id-does-not-exist.xml`;
- `opac-main.html`: the OPAC home page, whose assets carry the version
  suffix `_25.1111000`;
- `sru-explain-1.1.xml` and `sru-search-<case>.xml`: Zebra's public
  server, `rec.id` searches for a suppressed record, a record with a
  non-public item note and a deleted record.

What they show, recorded by the preflight's report and kept for L5-d and
L5-e to test, not judged here:

- OAI-PMH answers a suppressed record (`OpacSuppression`) as deleted,
  without its sets, and a deleted record as deleted, with its sets;
- in MARC21 no canary reaches an OAI-PMH answer; in UNIMARC the
  non-public item note (995$z, which Koha's default UNIMARC framework does
  not hide) reaches the `marc21` format, served with items;
- Zebra's SRU serves the suppressed record and the non-public item note
  (Koha bug 42952), in both flavours;
- `ListMetadataFormats` announces the MARC formats' namespace and schema
  location in `metadataNamespace`, two tokens.
