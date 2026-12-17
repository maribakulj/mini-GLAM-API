# Silene in ten minutes

Silene publishes a safe public API, and an OAI-PMH repository for
aggregators, on top of a catalogue you already have. It reads your
source and never writes to it. Nothing is published until you say so.

You need one of these sources:

- an Omeka S site (its public REST API);
- an OAI-PMH repository (Koha, AtoM, PMB, or any other);
- a file: CSV, Dublin Core XML, MARC or MARCXML, LIDO or EAD;
- an Elasticsearch, OpenSearch or Solr index, in the expert
  configuration, usually with an IT team.

What each software and version is qualified for is in
[Compatibility](compatibility.md).

Plan disk space for three times the size of Silene's copy of your
catalogue (755 MB for 250 000 records, measured): a full
synchronisation builds the new copy beside the current one, and a
backup is one more.

## 1. Install

Choose the package for your machine (about two minutes once it is
downloaded):

- **Linux server:** the server archive and its systemd service, see
  [INSTALL, Linux server](../../../INSTALL.md#linux-server-archive-and-systemd-service).
- **Linux workstation:** the same archive, unpacked by an ordinary user,
  see [INSTALL, Linux workstation](../../../INSTALL.md#linux-workstation-the-server-archive-in-user-mode).
- **Windows or macOS:** the installers are technical previews, not
  signed yet: read [first launch](../../first-launch.md) before you run
  one.
- **Docker:** the image `ghcr.io/maribakulj/silene`, see
  [INSTALL, verifying a release](../../../INSTALL.md#verifying-a-release).

Check the downloaded file against the `SHA256SUMS` of the release first.

## 2. First launch

Start Silene with `silene start` (on a workstation) or let the service
start (on a server). Silene:

- creates its administration key, prints it once and keeps it in
  `data/bootstrap_admin.key` (readable by you only);
- opens the assistant through a link valid for five minutes, used once.

Keep the administration key somewhere safe: it signs you in later. On a
server, Silene listens on `127.0.0.1:8000` only; reach it through an SSH
tunnel until you publish it on a network.

## 3. The assistant

The assistant has seven screens, numbered 0 to 6, and takes about five
minutes on a small catalogue:

0. **Welcome:** language, trial on this computer or service, a check of
   the system and of the free space.
1. **Connection:** the address of your source, or a file. Silene
   recognises the software and its version; an unknown or closed source
   is explained, with a support sheet you can send to whoever runs it.
2. **Collections:** what the source holds; you choose what to publish.
3. **Records:** a preview of your records as the public will see them.
4. **Publication:** private, for partners with a key, or public; which
   fields, for which uses.
5. **Verification:** a readable report and a search run on the
   configuration you are about to publish.
6. **Start of service:** the address of your API, the partner keys, and
   a health check once it runs.

No command, no configuration file: the expert configuration exists for
search engines run by an IT team, and the [glossary](glossary.md)
explains its words.

## 4. First public call

Once published, ask your API from any computer that can reach it:

```bash
curl 'http://127.0.0.1:8000/v1/search?q=map&page_size=5'
curl 'http://127.0.0.1:8000/v1/records/<identifier>'
```

For partners, add their key: `-H 'x-api-key: <key>'`. The
[API guide](api.md) gives every endpoint and parameter.

## 5. What next

- Day-to-day operation, backups and updates: [operations](operations.md).
- Something does not work: [troubleshooting](troubleshooting.md).
- What Silene records about callers: [privacy](privacy.md).
- Every error code: [error catalogue](errors.md).
