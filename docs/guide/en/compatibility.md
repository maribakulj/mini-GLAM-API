# Compatibility

What Silene can read, how, and how far it has been tested. The detailed
matrix, generated from the registry of profiles and checked by a test,
is [docs/compatibility.md](../../compatibility.md) (in English: its
content is names, versions and interfaces).

## Support levels

| Level | Meaning | What you see |
|---|---|---|
| A | A real version tested in CI, a profile for the software, the whole journey and the visibility proven | Compatible and tested |
| B | A recognised protocol, tested; the precise software not qualified; mapping and visibility to validate | Compatible under conditions |
| C | An incomplete connector or a version not verified | Experimental; publication blocked by default |
| D | No usable interface, access refused, or visibility impossible to determine | Not publishable; the possible actions explained |

Silene measures the level of your source when it connects to it and
again at each check; a level that falls stops the publication.

## Software and protocols

- **Omeka S** 4.1 and 4.2: level A, read through its public REST API.
- **Koha** 25.11 from 25.11.05, MARC 21 and UNIMARC: level A, read
  through OAI-PMH; the versions known to leak (before 25.11.05, 25.12
  to 26.04) and unknown ones are refused (D).
- **AtoM** 2.10.2: level A, read through OAI-PMH Dublin Core.
- **CollectiveAccess** 2.0.12: level C, waiting for a decision of the
  maintainer; its OAI-PMH provider can be read as a generic repository.
- **PMB** 8.1: through generic OAI-PMH (B), no profile of its own yet.
- **OAI-PMH 2.0** and **SRU 1.1 and 1.2**, generic: level B.
- **Files:** CSV, Dublin Core XML, MARC and MARCXML, LIDO, EAD.
- **Elasticsearch** 7.17 and 8.15, **OpenSearch** 1.3 and 2.19, **Solr**
  9.11 and 10.1: read directly, in the expert configuration.

## Systems

The packages and the systems they are tested on are listed in
[README, current delivery](../../../README.md#current-delivery):
Linux server archive (Ubuntu 22.04 and 24.04, Debian 12, Rocky Linux 9;
x86_64 and aarch64), OCI image (amd64 and arm64), and unsigned previews
for Windows x64 and macOS arm64.
