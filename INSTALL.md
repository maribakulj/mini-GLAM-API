# Installation and Local Operations

The short guides, in English and in French, start at
[docs/guide/README.md](./docs/guide/README.md) (*Silene en dix minutes*,
*Exploiter Silene*). This file is the full reference.

## Recommended first run (single command)

```bash
./scripts/setup.sh
silene start
```

`silene start` is the first-run-friendly launcher introduced in
Sprint 16. It:

1. writes configuration revision 1 (see *Configuration revisions*
   below) + the state DB if they do not exist;
2. generates the bootstrap admin key and **prints it to the terminal**
   (and also stores it in `data/bootstrap_admin.key`, 0600);
3. mints a one-time magic link
   `http://127.0.0.1:8000/admin/setup-otp/<token>` that opens the
   admin UI wizard without the login form;
4. opens that URL in the default browser (pass `--no-browser` on
   headless hosts — the link is still printed to stdout);
5. drops into uvicorn so the service actually answers.

The magic link is single-use and expires after 5 minutes. A subsequent
`silene start` reuses the existing key and mints a fresh link.

## Manual flow (operator-oriented)

```bash
./scripts/setup.sh          # venv + editable install
silene init                # configuration revision 1 + state DB
silene check-config        # validate the active configuration
silene run                 # production-style (no --reload)
# or: make dev              # auto-reload for development
```

## Useful operations

```bash
silene print-paths
silene check-backend
silene selfcheck --json   # SQLite 3.37+ with FTS5, local SILENE_HOME, instance lock
```

`SILENE_HOME` must be on a local disk: the mirror store (SQLite) refuses
a network share (NFS, SMB, sshfs, AFP), and only one Silene process may
use a given home.

Imports write only to that store: choose it as the backend with
`backend: {type: mirror}` (no URL, index or credentials; decision
I-15), then run a source from the admin UI (*Imports*), or upload the
file of a declared file source to
`POST /admin/v1/imports/upload?source_id=<id>&mode=replace`. The public
API and OAI-PMH then read the store, never an engine. Stopping Silene
pauses a running synchronisation (resume it after the restart with
`POST /admin/v1/jobs/<id>/resume`); one cut off by a crash resumes at
its checkpoint, except an upload, whose file is removed: upload it again.

## Desktop bundle: technical-evaluation preview, unsigned

