# AtoM 2.10.2 fixtures

Answers of a real AtoM 2.10.2 (tag `v2.10.2`, commit `02a70b8a4b23`),
started by `scripts/qualification/atom/install.sh` with AtoM's
development compose file and the pinned images, loaded with the AtoM
projection of the synthetic dataset `silene-synthetic-v1` (CC0), and
recorded by `scripts/qualification/atom/record_fixtures.py` on the
instance as installed, before any change, in the `AtoM 2.10.2` job of
`qualification.yml`; see
[scripts/qualification/README.md](../../../scripts/qualification/README.md).
They were taken from the job's artifact (run
[49771057405](https://github.com/maribakulj/mini-GLAM-API/actions/runs/49771057405),
commit `5a42091`), not from a developer's machine.

**They qualify nothing** (decision D-5). They are for the AtoM profile's
unit tests (`tests/security/test_v1_l5g_atom.py`, lot L5-g); AtoM is
qualified only by the workflow against a live instance.

Every answer names records of the dataset only: the recorder refuses an
answer whose OAI identifier or set is not a description of the dataset.
AtoM's identifiers are `oai:<host:port>:<repository code>_<local id>`
(`oai:127.0.0.1:63001:silene_…` here), its sets the identifiers of the
collection roots; `manifest.json` maps each file to the dataset ids it
names (identifiers, then sets), and gives the cases, the request of each
file, AtoM's ids, slugs and statuses for every projected description,
and the instance's URLs. Everything is byte for byte.

- `oai-identify.xml`, `oai-list-metadata-formats.xml` (`oai_dc`,
  `oai_ead`), `oai-list-sets.xml` (the two published fonds);
- `oai-list-records-oai_dc-col-a-page1.xml` and `-page2.xml` (50
  records each, a resumption token), `oai-list-records-oai_dc-col-b-page1.xml`,
  `oai-list-identifiers-oai_dc-col-b-page1.xml`;
- `oai-get-record-oai_dc-<case>.xml`: `public`, `fonds`, `series`,
  `unapproved-field` and `hidden-element` (published descriptions whose
  canary is in an element outside AtoM's Dublin Core), `edge-01` to
  `edge-04`, and the withheld cases `draft`, `non-communicable`,
  `in-private-fonds` and `private-fonds`, each `idDoesNotExist`;
- `oai-error-bad-verb.xml`, `oai-error-id-does-not-exist.xml` (both with
  an empty `responseDate` and `request`);
- `ead-public.xml`: the EAD 2002 export of the `public` description,
  whose `<profiledesc><creation>` names « Access to Memory (AtoM)
  2.10.2 », the public proof of version (I-43).
