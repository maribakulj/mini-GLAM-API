# OAI-PMH fixtures

Answers of a small OAI-PMH 2.0 repository, written by hand in the shape a
repository serves them (synthetic records, CC0), replayed by
`tests/_replay.py` for the simple assistant's tests (lot L6-f). **They
qualify nothing** (decision D-5).

- `identify.xml`: `deletedRecord` is `persistent`;
- `listsets.xml`: two sets, `photos` and `cartes`;
- `listrecords_1.xml`, `listrecords_2.xml`: every record in two pages (a
  resumption token): four records in one or two sets, one in none, and
  one `deleted`;
- `listrecords_set_<spec>.xml`: the records of one set, on one page;
- `error_*.xml`: the protocol errors the stub answers otherwise.