> **Aperçu d'évaluation technique, non signé / technical-evaluation
> preview, unsigned** (decision D-6). The desktop installers are for
> evaluating Silene on a workstation, not the normal installation path:
> a regular `silene run`, the [Linux server archive](#linux-server-archive-and-systemd-service)
> or the Docker image remain the way to serve a collection. They are not
> signed: Windows SmartScreen and macOS Gatekeeper warn about them (see
> below). Only install one you downloaded from the project's GitHub
> release, after checking it against `SHA256SUMS` (*Verifying a release*).

| File | Platform | Tested in CI on |
|---|---|---|
| `silene-<v>-preview-windows-x64.msi` | Windows 10/11 x64 | GitHub runner `windows-2025` |
| `silene-<v>-preview-macos-arm64.pkg` | macOS 11+ on Apple silicon | GitHub runner `macos-15` (arm64) |

There is no Linux desktop package (decision I-26): a Linux workstation
uses the server archive in user mode, without root and without
installing anything ([Linux workstation](#linux-workstation-the-server-archive-in-user-mode)).
`pip install ".[desktop]"` then `silene-desktop` still works from a
checkout; without WebKitGTK or a display, run it with `--headless`.

Each installer embeds its own Python runtime: nothing else is needed.
Every release run builds them (`release.yml`, job `desktop`, a release
gate, decision I-24) and, on the same clean runner, installs the package,
runs `silene selfcheck` from the installed app with no Python on the
`PATH`, launches it headless, signs in to the setup assistant on
loopback (the session cookie must be `HttpOnly`, `SameSite=Strict` and
not `Secure`, see below), stops it, then runs `--webview-check`: the real
window (WebView2, WKWebView) follows the one-time link and must show the
setup wizard's form; a window that cannot open fails the gate, it is
never skipped. Then it uninstalls the app (`scripts/desktop/`). Pull requests
touching the desktop app run the same test (`desktop-package.yml`). The
`desktop` job reads no secret and signs nothing; once the signing
services exist, the jobs `sign-windows` (SignPath) and `sign-macos`
(Developer ID) sign them on a release tag after a maintainer's approval,
and the signed installer goes through the same install test again before
it is published ([docs/signing.md](./docs/signing.md)). Until then, every
release says which installers are unsigned.

**Windows (MSI, per user).** Installs for the current user only, without
administrator rights, under `%LOCALAPPDATA%\Programs\Silene Contributors\Silene`,
with a Start menu entry. Silent install, as the CI does:

```powershell
msiexec /i silene-<v>-preview-windows-x64.msi /qn ALLUSERS=2 MSIINSTALLPERUSER=1 /l*v install.log
msiexec /x silene-<v>-preview-windows-x64.msi /qn          # uninstall
```

SmartScreen: at the first double-click, *"Windows protected your PC"*;
click **More info**, then **Run anyway**. Only do this for a file whose
SHA-256 matches `SHA256SUMS` of the release.

**macOS (.pkg, Apple silicon).** Installs `Silene.app` into
`/Applications` (administrator password asked):
`sudo installer -pkg silene-<v>-preview-macos-arm64.pkg -target /`.
To uninstall: `sudo rm -rf /Applications/Silene.app`, then forget the
package receipt (`pkgutil --pkgs | grep -i silene` gives its identifier,
`sudo pkgutil --forget <identifier>`).

Gatekeeper: opening the downloaded `.pkg` says Apple cannot check it for
malicious software. Click **OK**, open **System Settings → Privacy &
Security**, and click **Open Anyway** next to the Silene message, then
confirm. The step-by-step version of both bypasses is in
[docs/first-launch.md](./docs/first-launch.md); bypass a warning only
knowingly, for a file you verified.

**Data.** Config and state live in the OS-native user data directory,
which an uninstall leaves in place:

- Windows: `%APPDATA%\Silene`
- macOS: `~/Library/Application Support/Silene`
- Linux (`silene-desktop` from a checkout): `$XDG_DATA_HOME/silene` (or `~/.local/share/silene`)

It holds the source credentials and the keys. To remove everything,
erase it from Silene **before** uninstalling: *Remove Silene* in the
console, then *Erase the data of this computer* (see
[Removing Silene](#removing-silene)).

At each start, a schema migration pending after an update runs behind a
backup in `backups/` (decision I-12, as `silene run`); if it fails, the
backup is restored and the app refuses to start, saying why. A restore
prepared from the console's Maintenance page is switched in first,
before any database opens; *Restart Silene now* restarts the app in its
own window to apply it (decision I-33).

**Launcher.** The app picks a loopback port, mints the same one-time
magic link as `silene start`, and opens the wizard in its native window.
Options of the installed executable (`Silene.exe`,
`Silene.app/Contents/MacOS/Silene`) and of `silene-desktop`:

| Option | Effect |
|---|---|
| `--selfcheck` | `silene selfcheck --json` (SQLite, FTS5, paths, instance lock) with the bundle's interpreter; exit 1 on failure |
| `--headless`, or `SILENE_DESKTOP_HEADLESS=1` | serve on `127.0.0.1` without window, dialog or one-time link; sign in at `/admin/login` with the admin key (`data/bootstrap_admin.key`) |
| `--port N` | this loopback port (refused if busy) instead of the first free one from 8765 |
| `--webview-check` | open the real window on the one-time link, check through the web view that the setup wizard's form shows, print one JSON line (never the link: also in `launcher.log`), stop; exit 0, or 1 when the wizard did not show or no window could open. The line also carries, for diagnosis, the last error of each web-view call (`errors`, redacted), the window's events (`events`), and what the in-process server served (`server`: one-time link, wizard, stylesheet, with status and whether the session cookie came back; `server_round_trip`). The form seen in the window alone decides. The installers' CI gate (decision I-28); refused with `--headless` |

Exit codes of the launcher:

| Code | Meaning |
|---|---|
| `0` | stopped normally (window closed, `--selfcheck` or `--webview-check` passed) |
| `1` | start refused: a migration failed (backup restored) or was refused, the server did not start (with `--headless` too: uvicorn's own exit code 3 never reaches the caller), or `--selfcheck` / `--webview-check` failed |
| `2` | the `--port` asked for is busy |
| `3` | windowed launch with neither a window nor a dialog: the server stopped, port and instance lock are free; the reason is on the terminal's stderr and in `launcher.log`, with `--headless` as the way to serve without a window (decision I-29) |

The launcher writes its output to a log file under `SILENE_HOME`, because
the Windows build is windowed (no attached console); `--selfcheck`
prints its report there too:

- Windows: `%APPDATA%\Silene\logs\launcher.log`
- macOS: `~/Library/Application Support/Silene/logs/launcher.log`
- Linux: `$XDG_DATA_HOME/silene/logs/launcher.log`

Set `SILENE_DESKTOP_CONSOLE=1` to keep stdout/stderr attached to the
terminal when running the launcher from a shell.

If the embedded `pywebview` window fails to open (missing WebView2 on
Windows 10 < 1803, missing WebKitGTK on a minimal Linux) the launcher
falls back to a native message box with the URL to paste into any
browser; once the box is shown, the server keeps serving. On macOS the
box is `osascript` reading its script on stdin (the link never appears
in a process list): still running after 3 s means shown (a box nobody
clicked stays on screen), exit 0 means clicked; an `osascript` that
fails at once (no GUI session, a syntax error) means not shown, and the
next paragraph applies. When no message box can be shown either (no
display, no tkinter), nothing serves invisibly: the launcher stops the
server, writes on the terminal's stderr that nothing is served, names
`silene-desktop --headless` and where the admin key is (never the
one-time link, which expires by itself after 5 minutes), and exits with
code 3 (decision I-29). If the server itself does not start, no window
opens: a message box points to `launcher.log`.

**Session cookie on the desktop (decision I-28).** The admin session
cookie is `Secure` everywhere (SEC-14), except on the desktop launcher's
own loopback server: there it is sent without `Secure`, still `HttpOnly`
and `SameSite=Strict`. On `http://127.0.0.1` the traffic never leaves
the machine, and some WebKit versions (WKWebView, Safari) drop a
`Secure` cookie there, which would send the window back to the sign-in
page. The exception holds only when all of these do: the process was
started by the launcher (an in-memory flag, which no `SILENE_*` variable
and no configuration key can set), it listens on a loopback address
(the launcher refuses any other), the request comes from the machine
itself with a loopback `Host` and no relay header (I-17), no
`network.public_base_url` is declared, and `auth.admin_cookie_samesite`
is `strict` or `lax`. `silene run`, `silene start`, the server archive
and the image are not concerned.

Signing: the steps exist in `release.yml` and stay inactive without the
certificates (decisions D-6, I-25, [docs/signing.md](./docs/signing.md)).

## Linux workstation: the server archive in user mode

There is no Linux desktop package (decision I-26). To evaluate Silene on
a Linux workstation, use the [server archive](#linux-server-archive-and-systemd-service)
without installing it: no root, no Python on the machine, nothing
written outside your home directory. Tested in CI on Ubuntu 22.04 and
24.04, Debian 12 and Rocky Linux 9, x86_64 and aarch64, by an ordinary
account in a container (`scripts/server-archive/test-user-mode.sh`, in
the `server-archive` workflow, a release gate).

```bash
sha256sum -c SHA256SUMS --ignore-missing     # next to the downloaded archive
tar -xzf silene-server-<version>-linux-<arch>.tar.gz -C ~
~/silene-server-<version>-linux-<arch>/bin/silene selfcheck --json   # "fts5": true
~/silene-server-<version>-linux-<arch>/bin/silene start
```

`bin/silene start` creates the configuration and the admin key, opens
your browser on a one-time link to the setup wizard (`--no-browser` to
skip it; the link is printed only on a terminal) and serves on
`http://127.0.0.1:8000` (`--port N` for another port). It says where
the admin key is: sign in at `/admin/login` with it if the link has
expired. Stop it with **Ctrl+C**.

**Data.** Without `/etc/silene/silene.env` (no service installed),
`bin/silene` keeps the data in `$XDG_DATA_HOME/silene`, by default
`~/.local/share/silene` (configuration, state, admin key in
`data/bootstrap_admin.key`, logs, backups), the same directory as
`silene-desktop` on Linux; `SILENE_HOME` chooses another one. The
extracted archive is never written to: a newer version is a new
extraction that finds the same data (a pending schema migration runs
behind a backup at start, decision I-12).

**Remove.** Stop it, then delete the two directories:

```bash
rm -rf ~/silene-server-<version>-linux-<arch> ~/.local/share/silene
```

This path has no window and no one-click start: it is a command in a
terminal (the gap with the specification is recorded in I-26). For a
service that starts with the machine, install the archive as root
(*Linux server* below).

## Admin access

- Admin UI login: `http://127.0.0.1:8000/admin/login`
- Admin API base: `http://127.0.0.1:8000/admin/v1`

## Public access

- Public API base: `http://127.0.0.1:8000/v1`
- Until you publish, every public route except the probes answers
  `503 unpublished` and never calls the backend. Publish from the setup
  wizard (step *Access*: status and how Silene tells public records from
  internal ones; step *Fields*: what each field may be used for), or
  set the `publication` block of the config (see README, *Publication*).
- Publishing measures the source's support level (README, *Support
  level*): Elasticsearch and OpenSearch in a supported version are level
  B; a version outside the supported range is level C and needs
  `publication.level_override` (a reason and a date); no visibility
  proof or refused credentials is level D and never publishes. A level
  C source is acknowledged in the dashboard's Security zone once *Check
  the source now* measured it (a reason and a confirmation).
- The dashboard (`/admin/ui`, or `GET /admin/v1/dashboard`) gives each
  zone's state: `ok`, `conseil` (advice), `incident` or `inconnu`
  (unknown, never shown as green), with the date of each measurement
  and the action to take.
- Emergency stop: *Suspend publication* on the dashboard, or
  `POST /admin/v1/publication/suspend`; resume the same way.
- Liveness: `GET /v1/livez`
- Readiness: `GET /v1/readyz` (anonymous; `503` + `Retry-After` while the configured index cannot answer a search, cached 5 s, or while the publication is not published yet or suspended)

## Silene in front of an Omeka S site (local install)

This path puts Silene on your own computer in front of an existing
Omeka S site (4.1 or 4.2), without editing any file. Silene keeps its
own copy of what the site shows to every visitor, and its public API
answers from that copy: the Omeka S site is only read, never changed.

1. **Install.** Python 3.10+ on the computer, then from a checkout:

   ```bash
   ./scripts/setup.sh      # virtualenv + editable install
   ```

   The copy is `data/mirror.sqlite3` under `SILENE_HOME` (default: the
   current directory; the desktop bundle uses the OS user data
   directory). It must be on a local disk,
   not a network share; `silene selfcheck --json` checks it (SQLite 3.37+
   with FTS5, local disk, one Silene per home).
2. **First start.** `silene start` creates the configuration and the
   state database, prints the bootstrap admin key (also stored in
   `data/bootstrap_admin.key`, 0600) and opens a one-time link to the
   admin console (5 minutes). Later starts: `silene start` again, or
   `silene run`.
3. **Admin login.** Open `http://127.0.0.1:8000/admin/login` and paste
   the admin key if the one-time link has expired.
4. **The setup assistant.** *Setup* (`/admin/ui/setup`), in English or
   French (language switch in the header; on the first screen, choosing
   a language previews it, and *Make it the default* saves it in the
   configuration). Seven screens, the same for an Omeka S site, a Koha catalogue, an
   OAI-PMH repository and a file:
   0. *Welcome*: the language; Silene runs **on this computer** (a trial
      or a small collection) or **as a service** for other people; the
      system check (data folder, free space for a first copy, folder
      private and writable, local store with full-text search, port,
      version). A check that fails says what to do, and the assistant
      does not go on until it passes.
   1. *Connection*: the address of the collection as a browser shows it
      (an Omeka S site, `https://collections.example.org`, a public site
      under `/s/<site>`, or its API ending in `/api`; an OAI-PMH
      repository), or a file (CSV or Dublin Core XML). Silene checks an
      address with a few anonymous requests: 16 requests at most and
      10 s in all, shared by every address it tries
      (`SILENE_DISCOVERY_MAX_REQUESTS`, `SILENE_DISCOVERY_DEADLINE`),
      2 s each (`SILENE_DISCOVERY_TIMEOUT`). A large repository can take
      longer than that to answer `Identify`: raise the per-request limit
      if the address is not recognised (the generic OAI-PMH suite on
      Koha's UNIMARC repository runs with 10 s).
      - Omeka S 4.1 or 4.2: the assistant goes on.
      - Koha 25.11.05 to 25.11.x, at the OPAC's address
        (`https://opac.example.org`) or its OAI-PMH server's
        (`…/cgi-bin/koha/oai.pl`): Silene proves the version (Koha's
        OAI-PMH `Identify` and the version in the OPAC's style and script
        names, both needed), then proposes the MARC flavour its first
        records show (MARC 21 or UNIMARC), which you confirm. Silene reads
        its OAI-PMH server only, in MARCXML, never items (952, 995) or
        local fields (9XX). Koha before 25.11.05, or 25.12 to 26.04, serves
        over OAI-PMH records its OPAC hides (bug 37713): the assistant
        refuses it, and the support sheet says what to ask for; so it does
        when the version cannot be read. A later Koha goes on as an
        OAI-PMH repository (below).
      - AtoM, at the site's address or its OAI-PMH provider's (`…/;oai`):
        the assistant goes on as an OAI-PMH repository (below) at
        `…/;oai`; the AtoM profile, which withdraws drafts within 24 h,
        is declared on the *Data imports* page (see « Silene in front of
        an AtoM site »).
      - An OAI-PMH repository: you confirm that what it shows without a
        password is meant for publication, then the assistant goes on.
        Some library systems serve over OAI-PMH records their OPAC
        hides, for example Koha before 25.11.05: check yours, or update
        it, before you confirm. Others serve more to addresses they trust
        (CollectiveAccess's `privileged_networks`): check that Silene's
        address is not one of them.
      - Elasticsearch, OpenSearch or Solr: the page explains that this
        source is set up in the expert configuration and links to it.
      - An SRU server (1.1 or 1.2): the page explains that an SRU source
        is set up on the expert *Data imports* page, with an
        acknowledgement, and links to it (see below).
      - Anything else (software not recognised, a password asked, a
        version not tested): a plain message and a **support sheet** for
        the person who runs the source, to print or to download as text
        (`/admin/ui/setup/support-sheet`, `…/support-sheet.txt`). It
        names the software found, the interface to enable (for Koha:
        how to turn on its OAI-PMH server, never its SRU server) and the
        minimal access to grant, and never holds a password, a key or
        the query part of the address.
      - A file: you confirm it is meant for publication; it is kept in
        Silene's private folder until its copy ends.
      The first time, Silene switches to its own store
      (`backend: {type: mirror}`), unpublished, and declares the source.
   2. *Collections*: the item sets of the Omeka S site, the sets of the
      repository, or the file, each with the number of records the source
      or the copy measured and a few titles; *records without
      collection* is listed like the others. Nothing is ticked: tick one
      collection at least (a collection known to be empty is accepted
      only if you say so). Silene copies the whole source; the ticked
      collections are what it publishes. Changing them later does not
      copy anything again, and a record moved out of every published
      collection stops being served after the next copy.
   3. *Records*: Silene proposes where each piece of information (title,
      creators, date...) is kept and shows three real records before and
      after. Nothing is shown to the public until you tick it; what you
      show can also be searched. The identifier and the type of each
      record are always part of it. Then Silene copies the source; the
      page shows the progress when you ask (*Show the progress*).
   4. *Publication*: who may use the API: only you with a key that has
      preview access (the default), partners with a key, or everyone.
   5. *Verification*: Silene tests the configuration it is about to
      publish on its copy: a search, a record, the collections, the
      access. A problem that blocks is said plainly; a warning is
      accepted with a button.
   6. *Go-live*: *Publish* is offered only once the verification
      matches what is about to be published: change the information to
      show afterwards and the verification must run again. The page then
      gives a record URL and a search URL to try, such as
      `http://127.0.0.1:8000/v1/records/<id>`. On this computer, the API
      answers on this computer only until the computer is published on
      the network (see *Deploying behind a reverse proxy*).

   The assistant refuses to replace a publication already served from
   a search engine (`409 publication_in_service`) and to take over a
   configuration that declares other sources (`409 other_sources_declared`):
   use the expert configuration and the *Data imports* and *Mapping* pages
   there. Coming back with the same address resumes where you were;
   *Start again with another source* withdraws a source not yet
   published. While publication is suspended (emergency stop, or a copy
   too old), the assistant refuses to change the collections, the
   information to show or the access, and to publish (`409
   publication_in_service`): only *Resume publication* on the dashboard
   lifts a suspension.

**What Silene reads from Omeka S, and what it never reads.** The REST
API anonymously, never with a key or a password: the public items, their
public values and the public item sets. It never reads a private item,
a private value, `o:title` (Omeka stores the first title there, private
or not: the title comes from the public `dcterms:title` values), links
to other resources (their titles may be private), media files or
thumbnails. It never forwards a search to Omeka S.

**Copies.** An Omeka S site is always copied in full: its API does not
date deletions, so an item gone from the site (deleted or made private)
is withdrawn by the next full copy, once Silene has asked the site for
it by its id and the site no longer shows it (an item a page shift made
it miss is kept, never withdrawn). Silene copies the site again at
least once a day (`mirror.visibility_max_age_hours`, 24 h at most); if no
copy succeeds in time, the publication is suspended rather than served
out of date. Items added or removed during a copy do not stop it. A
copy whose reading of the site cannot be trusted (pages that do not add
up to the total the site announces, item sets changed during the read,
too many items to check one by one) stops with an explicit error such as
`source_changed` and changes nothing already published:
run it again (*Run the copy*). Changing the information to show
later copies the site again before the API answers.

## Silene in front of a Koha catalogue

Koha is read through its OAI-PMH server, anonymously, in MARCXML (lot
L5-d). On Koha's side (staff interface, *Administration › System
preferences › Web services*): `OAI-PMH` set to *Enable*,
`OAI-PMH:DeletedRecord` set to *persistent*. Koha 25.11.05 or later is
needed: before it (and from 25.12 to 26.04), Koha serves over OAI-PMH
records its OPAC hides (bug 37713), and Silene refuses to read it, with
every connector, the generic OAI-PMH one included.

- **Simple path**: give the assistant the OPAC's address (see above).
- **Expert path**: on the *Data imports* page, kind *Koha 25.11 —
  OAI-PMH, MARCXML*, the OPAC's address (Silene stores
  `…/cgi-bin/koha/oai.pl`) and the MARC flavour; with the admin API,
  `{"kind": "koha", "url": "https://opac.example.org",
  "metadata_prefix": "marc21"}` (or `unimarc`), and `"set_spec"` to read
  one of Koha's OAI-PMH sets only (every set by default). Without a flavour the
  source is declared, its mapping proposal says which flavour its records
  show (`marc_flavour.proposed`), and nothing is synchronised until a
  source is declared with it.

Each synchronisation proves Koha's version again before reading anything
(`409 support_level_refused` otherwise), chooses the MARCXML format by
its namespace (Koha's `marcxml`, without items) and checks the records
against the flavour (`409 marc_flavour_mismatch`: nothing written).
Withdrawals:

- a record suppressed from the OPAC (942$n) or deleted changes in Koha:
  the next synchronisation, incremental or full, withdraws it;
- a change of the `OpacHiddenItems` rules does not touch the records
  (their date stays): only the full reconciliation sees it, at most
  `mirror.visibility_max_age_hours` (24 h) later (decision I-44). Lower
  that setting for a shorter window, or run a full synchronisation after
  changing the rules;
- a full synchronisation asks Koha again (`GetRecord`) for each record
  it did not read before withdrawing it: kept if Koha still serves it
  (live, in the chosen set), withdrawn if Koha answers that it does not
  exist or is deleted; any other answer stops it with nothing withdrawn.
  At most 100,000 records within an hour (past either, the run fails and
  withdraws nothing).

Items are never read; publishing them is not available in this version.

## Silene in front of an AtoM site

AtoM is read through its OAI-PMH provider, anonymously, in Dublin Core
(lot L5-g; EAD is outside the V1 qualification). On AtoM's side (*Admin ›
Plugins*): `arOaiPlugin` enabled; *Admin › Settings › OAI repository*:
*Require API key authentication* off. The provider answers at
`https://<site>/;oai`. AtoM 2.10.2 is the qualified version (level A);
another version is level C, with the generic OAI-PMH connector (B) as
the fallback.

- **Expert path**: on the *Data imports* page, kind *AtoM 2.10 —
  OAI-PMH, Dublin Core*, the site's address (Silene stores `…/;oai`);
  with the admin API, `{"kind": "atom", "url": "https://atom.example.org"}`,
  and optionally `"set_spec"` to read one collection root (an OAI set,
  `oai:<host>:<code>_<id>`). Every set is a collection.
- **Simple path**: the assistant reads an AtoM site as a generic
  OAI-PMH repository (level B), which you confirm.

Silene proves AtoM's version before each synchronisation: `Identify` on
`/;oai`, and the version the EAD export of one public description names
(`/<slug>;ead?sf_format=xml`, one request). If that export is not
reachable anonymously, AtoM is recognised without a version: the AtoM
profile is at level C, and the generic OAI-PMH connector (B) is the
fallback.

What is published: the descriptions AtoM's OAI-PMH provider serves
anonymously, that is published descriptions the anonymous group may
read. Drafts and descriptions whose *read* permission is denied to the
anonymous group are not served. Withdrawals:

- AtoM keeps no deleted record (`deletedRecord=no`): a description
  deleted or put back in draft is simply absent. An incremental
  synchronisation withdraws nothing;
- a full synchronisation asks AtoM again (`GetRecord`) for each
  description it did not read, and withdraws only those AtoM no longer
  serves, or, for a source that reads one set, serves under another
  collection root; any other answer stops it with nothing withdrawn. At
  most 100,000 descriptions are asked again, within an hour: past either,
  the run fails (`source_changed`, `backend_unavailable`) and withdraws
  nothing. A description
  put back in draft is therefore withdrawn at the next full
  synchronisation, at most `mirror.visibility_max_age_hours` (24 h)
  later (decision I-44). Lower that setting for a shorter window, or run
  a full synchronisation after unpublishing.

AtoM's Dublin Core names no parent: the hierarchy below a collection
root is not kept. Digital objects are not read.

## Silene in front of a CollectiveAccess installation (expert, experimental)

CollectiveAccess (Providence 2.0.12) is read through its GraphQL services
with a dedicated account, from the expert *Data imports* page or the
admin API (lots L5-h, L5-i, decision I-45). The profile is experimental,
level C: it needs the expert acknowledgement of that level. The simple
assistant has no CollectiveAccess path yet.

1. **On CollectiveAccess's side.** Enable the GraphQL services
   (`app/conf/local/app.conf`: `graphql_services_enabled = 1`) and serve
   the installation over HTTPS. Create a role holding only
   `can_use_graphql_services`, `can_search_ca_objects`,
   `can_search_ca_collections` and `can_search_ca_object_representations`,
   and a user with that role only, for Silene. Never give Silene an
   administrator's account. In 2.0.12 such a role is **not read-only**:
   the GraphQL `Edit` service accepts its writes (the qualification
   harness shows it). Silene sends no write, but guard that password as
   you would an editor's.
2. **Expert path.** On the *Data imports* page, kind *CollectiveAccess
   2.0*, the installation's address (`https://ca.example.org/providence`;
   an address ending in `/service.php/…` is cut back to it), the
   account's user name and password, or its token. With the admin API:
   `{"kind": "collectiveaccess", "url": "https://ca.example.org/providence",
   "username": "silene-reader", "password": "…"}`. The credentials are
   only sent over HTTPS, or to this machine (CON-05); Silene keeps them in
   `SILENE_HOME/secrets/sources/source-<id>.json` (mode 0600), bound to
   the source and its address, never shows them again, and deletes them
   with the source.
3. **Access codes.** Silene publishes the objects whose `access` is `1`
   (`public_access`). Another code (`"metadata_prefix": "1,2"`, or the
   *Public access codes* field) publishes every object carrying it: a
   widening, refused without the acknowledgement (`"acknowledge": true`,
   or the box under the field). Codes are positive integers: `0`,
   CollectiveAccess's *not accessible to public*, is always refused.

What is published: Silene sends the public codes with every request
(`checkAccess`) and reads `access` again on every object, related object,
collection and representation. A related row with another code, or with
none, is removed whole (no identifier, no label). An object with another
code means the server did not filter: the synchronisation fails
(`source_access_breach`) and nothing it read is published.

Synchronisation is full only. Each run reads every public object; an
object Silene publishes that the run did not read is asked for again by
id, kept if still public, withdrawn otherwise. An object made private or
deleted is therefore withdrawn at the next full synchronisation, at most
`mirror.visibility_max_age_hours` (24 h) later.

**Fallback.** CollectiveAccess's OAI-PMH provider can be read as a
generic OAI-PMH repository (level B), anonymously, once you confirm
that what it serves is public **and** that Silene's address is not in
the provider's `privileged_networks` (which would serve it non-public
records). The provider ignores an `until` given alone and stamps some
records with an earlier change than their last; Silene's harvest sends
`from` only and does not read those stamps.

## Silene in front of PMB (generic OAI-PMH)

Silene has no PMB profile yet: PMB is read through its outgoing OAI
connector as a generic OAI-PMH repository (level B, with the generic
acknowledgement). The qualification ran that path against PMB 8.1.1.8
(lot L5-j0). On PMB's side (*Administration › Connecteurs*):

1. **A set** (*Sets*) of the records to publish, for example a
   multi-criteria set on the records' status: only what it holds is
   served. A record that leaves it is listed as deleted when the
   repository next refreshes it.
2. **The outgoing OAI connector's source** (*Connecteurs sortants ›
   OAI*): *Sets inclus dans la source*, that set; *Mode de gestion des
   suppressions des enregistrements*, *Persistant*; *Mettre en cache les
   enregistrements complets* ticked with a short *Durée de vie des
   enregistrements dans le cache*, a few seconds: PMB keeps each record,
   its datestamp included, for that long (a day by default, and an
   unticked box means a day), so a change waits that long before an
   incremental synchronisation sees it.
3. **A base URL without a query string.** PMB offers
   `…/ws/connector_out.php?source_id=N`, which Silene refuses (OAI-PMH
   2.0 defines a base URL as a host and a path). Give the repository a
   path of its own with a rewrite rule on the web server (for example
   `…/ws/oai/N` to `ws/connector_out.php?source_id=N`), and declare it in
   *URL de base de l'entrepot*.
4. **PHP in UTC.** PMB writes its dates in PHP's local time, marked
   `Z`: set `date.timezone = UTC` for the web server's PHP.

Then the simple assistant or the *Data imports* page (kind OAI-PMH,
Dublin Core) on that address. PMB reads `from` to the minute: an
incremental synchronisation may read a few records twice, never fewer.

## Silene in front of an SRU server (expert)

An SRU 1.1 or 1.2 server (a library catalogue's Z39.50/SRU interface,
an index server) is read in mirror mode only, one database per source,
from the expert *Data imports* page (`/admin/ui/imports`) or the admin
API (lot L5-a, decision I-40). It is never on the simple path.

1. **Prefer OAI-PMH when the catalogue has it.** SRU knows neither public
   nor private: Silene publishes every record the database answers
   without a password, including what the catalogue hides from its
   OPAC. Some index servers answer records their catalogue hides: Koha's
   Zebra serves suppressed records and non-public item notes (Koha bug
   42952, shown on Koha 25.11.11 by the qualification workflow). A
   catalogue's OAI-PMH provider can leave them out. **Never read Koha
   through SRU**: enable its OAI-PMH server instead (Koha 25.11.05 or
   later; staff interface, *Administration › System preferences › Web
   services*: `OAI-PMH` set to *Enable*, `OAI-PMH:DeletedRecord` set to
   *persistent*) and give Silene `https://<OPAC>/cgi-bin/koha/oai.pl`.
2. **Check what the server answers**, anonymously, in a browser:
   `http://server:port/database?operation=explain&version=1.2` must show
   the server's description (its record schemas and indexes);
   `…?operation=searchRetrieve&version=1.2&query=cql.allRecords%3D1&maximumRecords=5`
   the first records, as anyone would see them.
3. **Create the source** on the *Data imports* page: kind *SRU 1.1 / 1.2
   — one database*, the database's address (no password, no `?…`), the
   record format (Dublin Core, MARCXML in MARC 21 or UNIMARC), and,
   optionally, the exact identifier index the explain announces (such as
   `rec.id`). Tick the acknowledgement: without it the source is refused.
   With the admin API:

   ```sh
   curl -X POST http://127.0.0.1:8000/admin/v1/imports \
     -H "x-api-key: $ADMIN_KEY" -H "content-type: application/json" \
     -d '{"label": "Catalogue", "kind": "sru", "url": "http://sru.example.org:210/biblios",
          "metadata_prefix": "marc21", "set_spec": "rec.id", "acknowledge": true}'
   ```

4. **Run it** (*Run now*, or `POST /admin/v1/imports/{id}/run`). Every run
   is a full copy. It stops and changes nothing already published when
   the server refuses to list everything (`enumeration_refused`: this
   database cannot be read reliably), when the number of records read
   differs from the number the server announces or a record comes twice
   (`source_changed`: run it again), when two different records share
   the identifier Silene keys them on, the first `dc:identifier` in Dublin
   Core or 001 in MARCXML (`duplicate_identifier`: running again does not
   help; have the catalogue's identifiers corrected, or try the other
   format), when a record arrives in another
   format than asked (`record_schema_mismatch`), or when the identifier
   index does not find the server's own records (`id_index_unusable`:
   change it or leave it empty). Otherwise a record the server no longer
   lists is withdrawn (a tombstone if it was served).

Then map and publish the source as any other (*Mapping*, *Publication*).
Searching an SRU server live (direct mode) is not offered in this version.

## Silene in front of Apache Solr

Silene reads a Solr 9.x or 10.x core (standalone) or collection
(SolrCloud) directly, and never writes to it (lots L2-S-a and L2-S-b,
decision D-7). Solr is certified on 9.11.0 and 10.1.0 in CI and supported
from 9.11 up to 10 and from 10.1 up to 11 (see
[docs/compatibility.md](./docs/compatibility.md)): such a source is
**level B**, *compatible under conditions*, like Elasticsearch and
OpenSearch, and publishes once its mapping and visibility are validated;
another version is level C (publication refused without an expert
acknowledgement).

In the expert configuration (*Setup* → *Start the expert configuration*,
`/admin/ui/setup/backend`), pick *Apache Solr (9.x or 10.x)*
and enter the server address **without** `/solr` (`http://localhost:8983`;
an address ending in `/solr` is refused with the corrected one), then
*Test the connection*: Silene reads `/solr/admin/info/system` once and shows
the version. At the next step, enter the core or collection, or leave it
empty and *Scan the engine* to list them. *Detect an engine on this
machine* also tries `localhost:8983`. Or write it in a YAML file and
import it as a new configuration revision (`silene config import
<file>`, service stopped):

```yaml
backend:
  type: solr
  url: http://localhost:8983   # the Solr server, without /solr
  index: catalogue              # the core, collection or collection alias
```

`backend.url` is the server address, not a core URL: Silene adds
`/solr/<index>/select` itself and identifies Solr at
`/solr/admin/info/system`. A URL ending in `/solr` is refused, as is
`auth.mode: api_key` (use `basic` or `bearer`, with the rules of
*Backend authentication* below). The account needs read access to the
core's `/select` (searches are `POST` with a form body, so that long
queries and wide publication scopes fit: allow `POST` to `/select` in a
proxy or firewall in front of Solr), schema API (`/schema/uniquekey`,
`/schema/fields`, `/schema/fieldtypes`) and `/admin/luke`, and to the
server's `/solr/admin/info/system` and `/solr/admin/cores` (standalone)
or `/solr/admin/collections` (SolrCloud), all `GET`; nothing that
updates a core. With Solr's rule-based authorization these are the
permissions `read` (which covers `/select` whatever the method) and
`schema-read` on the core, `config-read` for `/solr/admin/info/system`
(without it the version cannot be checked: level D; the health then
reports only whether the core answers, and an alias is "not verified"),
and `core-admin-read` or `collection-admin-read` for the core list and
health.

`silene check-config` validates the file and `silene check-backend`
prints the core (or collection) status with the Solr version, and fails
on a version outside 9.x and 10.x. The schema needs a uniqueKey (the
OAI-PMH harvest pages with `cursorMark` on it). Facets and sorts need
untokenized fields with docValues, or indexed and uninvertible (a
`string` copy of a text field, say), never a `TextField`; filters and the
visibility field need an untokenized field. A sort, the tie-breaker and
the OAI datestamp must be single-valued: Solr would sort a multi-valued
field on its smallest or largest value, so Silene refuses it before
publishing.
Results stop at 10 000 records deep (Silene's own window, Solr having
none) and the security profile's `max_depth` stays the public limit.
Silene fixes the parser settings of every query (`defType`, `qf`,
`q.op`, `mm`, `uf`) and turns Solr's `${...}` macro expansion off
(`expandMacros=false`): a `/select` handler whose `invariants` force one
of these would override Silene, so keep them out of its invariants. A
search larger than Solr accepts (a form body over
`formdataUploadLimitInKB`, 2 MiB by default, or more terms than
`maxBooleanClauses`, 1024 by default) is refused as `400
unsupported_operation`; before publishing, Silene runs one search under
the whole publication scope and refuses a scope Solr cannot serve (many
collections with many values each). Raise `maxBooleanClauses` in
`solr.xml` and the core's `solrconfig.xml` if such a scope is intended.

To run the integration suite against a local Solr, start it standalone
(`bin/solr start --user-managed`, or the `solr` image with
`solr-foreground --user-managed`: Solr 10 starts in SolrCloud mode
otherwise) and copy `tests/real_backend/solr/configset` to
`<solr home>/configsets/silene-it`; the suite creates and unloads its own
cores (see the *Development* section of the README).

## Runtime path variables

- `SILENE_HOME`
- `SILENE_CONFIG_SEED` — a YAML file that only creates configuration
  revision 1 (see below). `SILENE_CONFIG_PATH` was renamed: a start with
  it set is refused, with a message naming `SILENE_CONFIG_SEED`
- `SILENE_STATE_DB_PATH`
- `SILENE_BOOTSTRAP_ADMIN_KEY`
- `SILENE_SUPERVISOR` — `systemd` or `container` when something starts
  Silene again after it exits: the console then offers *Restart Silene
  now* (exit 75) to apply a prepared restore (decision I-33). Set by the
  server archive's unit, `docker-compose.yml` and `deploy/k8s/silene.yaml`
- `SILENE_METRICS_TOKEN` — bearer token for scraping `/metrics`; without it only the admin key opens `/metrics`, in every environment (example scrape job: `ops/prometheus/prometheus.yml`)

## Configuration revisions, seed and rollback

The configuration is kept as immutable revisions (decisions I-31, I-32):

```text
SILENE_HOME/config/active.json             # the active revision
SILENE_HOME/config/revisions/<n>/silene.yaml
SILENE_HOME/config/revisions/<n>/manifest.json   # date, admin key, reason, digest, publication revision
SILENE_HOME/secrets/backend_password.<n>   # written with revision n, never overwritten
```

- **First start.** An existing `config/silene.yaml` (an installation
  older than the revisions) becomes revision 1, unchanged, and is renamed
  `config/silene.yaml.imported`. Otherwise the seed named by
  `SILENE_CONFIG_SEED` becomes revision 1, unpublished (publish from the
  console, after the index check). Otherwise `silene init`, `silene
  start` or the first change writes it. A backup (`pre-revisions`) is
  taken first when a database exists. A seed that cannot be read or
  validated stops the start with its reason; nothing is written.
- **Later starts read the active revision only.** An edited seed is
  reported (dashboard, `silene config status`, `GET
  /admin/v1/config/revisions` with `"seed": {"changed": true}`, a
  `config_seed_changed` warning in the log), never applied on its own: a
  restart cannot undo a suspension or an unpublication made in the
  console. Import it explicitly: the *History* page (*Import the seed*),
  `POST /admin/v1/config/import` (the declared seed only, never a path
  sent in the request) or, service stopped, `silene config import`.
- **Rollback.** The *History* page, `POST
  /admin/v1/config/revisions/<k>/rollback` or, service stopped, `silene
  config rollback <k>` writes revision n+1 with the content of k: its
  configuration and the secret files it cites, together. The service
  state stays (unpublished stays unpublished; suspended stays suspended,
  with its reason, and resumes later in the access mode of k). A
  revision that exposes more than the active one is refused (`409
  rollback_widens`, `409 import_widens`, exit 3 for the CLI) with the
  axes that widen, until you confirm that exact pair: `{"confirm":
  {"active": n, "target": "k"}}`, `--confirm-widening n:k`, or the
  confirmation button of the page. If another change lands meanwhile,
  the confirmation no longer holds (`409 conflict`): check again.
- **The state database never moves (decision I-39).** A rollback or an
  import keeps the active `storage.sqlite_path`, like the service state:
  keys, revocations, sessions and jobs stay those of the database in
  use, nothing is refused, and a warning says so when revision k (or the
  imported file) named another path (`config_state_path_kept` in the
  log). To move the database, change `storage.sqlite_path` in the expert
  configuration or set `SILENE_STATE_DB_PATH`; to get earlier keys back,
  restore a backup.
- **Credentials and a rollback.** A revision that reads the backend
  credential from an environment variable (`password_env`, `token_env`)
  is refused as a rollback target (`409 credentials_not_carried`) unless
  the active revision reads the same variable for the same backend:
  re-enter the credential, then change the configuration.
- **CLI and a running service.** `silene config rollback`, `import` and
  `init --force` refuse to run while a server holds the home
  (`config_service_running`). A server that cannot take the serving
  lock within ten seconds (another command holds it) refuses to start
  (`serving_lock_unavailable`):
  use the console or the API, which apply the change to the running
  service. `silene config status` and `revisions` only read.
- **Retention.** The 20 latest revisions are kept; a secret file goes
  when no kept revision cites it (files you manage yourself, under other
  names, are never touched). An interrupted write (crash, power cut)
  leaves the previous revision active; the next start removes what it
  left. Files are `0600`, directories `0700`; a symbolic link inside the
  store is refused (the seed may be one).

**Docker Compose.** `docker-compose.yml` keeps the whole `SILENE_HOME`
(`/var/lib/silene`) on the named volume `silene-home` and mounts
`examples/config.docker.yaml` read-only as the seed
(`SILENE_CONFIG_SEED=/etc/silene/seed.yaml`). Editing that file after the
first start changes nothing until you import it. `restart: unless-stopped`
and `SILENE_SUPERVISOR=container` let the console restart Silene to apply
a restore it prepared.

**Kubernetes.** `deploy/k8s/silene.yaml` mounts a persistent volume on
the whole `SILENE_HOME` (`/var/lib/silene`: databases, revisions,
secrets, backups, logs) and the `silene-seed` ConfigMap read-only under
`/etc/silene/seed/` (`SILENE_CONFIG_SEED=/etc/silene/seed/silene.yaml`);
the root filesystem stays read-only. Updating the ConfigMap is reported,
then imported from the console or the API. `SILENE_SUPERVISOR=container`:
the kubelet starts the container again after "restart now".
The readiness probe follows the publication: a suspension, or a
publication not published yet, removes the pod from the Service's endpoints,
so the public address stops answering at once; reach the console with
`kubectl port-forward pod/<name> 8000` meanwhile (decision I-59).

## Stop/restart

- Stop: `Ctrl+C`
- Restart: `silene run`

## Constrained environments

Silene reaches its sources directly: the `HTTP_PROXY` / `HTTPS_PROXY`
variables are not used for a source (decision I-58: the destination of
each connection is checked, which a proxy would hide). A source
reachable only through an HTTP proxy is not supported.

An intranet source reached by a qualified name (split DNS, such as
`catalogue.museum.org` answering `10.0.0.5` inside the institution) is
public by its name until an administrator confirms it (decision I-60):
the wizard and the assistant ask once, the console has the box
*Internal network server (intranet)* (`backend.address_scope: internal`;
`address_scope` on an import source), and the dashboard offers the
confirmation for a live source. Until then the source answers
`backend_unavailable` (`internal_not_confirmed`) and the start logs
`source_internal_not_confirmed`. A name without a dot, `localhost` and
the suffixes `.local`, `.internal`, `.home.arpa` need nothing.

If internet access is restricted, install from internal mirror/wheelhouse:

```bash
python -m pip install --no-index --find-links /path/to/wheels -e .[dev]
```

Then continue with `silene init` and `silene run`.

The `dev` extra includes `playwright` (with `greenlet` and `pyee`) for
the browser tests: the wheelhouse needs their wheels, not a browser.
On Python 3.11 and later it also brings `pip-audit` and
`openapi-spec-validator` (decisions I-55, I-57). `./scripts/setup.sh`
installs `.[dev,hooks]`: the `hooks` extra is `pre-commit`, for a
developer's workstation, outside the lock (decision I-54); a wheelhouse
for `-e .[dev]` does not need it.
Without a Chromium for Playwright (`python -m playwright install
chromium`, from a machine that can reach its download host) the
`tests/browser` suite is skipped; nothing else depends on it.

## Removing Silene

*Remove Silene* (`/admin/ui/retire`, *Retirer Silene*, spec V1 §13.4)
lists, in this order, what to do before removing the program. Each step
is also an admin API call (`/admin/v1/retirement/*`, SPECS §13.19);
none touches the source.

1. **Unpublish**: status `unpublished`, a new configuration revision.
   Every public surface answers `503 unpublished`. This is not the
   emergency suspension: there is nothing to resume, publishing again
   goes through the assistant.
2. **Revoke every partner key**, at once; administration keys stay.
3. **Stop the synchronisations**: every synchronisation cancelled, and
   nothing queued until *Resume*, across restarts. Backups still run (one
   under way goes on).
4. **Delete the copy** (mirror mode): the records Silene copied, in one
   transaction. An OAI-PMH client receives a `deleted` header for each
   identifier it could have been served, and for those alone (decision
   I-7); a record never published leaves no trace.
5. **Export**: the settings without secrets (a YAML file) and a full
   backup (*Back up*, then download it from *Maintenance*).
6. **Uninstall the program** and **erase the data**:
   - desktop app: erase from Silene **first** (decision I-38), with the
     typed word `ERASE` (or `EFFACER`): Silene stops, deletes its data
     folder and closes; then uninstall (`msiexec /x`, or delete
     `Silene.app` and forget its receipt). The erasure deletes only the
     app's own folder (`%APPDATA%\Silene`, `~/Library/Application
     Support/Silene`, `~/.local/share/silene`), and refuses, deleting
     nothing, a folder set elsewhere with `SILENE_HOME`, a link or
     junction inside it, or files Silene did not write;
   - Linux server: `sudo /opt/silene/current/uninstall.sh --purge
     --backup-to /root/silene-export` ([Uninstall](#uninstall));
   - Docker Compose: `silene backup create` in the container first if
     you want a copy (then copy it out of `/var/lib/silene/backups`),
     `docker compose down`, then delete Silene's volume alone, `docker
     volume rm <project>_silene-home` (`docker volume ls` names it).
     Never `down --volumes`: it would also delete the volumes of the
     other services, the example search engine's included.

Until the data are erased they hold the source credentials and the
keys: keep them, and the exports, as protected as the source itself.
Silene cannot reach the copies others made: records harvested over
OAI-PMH, caches, their backups. The page says so; tell your partners.

## Linux server: archive and systemd service

The server archive installs Silene as a permanent systemd service
(decision D-6, lot L7-a). It holds its own Python runtime
(python-build-standalone 3.12) and the frozen dependencies: the server
needs neither Python nor network access, and nothing is downloaded at
install time (INS-10, TST-23).

- **Systems:** Ubuntu 22.04 and 24.04, Debian 12, Rocky Linux 9, on
  x86_64 or aarch64 (glibc). Each is tested in CI by an install in a
  container without network; Ubuntu 24.04 also under a real systemd
  (install, upgrade, rollback, uninstall).
- **Archive:** `silene-server-<version>-linux-<x86_64|aarch64>.tar.gz`,
  with `SHA256SUMS`, Sigstore signatures and a CycloneDX SBOM beside it:
  check them first (*Verifying a release*, below). `.deb`, `.rpm`,
  Flatpak and Snap are out of V1.
- **Root access** is needed once, for the account, the directories and
  the service. The service itself runs as the unprivileged `silene` user.

### Install

```bash
sha256sum -c SHA256SUMS --ignore-missing
tar -xzf silene-server-<version>-linux-x86_64.tar.gz
cd silene-server-<version>-linux-x86_64
sudo ./install.sh --dry-run        # the list of changes, nothing done
sudo ./install.sh --enable         # asks, installs, enables and starts
```

`install.sh` prints every change it is about to make and asks before
the first one (`--yes` accepts them for an unattended install; without
a terminal and without `--yes`, it stops and changes nothing). It also
checks every file of the archive against `MANIFEST.sha256`, then:

| Path | Content |
|---|---|
| user and group `silene` | system account, no login shell (`nologin`) |
| `/opt/silene/<version>/` | the archive, owned by root, read-only for the service |
| `/opt/silene/current`, `/opt/silene/previous` | symlinks to the version in service and the one before it |
| `/var/lib/silene/` | `SILENE_HOME`: configuration, keys, databases, backups (`silene`, 0750) |
| `/etc/silene/silene.env` | service settings (root:silene, 0640), never overwritten by an upgrade |
| `/etc/systemd/system/silene.service` | the unit, replaced on each upgrade |

It generates the admin key in `/var/lib/silene/data/bootstrap_admin.key`
(0600, never printed), runs `silene selfcheck`, `silene init` and
`silene migrate` as `silene`, and starts the service only with
`--enable`. Running it again with the same version is harmless.

**First sign-in.** Silene listens on `127.0.0.1:8000` only. From your
computer, open a tunnel (`ssh -L 8000:127.0.0.1:8000 <server>`), browse
to `http://127.0.0.1:8000/admin/login` and sign in with the key shown by
`sudo cat /var/lib/silene/data/bootstrap_admin.key`. The setup wizard
follows; the public API stays unpublished until you publish. To serve a
public name over HTTPS, see *Deploying behind a reverse proxy* below.

**Service.**

```bash
sudo systemctl status silene
sudo journalctl -u silene -f
sudo systemctl restart silene               # after editing /etc/silene/silene.env
sudo -u silene /opt/silene/current/bin/silene selfcheck   # service stopped: the lock is free
```

`/etc/silene/silene.env` holds `SILENE_HOME`, `SILENE_ENV=production`,
`SILENE_LISTEN_HOST` and `SILENE_LISTEN_PORT` (read by the unit only)
and any other `SILENE_*` variable. Keep `SILENE_HOME=/var/lib/silene`:
the unit allows writes there only. Local changes to the unit go in a
drop-in (`sudo systemctl edit silene`), which upgrades keep. The unit is
hardened: `ProtectSystem=strict`, `ReadWritePaths=/var/lib/silene`,
`ProtectHome`, `PrivateTmp`, `PrivateDevices`, `NoNewPrivileges`, no
capabilities, a `@system-service` system call filter, and
`Restart=on-failure`. `bin/silene` runs as root only for
`update apply`; any other command must run as `silene`
(`sudo -u silene …`), so that root never creates files the service
cannot read.

**Rocky Linux 9 and SELinux.** With SELinux enabled, `install.sh`
restores the default labels of `/opt/silene`, `/var/lib/silene` and
`/etc/silene` (`restorecon`). No policy module is shipped: the service
is expected to run in the unconfined service domain, like other
programs under `/opt`. This is not tested in CI (containers run without
SELinux): check `ps -eZ | grep silene` and `ausearch -m avc` after the
first start. The firewall is not touched: the port is on the loopback.

### Upgrade and rollback

Extract the new archive and run its `install.sh` (`--upgrade` makes it
fail when nothing is installed yet):

- **Service running:** the new version is copied beside the installed
  one and its `silene update apply` takes over (see *Server archive:
  `install.sh --upgrade`* below): backup, migration, switch of
  `current`, start, health check, automatic return to the previous
  version when the new one does not answer. Its JSON report is kept in
  `/var/lib/silene/backups/upgrade-<time>-<from>-to-<to>.json`.
- **Service stopped** (or an archive whose `silene update capabilities`
  does not announce the update contract this `install.sh` speaks): the data
  is copied to `/var/lib/silene/backups/pre-upgrade-<time>-<from>-to-<to>`
  (the space is checked first; 7 copies kept), `current` is switched,
  `silene selfcheck` and `silene migrate` run as `silene`; if they fail,
  the copy is put back and `current` switched back.

Going back on purpose is a symlink switch plus, when the upgrade copied
or migrated the data, that copy put back:

```bash
sudo /opt/silene/current/install.sh --rollback
```

The plan says which copy comes back: the one of the most recent upgrade
between the two versions, the `update apply` report or the pre-upgrade
copy, whichever is newer. A newer report without a backup (that upgrade
migrated nothing) puts nothing back: an older copy would predate the
data in service. Data written since the upgrade is lost with an `update
apply` backup, or kept aside in `/var/lib/silene/backups/rolled-back-*`
with a pre-upgrade copy. Either way the publication is left suspended
(decisions I-19, I-33): `silene update restore` writes the suspended
configuration revision in its own switch for a backup, `silene update
mark-restored` of the previous version (as `silene`, once the copy is
back) for a pre-upgrade copy; when that revision cannot be written, the
rollback stops before switching, service stopped. Resume the
publication from the console once you have checked what came back. A
previous version too old to write it is named in the plan.

### Uninstall

```bash
sudo /opt/silene/current/uninstall.sh                     # keeps /var/lib/silene, /etc/silene and the account
sudo /opt/silene/current/uninstall.sh --backup-to /root/silene-export   # the same, a backup exported first
sudo /opt/silene/current/uninstall.sh --purge --backup-to /root/silene-export
sudo /opt/silene/current/uninstall.sh --purge --no-backup # deletes them, nothing kept
```

Without `--purge`, the configuration, the admin and API keys, the mirror
and the backups stay; installing the archive again reuses them. API
keys stop working while Silene is removed.

`--backup-to DIR` runs `silene backup create` as `silene` first and
copies the archive to `DIR` (root, `0700`; the file `0600`), outside
`/opt/silene`, `/var/lib/silene` and `/etc/silene`; if the backup fails,
nothing is removed. `--purge` asks for that choice: with a terminal it
offers the export (`/root/silene-export` by default, `no` to skip); with
`--yes` it refuses until `--backup-to DIR` or `--no-backup` is given.
The backup holds no secret: source credentials are entered again after a
restore; admin and API keys come back as hashes (with the same
`SILENE_API_KEY_PEPPER`, if one is set).

To restore it on a new install:

```bash
sudo ./install.sh --yes --enable
sudo systemctl stop silene
sudo install -o silene -g silene -m 0600 /root/silene-export/<name>.silene-backup /var/lib/silene/backups/
sudo -u silene /opt/silene/current/bin/silene backup restore <name>.silene-backup
sudo systemctl start silene
```

The publication comes back **suspended** (decisions I-19, I-33): check
what came back, re-enter the source credentials, then resume it from the
console.

### Build the archive

```bash
make server-archive        # = scripts/server-archive/build.sh
```

The build runs on the target architecture (x86_64, or aarch64 on an ARM
machine), downloads the python-build-standalone release pinned with its
SHA-256 in `scripts/server-archive/runtime.lock`, installs
`requirements.txt` with `--require-hashes` (binary wheels only) and the
project wheel, removes pip, and writes
`dist/server-archive/silene-server-<version>-linux-<arch>.tar.gz` and
`SHA256SUMS`. File order, owners and dates are fixed
(`SOURCE_DATE_EPOCH`, last commit by default). The `server-archive`
workflow builds both architectures and runs the install tests; it
publishes nothing.

## Verifying a release

Each release (lots L7-c, L7-e) comes from the `release.yml` workflow, run
on the pushed tag `v<version>` after lint, tests, the real-backend suites
(Elasticsearch, OpenSearch, Solr), docker-e2e on the very image published,
the server archive and desktop install tests and, once a previous release
exists, the upgrade from that release's published image and archive,
both verified with cosign (TST-19: a missing one stops the release). A
maintainer then approves the protected `release` environment; the GitHub
release is created as a draft, its files downloaded again and verified,
and only then published, so a release is complete or absent
([docs/signing.md](./docs/signing.md)). Nothing in it is signed with a
stored key: the
signatures are *keyless* (Sigstore), bound to the workflow identity
`https://github.com/maribakulj/mini-GLAM-API/.github/workflows/release.yml@refs/tags/v<version>`
and logged in the public Rekor transparency log. Install
[cosign](https://docs.sigstore.dev/cosign/system_config/installation/)
3 or later (the release signs with 3.1.6, whose bundles are in the
Sigstore bundle format) to check them.

**Release assets.**

| File | What it is |
|---|---|
| `silene-server-<v>-linux-<x86_64\|aarch64>.tar.gz` | the server archives |
| `silene-server-<v>-linux-<arch>.cdx.json` | CycloneDX SBOM of each archive (runtime, every package) |
| `silene-image-<v>-linux-<amd64\|arm64>.cdx.json` | CycloneDX SBOM of each platform of the image |
| `silene_api-<v>-*.whl`, `silene_api-<v>.tar.gz` | wheel and sdist |
| `silene-<v>-preview-windows-x64.msi`, `silene-<v>-preview-macos-arm64.pkg` | desktop installers: unsigned technical-evaluation previews (see *Desktop bundle*) |
| `SHA256SUMS` | SHA-256 of every file above |
| `SHA256SUMS.sigstore.json`, `silene-server-*.tar.gz.sigstore.json` | Sigstore bundles: signature, certificate, transparency log entry |

**Files.** Check the signature of `SHA256SUMS`, then the files against it:

```bash
cosign verify-blob --bundle SHA256SUMS.sigstore.json \
  --certificate-identity-regexp '^https://github.com/maribakulj/mini-GLAM-API/.github/workflows/release.yml@refs/tags/v' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-github-workflow-trigger push \
  SHA256SUMS
sha256sum -c SHA256SUMS --ignore-missing     # only the files you downloaded
```

A server archive also carries its own bundle
(`cosign verify-blob --bundle silene-server-<v>-linux-x86_64.tar.gz.sigstore.json ...`,
same options). To pin one release rather than any tag, replace the
regular expression by `--certificate-identity
https://github.com/maribakulj/mini-GLAM-API/.github/workflows/release.yml@refs/tags/v<version>`.
`--certificate-github-workflow-trigger push` is part of the check: a
release is only ever published by a tag push (decision I-20), and a
manual run of the workflow on a tag carries the same identity, so the
trigger is what tells them apart.

**Image.** `ghcr.io/maribakulj/silene:<version>` (and `latest` for the
highest final version published: a fix for an older line, `v1.4.3`
after `v2.0.0`, leaves `latest` on `v2.0.0`; the GitHub release follows
the same rule) is one index for `linux/amd64` and `linux/arm64`. The
signature covers the index and each platform:

```bash
cosign verify ghcr.io/maribakulj/silene:<version> \
  --certificate-identity-regexp '^https://github.com/maribakulj/mini-GLAM-API/.github/workflows/release.yml@refs/tags/v' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-github-workflow-trigger push
# The SBOM of one platform, as a signed attestation:
cosign verify-attestation --type cyclonedx ghcr.io/maribakulj/silene:<version> \
  --certificate-identity-regexp '^https://github.com/maribakulj/mini-GLAM-API/.github/workflows/release.yml@refs/tags/v' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-github-workflow-trigger push > /dev/null
```

Deploy by digest (`ghcr.io/maribakulj/silene@sha256:...`, given in the
release notes) rather than by tag; `deploy/k8s/silene.yaml` names the
version of its release, never `latest`.

**Provenance.** A SLSA build provenance attestation (GitHub artifact
attestations) covers the image index and every file of `SHA256SUMS`:

```bash
gh attestation verify silene-server-<v>-linux-x86_64.tar.gz --repo maribakulj/mini-GLAM-API
gh attestation verify oci://ghcr.io/maribakulj/silene:<version> --repo maribakulj/mini-GLAM-API
```

**SBOM.** The `.cdx.json` files are CycloneDX JSON (1.6 or later, made
by syft 1.57.2): feed them to a vulnerability scanner (`grype sbom:<file>`,
Dependency-Track...). They list the Python runtime and every package the
archive or the image ships.

**Desktop installers** are unsigned technical-evaluation previews until
the signing services of [docs/signing.md](./docs/signing.md) are set up;
the release notes say, for each installer, whether it is signed.
`SHA256SUMS` and its signature cover them either way. Each was installed,
self-checked with no Python on the `PATH`, launched and probed on a
clean runner before the release (*Desktop bundle*), and again once
signed. A signed one can also be checked on its platform:

```powershell
Get-AuthenticodeSignature .\silene-<v>-preview-windows-x64.msi   # Status: Valid
```

```bash
pkgutil --check-signature silene-<v>-preview-macos-arm64.pkg        # Developer ID Installer
spctl --assess --type install -v silene-<v>-preview-macos-arm64.pkg # accepted, Notarized Developer ID
```

### Release dry run

`make release-dry-run` (`scripts/release/dry-run.sh`) does locally, for
this machine's architecture only, what the release workflow checks: the
pinned syft (`scripts/release/tools.lock`, SHA-256 checked), the image
(native BuildKit build, OCI archive, `silene selfcheck` in it), the
server archive, both SBOMs, the image index merged by digest and pushed
to a throwaway registry on `127.0.0.1:5000`, then `build/release/bundle`
with its `SHA256SUMS`, verified. `ARGS=--e2e` adds docker-e2e on the
image; `ARGS=--no-registry` skips the registry. It needs Docker (buildx),
skopeo, curl and the network; it signs and publishes nothing. In CI, a
pull request touching the release chain (or the desktop app, whose
installers are release gates, decision I-24) runs the whole `release.yml`
as a dry run, and so does a manual run (`workflow_dispatch`): it has no
input and never publishes (decision I-20). The tag push is the only way
to publish.

**Dispatch before tagging.** Before pushing a release tag, run
`release.yml` by `workflow_dispatch` on the commit to tag (Actions →
Release → Run workflow, or `gh workflow run release.yml --ref <branch>`),
and push the tag only if that run is green: its runners are pinned
(`ubuntu-24.04`, `windows-2025`, `macos-15`), so the tag run builds on the
same systems. Then push `v<version>` (matching `pyproject.toml`); after
the gates, approve the `release` environment when the run asks
(docs/signing.md, *The `release` environment*).

### Re-running a release

A version keeps one content (decision I-20): a tag is never moved nor
reused, and nothing rebuilds a published version.

- **A job of the tag run failed** (a transient outage, a registry or API
  error): use **Re-run failed jobs** on that same run. GitHub reuses the
  artifacts of the jobs that passed and the same commit; `publish` asks
  for a new approval and picks up where it stopped: an image already in
  the registry with the verified digest is not pushed again, a draft left
  for the tag is deleted and recreated. A version already present with
  another digest, or a release already published for the tag, stops the
  job.
- **`plan` failed on the `release` environment** (missing, no reviewer,
  unrestricted): fix it, then **Re-run all jobs** on that run.
- **The re-run cannot finish** (a fix is needed in the tree, the run's
  artifacts expired after 7 days, GitHub refuses to re-run a run older
  than 30 days): publish a new version (`v<version+1>`, after the dispatch
  above). Leave the failed tag in place; a draft it left can be deleted by
  hand.

TST-19 reads the previous release of `maribakulj/mini-GLAM-API` and
`ghcr.io/maribakulj/silene`: once the first release is out, make its GHCR
package public, or the next release fails at TST-19.

## Deploying behind a reverse proxy

Silene does not terminate TLS (decision I-13): Caddy, nginx or Apache
httpd holds the certificate and forwards to Silene on the loopback
(`127.0.0.1:8000` with the server archive). Silene never opens a port,
obtains a certificate or changes the firewall itself (spec V1 §4.2).

### Network assistant

Console → **Network** (`/admin/ui/network`, FR/EN). Reach the console
through an SSH tunnel (`ssh -L 8000:127.0.0.1:8000 server`, then
`http://127.0.0.1:8000/admin`): the snippets below keep `/admin` off the
public address.

1. **Declare** the public address (`https://collections.example.org`,
   scheme and name only, no path), whether a reverse proxy sits in front
   and its address as Silene sees it (`127.0.0.1` when it runs on the
   same server, or its IP or network), and optional extra host names.
   The declaration applies at once, without a restart. A declaration
   that would refuse the address you are using to reach the console is
   refused.
2. **Copy** the proxy configuration generated for that name (Caddy,
   nginx, Apache); the listening address it forwards to can be changed
   on the page.
3. **Run the checks**, from the server itself: the name resolves; `GET
   <public address>/v1/livez` answers 200; the answer comes from this
   Silene (the request carries a signed token valid 60 s, and only this
   installation answers with what it saw); Silene saw the declared scheme
   and, behind a proxy, a request coming from the declared proxy. Every
   check says passed, failed (with the reason) or not run. Until all
   pass the dashboard's Security zone says HTTPS is declared but not
   checked (and a served publication is "ready locally", its external
   publication not validated); after, "HTTPS declared and checked from
   this server", dated by the check. The last report is kept in
   `SILENE_HOME/data/network_check.json`.

### What the declaration enforces

```yaml
network:            # called `proxy` before decision I-16: a `proxy:` key no longer loads
  public_base_url: https://collections.example.org
  trusted_proxies: [127.0.0.1]        # IP addresses or CIDR networks
  allowed_hosts: []                   # optional extra names, *.example.org allowed
```

- **Host.** Once `public_base_url` is set, only its host and
  `allowed_hosts` are answered from anywhere; any other `Host` gets
  `400 invalid_host` (JSON error, the value is neither echoed nor
  logged). A loopback name (`localhost`, `127.0.0.1`, `::1`) is answered
  besides only when the TCP peer, read before any `X-Forwarded-For`
  rewrite, is the loopback (`::ffff:127.0.0.1` included) and the request
  carries none of `Forwarded`, `Via`, `X-Forwarded-For`, `X-Forwarded-Host`,
  `X-Forwarded-Proto`, `X-Real-IP` (decision I-17): the health check of
  `update apply`, the container's `HEALTHCHECK` and an SSH tunnel pass; a
  proxy on the same server relaying an outside `Host: localhost` does
  not. A name listed in `allowed_hosts`, `localhost` included, is
  answered from any peer. Without `public_base_url`, a non-empty
  `allowed_hosts` alone is enforced; both empty answer any Host
  (workstation only).
- **Docker published port.** A port published with `docker run -p
  8000:8000` reaches Silene from the bridge gateway (`172.17.0.1`), not
  from the loopback: `http://localhost:8000` on the host is refused once
  an address is declared. Go through the public address, or list
  `localhost` in `network.allowed_hosts`. The network assistant refuses a
  declaration that would cut off the console you are using that way.
- **Kubernetes probes.** The kubelet sends the pod IP as `Host`, refused
  once an address is declared: give both probes
  `httpHeaders: [{name: Host, value: <public host>}]` (commented in
  `deploy/k8s/silene.yaml` next to `public_base_url`).
- **Links.** The OAI-PMH `baseURL` (`public_base_url` + `/v1/oai`) and
  `<request>`, and the links the console shows, are built on
  `public_base_url`, never on the request's `Host`; `oai.base_url` no
  longer exists (decision I-16) and is refused at load. With nothing
  declared they use a checked `Host` or the listening socket.
- **Forwarded headers.** `X-Forwarded-For` (every header line, in order,
  read right to left: the right-most address that is not a trusted proxy
  is the client) and
  `X-Forwarded-Proto` are applied only when the TCP peer is in
  `trusted_proxies`; from anyone else they are ignored. `Forwarded`
  (RFC 7239) and `X-Forwarded-Host` are never read. `silene run` starts
  uvicorn with `proxy_headers=False`, so uvicorn no longer trusts
  `127.0.0.1` on its own; `["*"]` trusts every peer and is only safe when
  nothing but the proxy can reach Silene. Entries that are not an IP
  address or network (a host name) are refused at load.
- **HTTPS.** An `https` public address requires `trusted_proxies` (the
  proxy terminating TLS) and `auth.admin_cookie_secure: true`; Silene then
  marks its language cookie `Secure` too and sends
  `Strict-Transport-Security: max-age=31536000` on the requests that
  arrived over HTTPS, as the trusted proxy reports it with
  `X-Forwarded-Proto: https` (decision I-18; RFC 6797 forbids it over
  plain HTTP, so the loopback health check never gets it). HSTS is not
  tied to `SILENE_ENV=production`, and a plain-HTTP address never gets
  it. Once browsers have seen it, going back to an `http` address locks
  returning visitors out for a year: the network page warns about it.
- **`includeSubDomains`, `preload`.** Silene pins only the published
  name. Pinning every subdomain, or entering the preload lists, is the
  institution's decision for its whole domain: make it at the proxy, and
  have the proxy *replace* Silene's header rather than add a second one
  (browsers read only the first). Caddy, inside `reverse_proxy`:
  `header_down Strict-Transport-Security "max-age=31536000;
  includeSubDomains"`; nginx: `proxy_hide_header
  Strict-Transport-Security;` then `add_header Strict-Transport-Security
  "max-age=31536000; includeSubDomains" always;`; Apache: `Header unset
  Strict-Transport-Security` then `Header always set
  Strict-Transport-Security "max-age=31536000; includeSubDomains"`.

### Example: Caddy (certificate obtained automatically)

```caddyfile
collections.example.org {
    @console path /admin /admin/* /admin-static/*
    respond @console 404
    # Caddy sets X-Forwarded-For / X-Forwarded-Proto itself.
    reverse_proxy 127.0.0.1:8000
}
```

### Example: nginx

```nginx
server {
    listen 80;
    listen [::]:80;
    server_name collections.example.org;
    # The declared origin, never a name the client sent.
    return 301 https://collections.example.org$request_uri;
}

server {
    listen 443 ssl;
    listen [::]:443 ssl;
    ssl_certificate     /etc/ssl/certs/collections.example.org.pem;
    ssl_certificate_key /etc/ssl/private/collections.example.org.key;
    server_name collections.example.org;

    location ^~ /admin { return 404; }

    location / {
        proxy_pass http://127.0.0.1:8000;
        # The Host as the client sent it, port included ($host drops it).
        proxy_set_header Host $http_host;
        # Replace, never append: what the client sent proves nothing.
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Forwarded "";
        proxy_set_header X-Forwarded-Host "";
    }
}
```

How far each configuration is proven: CI serves the nginx one for real
(job `tls-proxy`, decision I-59): a certificate from a throwaway CA, a
real Silene behind it, links and redirects on the declared address,
HSTS over HTTPS only, the console answering 404, an unknown `Host`
refused, `X-Forwarded-*` from the client ignored, `/v1/readyz` following
the publication, and a client without the CA refused. The Caddy and
Apache configurations are generated the same way but not run in CI.

### Example: Apache httpd

```apache
# Modules: proxy, proxy_http, headers, ssl
<VirtualHost *:80>
    ServerName collections.example.org
    Redirect permanent / https://collections.example.org/
</VirtualHost>

<VirtualHost *:443>
    ServerName collections.example.org
    SSLEngine on
    SSLCertificateFile    /etc/ssl/certs/collections.example.org.pem
    SSLCertificateKeyFile /etc/ssl/private/collections.example.org.key
    ProxyPreserveHost On
    RequestHeader set X-Forwarded-Proto "https"
    RequestHeader unset Forwarded
    <LocationMatch "^/admin">
        Require all denied
    </LocationMatch>
    ProxyPass        / http://127.0.0.1:8000/
    ProxyPassReverse / http://127.0.0.1:8000/
</VirtualHost>
```

The assistant generates the same three for the declared name and
listening address.

### Backend authentication

Elasticsearch 8+ ships with security enabled by default. Configure the
adapter's credentials under `backend.auth` — never in `backend.url`:

```yaml
backend:
  url: https://elasticsearch.internal:9200
  auth:
    mode: basic          # none | basic | bearer | api_key
    username: silene_ro
    password_env: SILENE_BACKEND_PASSWORD   # secret read from env at boot
```

Inline `password` / `token` values are accepted in-memory (so a
round-trip through `PUT /admin/v1/config` works) but are stripped by
`ConfigManager.save()` so the on-disk YAML never contains the secret.
The `*_env` indirection is the recommended form.

Credentials are only sent over HTTPS, or to this machine (`localhost`,
`127.0.0.0/8`, `::1`). A `backend.url` on plain `http://` with any
`auth.mode` other than `none` is refused, including on a private Docker
network (CON-05): enable TLS on the cluster, or give Silene anonymous
read access to the published index.

The account needs `read` and `view_index_metadata` on the published
index or alias, nothing on the cluster. Without the cluster `monitor`
privilege the root answers 403: Silene then identifies the engine from
the indices' `index.version.created` and grades it B with the version
unverified (wizard: "not readable"). `monitor` is optional on
Elasticsearch, where it opens the whole cluster state; on OpenSearch,
grant the single action `cluster:monitor/main` so the version is checked
against the supported range. The expert configuration's *Test the connection* refuses
credentials over plain `http://` to a remote host before sending them.

### Multi-worker deployments

The default rate limiter is **per-process**. Running with more than one
worker without a shared backend silently multiplies the published
public rate limit by the worker count. Silene therefore:

- refuses to start in production (`SILENE_ENV=production`) when
  `SILENE_WORKERS` / `WEB_CONCURRENCY` / `UVICORN_WORKERS > 1` and
  `SILENE_RATE_LIMIT_REDIS_URL` is unset;
- prints a loud warning in development in the same situation.

Set `SILENE_RATE_LIMIT_REDIS_URL=redis://...` to share state across
workers, or keep the default single-worker run.

The ceiling of calls to the source is per process too (decision I-53):
`backend.max_concurrent_requests` (5 by default) bounds what one worker
sends a search engine at once, so the source receives up to
`workers × max_concurrent_requests` searches. Silene writes that
effective value to its log at start (`source_concurrency_ceiling`) and
shows it in `GET /admin/v1/status` (`backend.concurrency`); lower the
setting when you add workers in front of a small source. The circuit
breaker is per process as well: each worker stops calling a failing
source on its own count.

The share of each public caller is per process too (decision I-61):
`rate_limit.public_max_inflight` (2 by default) requests at once per
caller and per worker, so up to `workers × public_max_inflight` with
several workers. Behind a reverse proxy, declare it in
`network.trusted_proxies`: otherwise every caller has the proxy's
address and shares one share.

### Example: Traefik (static labels)

```yaml
labels:
  - traefik.enable=true
  - traefik.http.routers.silene.rule=Host(`silene.example.org`)
  - traefik.http.routers.silene.entrypoints=websecure
  - traefik.http.routers.silene.tls=true
  - traefik.http.services.silene.loadbalancer.server.port=8000
  # Ensure Traefik forwards the standard X-Forwarded-* headers (default on),
  # and list Traefik's address in network.trusted_proxies.
```

### Sanity check

After deploying, from an external client:

```bash
# Public liveness should be reachable without a key.
curl -sfI https://silene.example.org/v1/livez

# Any other Host is refused.
curl -s -H 'Host: evil.example' http://127.0.0.1:8000/v1/livez   # expect invalid_host

# /metrics should refuse anonymous scrapes in prod.
curl -sI https://silene.example.org/metrics               # expect 401
curl -sI https://silene.example.org/metrics \
     -H "Authorization: Bearer $SILENE_METRICS_TOKEN"     # expect 200

# /docs should be hidden (404) in prod.
curl -sI https://silene.example.org/docs                  # expect 404
```

Audit logs (look for `"route":"/v1/..."` entries) should carry the real
client IP in their `subject` / rate-limit bucket. If they still report the
proxy IP, `network.trusted_proxies` is not picking up the hop.

## Updating and rolling back (decision I-12)

Nothing is downloaded by Silene (no signed update channel in V1): you
bring the new version. Whenever a database schema must change, the data
is backed up first, then migrated, and the backup is restored if the
migration fails.

- **At start.** `silene run` and `silene start` (hence the systemd unit
  and the container image, whose command is now `silene run`) check the
  state database and the mirror store before serving. Nothing to
  migrate: nothing is written. Otherwise: a backup, then the migrations;
  on failure the backup is restored and the start stops with
  `update_migration_failed` and the backup's path. A database newer than
  the running version is refused (`update_schema_newer`): install the
  newer version again, or restore a backup made by this one.
- **Backups** (format 2, decisions I-10, I-34).
  `SILENE_HOME/backups/manual-<time>[-<label>].silene-backup` (yours) and
  `auto-<time>-<label>.silene-backup` (before a migration or a restore),
  0600 in a 0700 directory. A zip with `manifest.json` (format, Silene
  version, date, kind, installation identity, SHA-256 of each member,
  `contains_secrets: false`, schema versions, the publication status and
  revision, the OAI identity, the names of the secrets left out), the
  state database and the mirror store (copied hot with SQLite's backup
  API, the service running or not) and every configuration revision kept
  up to the active one (`config/revisions/<n>/`), read under the
  revisions' lock. Secrets (`SILENE_HOME/secrets`, the key files in
  `SILENE_HOME/data`: bootstrap key, OAI token key, CSRF key) are never
  in it; an inline secret is redacted. API keys survive as hashes in the
  state database: an installation that hashes them with
  `SILENE_API_KEY_PEPPER` needs the same value wherever the backup is
  restored. Format 1 archives (earlier versions) are still read.
  Refused before anything is written when the disk lacks room for twice
  the databases and configuration plus the largest database and 16 MiB
  (`update_insufficient_space` before a migration,
  `backup_insufficient_space` for a manual backup,
  `restore_insufficient_space` before a restore).
- **Retention** (decision I-34). The 7 most recent automatic backups are
  kept. Manual backups are never deleted by Silene: download them, then
  delete them (console, `DELETE /admin/v1/backups/{name}`, `silene
  backup delete`). The console and `GET /admin/v1/backups` advise
  (`conseil`) above 10 manual backups or when the free space is below the
  largest backup, and raise an `incident` when the backup taken before a
  migration would no longer fit: free space before the next update.
  To erase a backup for good (a request to erase personal data it
  holds), delete the file wherever it was copied: Silene keeps no other
  copy, except the state a restore replaced (`restore/replaced-*`, the
  most recent only: delete it too).
- **Commands.**

  ```bash
  silene backup create [--label L] [--without-mirror] [--json]  # a manual backup, running or not
  silene backup list [--json]                  # backups and retention advice
  silene backup verify <name|path> [--json]    # every member against its checksum
  silene backup restore [<name|path>] [--cancel] [--json]
  silene backup delete <name> [--json]
  silene update migrate [--label from-1.0] [--json]   # backup, migrate, restore on failure
  silene update restore --backup <path> [--json]      # backup restore, service stopped
  silene update mark-restored --archive <name> [--json]  # suspend after a restore made by hand
  silene update capabilities [--json]                 # the update contract (read by install.sh)
  ```

  The `update` commands and a `backup restore` with the service stopped
  hold the instance lock and refuse with `update_service_running` while
  a server runs on the home. None of them validates the whole
  configuration: they read `storage.sqlite_path` from the raw YAML (the
  default otherwise), so a configuration the installed version refuses
  (a block renamed since) does not stop a migration. A file that is not
  YAML, or not a mapping, is refused as JSON (`update_config_unreadable`,
  exit 4). With `--json`, `migrate` prints `{"status": "backup_taken",
  "backup": ...}` once its backup exists and before the first migration,
  then its outcome.
- **Restore** (decision I-33). Every restore checks the archive (each
  member's SHA-256, no member the manifest does not list, a newer format
  or schema refused, the configuration valid for this version), backs
  the present state up (`auto-pre-restore-<time>`, unless the
  installation is blank), and stages the archive under
  `SILENE_HOME/restore/`, all before anything Silene serves changes. It
  is then switched in by one journalled step: the databases, the
  configuration revisions and their pointer, and the secrets the
  restored revisions cannot use are moved aside to
  `restore/replaced-<time>-<id>`, the archive's put in their place, and a
  new configuration revision written, numbered past both the archive's
  and the replaced ones, its publication suspended (reason
  `restored_from_backup: <archive>`) and its publication revision past
  the replaced one (it never goes back). An archive older than the
  revisions brings its configuration file back as revision 1 of the
  restored history. A crash at any step is finished (the switch had
  committed) or undone and tried once more at the next start;
  interrupted twice, the restore is abandoned, the previous state kept
  whole, and an incident says so (`restore/failed.json`, the console and
  `GET /admin/v1/restore`; acknowledge it with `DELETE
  /admin/v1/restore`). A target on another filesystem than
  `SILENE_HOME` (`SILENE_STATE_DB_PATH` elsewhere) is refused
  (`restore_cross_device`): the switch needs atomic renames.
  The backend credentials of the replaced installation are never sent to
  another backend: they carry over only when the archive comes from this
  installation, was not uploaded, and its backend has the same origin
  (scheme, host, port) as the replaced active one. Otherwise (another
  installation, an uploaded archive whatever its `installation_id`, or
  another backend) the restored revision's `*_env` and `*_file`
  references are cleared and the console lists the credentials to
  re-enter (reason `...; backend credentials to re-enter`).
  - *Service stopped*: `silene backup restore <name|path>` (or `silene
    update restore --backup <path>`) prepares and switches at once.
  - *From the console* (Maintenance, *Restore*, confirmed) or `POST
    /admin/v1/restore`: prepared while serving, switched in at the next
    start by `silene run`, `silene start` or the desktop app, before any
    database opens. A server started otherwise (`uvicorn` alone) refuses
    to start while a restore is prepared (`restore_not_applied`).
    *Restart Silene now* is offered only when something starts Silene
    again: the server archive's systemd unit (`SILENE_SUPERVISOR=systemd`,
    `RestartForceExitStatus=75`), a container whose restart policy brings
    it back (`SILENE_SUPERVISOR=container`: the compose file's `restart:
    unless-stopped`, Kubernetes), the desktop app (it restarts in its own
    window). Otherwise the page shows the commands: stop Silene, start it
    again. `silene backup restore --cancel` or *Cancel this restore* drops
    a prepared restore before it is applied.
  - *From another installation*: copy the archive into the backups
    folder the Maintenance page shows (or send it with `POST
    /admin/v1/backups/upload`), then restore it. API keys, public
    identifiers and the OAI identity come back. The source's secrets do
    not: the dashboard, the wizard and the Maintenance page list the
    **credentials to re-enter**, and publishing is refused with
    `credentials_missing` until they are. The OAI resumption-token key is
    the new installation's (open harvests start again); set
    `SILENE_OAI_TOKEN_KEY` to the same value on both to keep them.
  - An encrypted backup (a passphrase that would let secrets travel with
    it) is not in V1 (`app/TODO.md`).
- **Publication after a restore** (decision I-19). A restore leaves the
  publication suspended, whatever the mode and the age of the backup:
  the configuration it brings back may predate an emergency
  unpublication, and its mirror may hold records a later synchronisation
  had withdrawn. The suspension is the revision written by the switch
  itself, so the first request after the restore already finds it. Check
  what came back, then resume from the console; resuming is refused
  (`409 visibility_stale`) while a harvested source's visibility check is
  expired: run a full synchronisation first. `--rollback` (passed by
  `update apply` when it restores the backup it took minutes earlier,
  service stopped) takes no pre-restore backup, writes no revision (the
  archive's active one comes back as it was) and reports `"unchanged"`.
  `install.sh --rollback` restores an `update apply` backup without
  `--rollback`, and marks a pre-upgrade copy with `silene update
  mark-restored`: suspended either way.
- **Exit codes.** `silene update restore`: 0 done, 3 the restore was
  abandoned (the previous state kept; read the incident), 4 refused,
  nothing changed. `silene update migrate`: 0 done, 1 migration failed
  and data restored, 3 restore failed too (restore by hand before
  starting any version), 4 refused. `silene backup …`: 0 done, 2
  refused, 1 a restore abandoned.

### Server archive: `install.sh --upgrade`

The server archive installs each version in `/opt/silene/<version>`,
points `/opt/silene/current` at the one in service and keeps the data in
`/var/lib/silene`. On upgrade, `install.sh` copies the new version beside
the others and hands over, as root, to the new version's:

```bash
/opt/silene/<new>/bin/silene update apply --install-root /opt/silene --new <new> \
    --home /var/lib/silene --service silene.service --user silene --group silene \
    --health-url http://127.0.0.1:8000/v1/livez [--health-timeout 60] \
    --unit-file /opt/silene/<new>/systemd/silene.service \
    --unit-path /etc/systemd/system/silene.service
```

1. `systemctl stop silene.service`;
2. as `silene`, `silene update migrate --json` (backup, migrations,
   restore on failure). Its outcome is read strictly: only an error that
   guarantees the data is as before (`update_migration_failed`, which
   restored its backup, or a refusal before any change) restarts the
   previous version (exit 1). Anything else (killed by a signal or the
   OOM killer, a traceback, no JSON, an unknown code) restores the backup
   `migrate` announced before migrating, then restarts the previous
   version (exit 1); without an announced backup, the service stays
   stopped (exit 3);
3. the new unit replaces the old one in `--unit-path` (atomic rename,
   `daemon-reload`) only now that the data suits the new version;
   `current` is switched with one atomic rename, the service started,
   and `/v1/livez` polled for `--health-timeout` seconds;
4. it does not start or does not answer: stop, `silene update restore
   --rollback` of that backup as `silene` (the publication is left as it
   was, decision I-19), the old unit put back, `current` switched back,
   service started and checked (exit 2).

**Health check.** A service listening on a wildcard address is probed
over the loopback (`0.0.0.0` → `127.0.0.1`, `::` → `[::1]`), an IPv6
literal in brackets; the loopback exception (decision I-17) admits it.
On another address, the probe names the declared public host in `Host`
(`network.public_base_url`, or the first name of
`network.allowed_hosts`), read from the raw configuration, so that the
`Host` check admits it once an address is declared.

It prints one JSON line (`status`, `previous`, `new`, `serving`, `backup`,
`detail`). Exit codes: 0 updated, 1 migration failed (data restored,
previous version serving), 2 rolled back (new version did not start or
did not answer, previous version serving), 3 the automatic rollback
failed, the migration's outcome is unknown, or the previous version does
not answer (manual intervention), 4 refused, nothing changed.
`install.sh` reads the exit code together with the report's `status`
(`updated`, `migration_failed`, `rolled_back`, `rollback_failed`,
`failed`): any other pair (a Python that died with exit 1 and no report,
137 when killed, an argparse error's 2) is reported as an unknown state
to check by hand, never as "data restored". To go back later by hand: stop the service, run
`sudo -u silene /opt/silene/current/bin/silene update restore --backup
<path from the report>`, point `current` back, start the service, then
resume the publication from the console (the restore suspended it,
decisions I-19, I-33).

`install.sh` hands over only to a version that says it speaks this
contract: it runs `<new>/bin/silene update capabilities --json` (as root,
offline, reading no data) and checks for contract `silene-update`
version 3 (`--unit-file`/`--unit-path`, `mark-restored`, a restore that
suspends in its own switch) with an `apply`
command. It checks the archive against its `MANIFEST.sha256` before
that probe runs anything from it. Any other answer (an archive older
than L7-b exits with a usage error) takes the offline path.
