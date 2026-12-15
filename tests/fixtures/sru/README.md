# SRU fixtures

Answers of a real SRU server, Zebra 2.2.7 (YAZ 5.34, Ubuntu 24.04
packages), built by `scripts/qualification/sru_zebra/install.sh` from the
SRU projection of the synthetic dataset `silene-synthetic-v1` (CC0), and
recorded by `scripts/qualification/sru_zebra/record_fixtures.py`; see
[scripts/qualification/README.md](../../../scripts/qualification/README.md).

**They qualify nothing** (decision D-5). They let unit tests run fast and
offline (`tests/security/test_v1_l5a_sru.py`); the SRU client is qualified
only by the `qualification.yml` workflow against a live server.

Each file is one answer, byte for byte:

- `explain-1.2.xml`, `explain-1.1.xml`: the ZeeRex explain, asked in 1.2
  and 1.1; `explain-without-version.xml`: the SRU 2.0 answer the server
  gives when no version is asked;
- `search-marcxml-1.2.xml` (records 1-3), `search-dc-1.1.xml`
  (records 4-6), `search-count-1.2.xml` (`maximumRecords=0`),
  `search-id-1.2.xml` (`rec.id == "silene-v1-0007"`);
- `search-exact-1.1-finds-nothing.xml`: `rec.id exact` in SRU 1.1, which
  this server answers with no record and no diagnostic;
- `diagnostic-*.xml`: an unknown schema (surrogate diagnostic 66 per
  record), an unsupported index (16), `startRecord` past the end (61), a
  query syntax error (10).

The detection corpus holds the explain (`tests/fixtures/detection/sru-zebra-2.2.7-explain.xml`)
and two negatives: the empty explain of a listener without an explain
record, and the HTML page YAZ answers for an unknown database.
