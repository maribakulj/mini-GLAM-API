"""The simple assistant: screens 0 to 6 of spec V1 §5.2 (lot L6-f, decisions I-36, I-37).

One path, in the words of a collection, for the sources the simple mode
takes (I-36): an Omeka S site (lot L4), an OAI-PMH repository read in
generic mode, and a file (CSV or Dublin Core XML, I-8). A search engine
(Elasticsearch, OpenSearch, Solr) goes to the expert configuration; what
cannot be read gets the support sheet (INS-13).

0. Welcome (:mod:`.system`): language, local trial or service, system and
   space check (INS-07).
1. Connection (:mod:`.detect`, :mod:`.source`): an address or a file; the
   registry's detection routes it.
2. Collections (:mod:`.collections`): the source is copied whole; the
   collections ticked are the publication scope (I-37).
3. Records (:mod:`.records`, :mod:`.copy`): the mapping proposal before
   and after, what to show; then the copy.
4. Publication (:mod:`.publication`): private, partners or public.
5. Verification (:mod:`.verification`): the candidate configuration,
   whole, tested on the copy (INS-12); bound to its fingerprint (INS-11).
6. Go-live (:mod:`.golive`): one ``apply_config``, then a real read.

Until the go-live the live configuration is the draft: unpublished, it
serves nothing (INS-05); every change goes through ``apply_config`` and
writes a revision (I-31). Where the assistant stands is kept in
:mod:`.state`, never a secret.
"""
