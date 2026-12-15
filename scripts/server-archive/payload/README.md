# Silene — Linux server archive

This archive installs Silene as a systemd service on a Linux server. It
holds everything Silene needs: a Python runtime (python-build-standalone),
the frozen dependencies, the service unit and the installer. The server
needs no Python and no network access to install it.

Declared systems: Ubuntu 22.04 and 24.04, Debian 12, Rocky Linux 9
(x86_64 and aarch64, glibc). Root access is needed once, to create the
`silene` account and the service. On Rocky Linux with SELinux enabled,
`install.sh` restores the default file labels; read the SELinux note of
`INSTALL.md` in the Silene repository.

## Install

```sh
sha256sum -c SHA256SUMS --ignore-missing     # next to the downloaded archive
tar -xzf silene-server-<version>-linux-<arch>.tar.gz
cd silene-server-<version>-linux-<arch>
sudo ./install.sh --dry-run                  # what it would change
sudo ./install.sh --enable                   # install, enable and start
```

`install.sh` lists every change and asks before doing anything (`--yes`
for an unattended install). It creates:

| Path | Content |
|---|---|
| `/opt/silene/<version>/` | this archive, read-only (root) |
| `/opt/silene/current` | symlink to the version in service |
| `/var/lib/silene/` | data, configuration and keys (`silene`, 0750) |
| `/etc/silene/silene.env` | service settings: listen address and port |
| `/etc/systemd/system/silene.service` | the hardened unit |

Then it runs `silene selfcheck`, `silene init` and `silene migrate` as
the `silene` user and prints how to sign in for the first time:

1. Open `http://127.0.0.1:8000/admin/login` on the server, or from your
   computer through `ssh -L 8000:127.0.0.1:8000 <server>`.
2. Sign in with the admin key: `sudo cat /var/lib/silene/data/bootstrap_admin.key`.
3. Follow the setup wizard. The public API stays private until you publish.

Silene listens on loopback only. To publish it under a public name, put
a reverse proxy (Caddy or nginx) in front of it: see `INSTALL.md` in
the Silene repository.

## Commands

```sh
sudo systemctl status silene
sudo journalctl -u silene
sudo -u silene /opt/silene/current/bin/silene selfcheck    # service stopped
```

## Upgrade and rollback

Extract the new archive and run its `install.sh`; the installed version
stays beside the new one in `/opt/silene`.

- Service running: the new version's `silene update apply` takes over:
  backup, migration, switch of `/opt/silene/current`, start, check of
  `/v1/livez`, and by itself the return to the previous version when the
  new one does not answer.
- Service stopped: the data is copied to
  `/var/lib/silene/backups/pre-upgrade-*` (the seven most recent copies
  are kept), `current` is switched, `selfcheck` and `migrate` run; if a
  step fails, the copy is put back and the previous version restored.

To go back on purpose: `sudo /opt/silene/current/install.sh --rollback`.
The previous version comes back, with the data of before the upgrade
when the upgrade copied or migrated it.

## Uninstall

Before removing Silene, its console page *Remove Silene* unpublishes,
revokes the partner keys, stops the synchronisations and deletes the
copy (OAI-PMH clients receive a deletion notice for what they were
served); then:

```sh
sudo /opt/silene/current/uninstall.sh            # keeps /var/lib/silene and /etc/silene
sudo /opt/silene/current/uninstall.sh --purge --backup-to /root/silene-export
                                                 # exports a backup, then deletes them and the account
sudo /opt/silene/current/uninstall.sh --purge --no-backup
```

`--backup-to DIR` runs `silene backup create` first and copies the
archive to `DIR`; if it fails, nothing is removed. `--purge` needs
`--backup-to DIR` or `--no-backup` (it asks when run from a terminal).
After a new install, `silene backup restore` puts the backup back, the
publication suspended until you resume it (`INSTALL.md`, *Uninstall*).

## Workstation: user mode, no installation

To evaluate Silene on a Linux workstation, run the archive as yourself,
without `install.sh` and without root:

```sh
tar -xzf silene-server-<version>-linux-<arch>.tar.gz -C ~
~/silene-server-<version>-linux-<arch>/bin/silene start    # Ctrl+C to stop
```

`silene start` opens your browser on the setup wizard and serves on
`http://127.0.0.1:8000`. Without `/etc/silene/silene.env`, the data go to
`$XDG_DATA_HOME/silene` (by default `~/.local/share/silene`), never into
this directory; the admin key is `data/bootstrap_admin.key` there. To
remove everything, delete this directory and that one.

## Contents

- `bin/silene`: the launcher; it runs the bundled Python only.
- `python/`: the runtime and the installed packages.
- `BUILDINFO`: version, architecture, runtime release and checksum, commit.
- `MANIFEST.sha256`: the checksum of every file; `install.sh` checks it.
- `LICENSE`: the Apache License 2.0, under which Silene is distributed.
- `share/requirements.frozen.txt`: the exact package versions.
