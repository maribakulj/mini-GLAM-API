#!/usr/bin/env bash
# Silene server uninstaller (Linux server archive, lot L7-a, INS-09).
#
#   sudo /opt/silene/current/uninstall.sh            remove the program, keep the data
#   sudo /opt/silene/current/uninstall.sh --purge --backup-to /root/silene-export
#                                                    export a backup, then delete everything
#
# Shows the list of changes and asks before making any (--yes skips the
# question). Without --purge, /var/lib/silene (configuration, admin and
# API keys, mirror, backups), /etc/silene and the silene account stay:
# installing the archive again picks them up as they were.
#
# --backup-to DIR exports a backup first (lot L6-g): `silene backup
# create` as the silene user, the archive copied to DIR (root, 0700),
# before anything is removed; if it fails, nothing is removed. --purge
# needs a choice: --backup-to DIR, or --no-backup (asked when a terminal
# is there, refused with --yes). A backup holds no secret: source
# credentials and the bootstrap admin key are not in it; admin and API
# keys survive as hashes. `silene backup restore` puts it back after a
# reinstall, the publication left suspended.
set -euo pipefail
export LC_ALL=C

PREFIX=/opt/silene
DATA_DIR=/var/lib/silene
CONF_DIR=/etc/silene
UNIT=silene.service
UNIT_PATH=/etc/systemd/system/$UNIT
SERVICE_USER=silene
SYS_PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
DEFAULT_EXPORT=/root/silene-export

ASSUME_YES=0
PURGE=0
DRY_RUN=0
BACKUP_TO=""
NO_BACKUP=0
PLAN=()

say() { printf '%s\n' "$*"; }
die() {
  printf 'uninstall.sh: %s\n' "$*" >&2
  exit 1
}

usage() {
  cat <<'EOF'
Usage: sudo uninstall.sh [--yes] [--purge] [--backup-to DIR | --no-backup] [--dry-run]

  (no option)      Stop and remove the service and the program in /opt/silene.
                   The data in /var/lib/silene, the settings in /etc/silene
                   and the silene account are kept.
  --backup-to DIR  First export a backup: `silene backup create`, the archive
                   copied to DIR. If the backup fails, nothing is removed.
                   `silene backup restore` puts it back after a reinstall.
  --purge          Also delete /var/lib/silene, /etc/silene and the account:
                   admin and API keys, configuration, mirror and backups are
                   lost for good. Needs --backup-to DIR or --no-backup (asked
                   when there is a terminal).
  --no-backup      Purge without exporting a backup.
  --yes            Do not ask for confirmation.
  --dry-run        Show what would be done and exit.
EOF
}

as_silene() {  # run a command as the service user, clean environment
  local runner
  if command -v runuser >/dev/null 2>&1; then
    runner=(runuser -u "$SERVICE_USER" --)
  elif command -v setpriv >/dev/null 2>&1; then
    runner=(setpriv "--reuid=$SERVICE_USER" "--regid=$SERVICE_USER" --init-groups --)
  else
    die "neither runuser nor setpriv is available; nothing was changed"
  fi
  (cd "$DATA_DIR" && "${runner[@]}" env -i "PATH=$SYS_PATH" LANG=C.UTF-8 "$@")
}

silene_program() {  # the version in service, else this uninstaller's own
  local own
  own=$(dirname -- "$(readlink -f -- "$0")")/bin/silene
  if [ -x "$PREFIX/current/bin/silene" ]; then
    printf '%s\n' "$PREFIX/current/bin/silene"
  elif [ -x "$own" ]; then
    printf '%s\n' "$own"
  else
    return 1
  fi
}

check_export_dir() {  # the export must outlive what this script removes
  local target
  target=$(readlink -m -- "$BACKUP_TO")
  case "$target/" in
    "$PREFIX"/* | "$DATA_DIR"/* | "$CONF_DIR"/*)
      die "--backup-to $BACKUP_TO is inside what Silene uses; choose a directory outside $PREFIX, $DATA_DIR and $CONF_DIR"
      ;;
  esac
  [ ! -e "$target" ] || [ -d "$target" ] || die "--backup-to $BACKUP_TO is not a directory"
  BACKUP_TO=$target
}

choose_backup() {  # --purge without --backup-to nor --no-backup
  local answer
  if [ "$ASSUME_YES" = 1 ] || [ ! -t 0 ]; then
    die "--purge deletes the data for good: add --backup-to DIR to export a backup first (silene backup create), or --no-backup"
  fi
  say "--purge deletes the data for good. Export a backup first (silene backup create)?"
  read -r -p "Directory to copy it to [$DEFAULT_EXPORT], or 'no': " answer
  case "$answer" in
    '') BACKUP_TO=$DEFAULT_EXPORT ;;
    n | N | no | NO | non | NON) NO_BACKUP=1 ;;
    *) BACKUP_TO=$answer ;;
  esac
}

export_backup() {  # silene backup create, then the archive copied to BACKUP_TO
  local cli created name
  cli=$(silene_program) || die "no Silene program to make the backup with; nothing was changed"
  say "Backing up: $cli backup create (as $SERVICE_USER)"
  if ! created=$(as_silene "$cli" backup create --label uninstall --json); then
    die "the backup failed (above); nothing was removed"
  fi
  name=$(printf '%s\n' "$created" | sed -n 's/.*"name": *"\([^"/]*\)".*/\1/p')
  if [ -z "$name" ] || [ ! -f "$DATA_DIR/backups/$name" ]; then
    die "silene backup create named no backup ($created); nothing was removed"
  fi
  if [ ! -d "$BACKUP_TO" ]; then  # a new export directory is root's alone
    mkdir -p -- "$(dirname -- "$BACKUP_TO")"
    mkdir -m 0700 -- "$BACKUP_TO"
  fi
  [ ! -e "$BACKUP_TO/$name" ] || die "$BACKUP_TO/$name already exists; nothing was removed"
  cp -- "$DATA_DIR/backups/$name" "$BACKUP_TO/$name"
  chmod 0600 -- "$BACKUP_TO/$name"
  say "Backup exported: $BACKUP_TO/$name"
}

have_systemd() { [ -d /run/systemd/system ] && command -v systemctl >/dev/null 2>&1; }

main() {
  while [ $# -gt 0 ]; do
    case "$1" in
      --yes | -y) ASSUME_YES=1 ;;
      --purge) PURGE=1 ;;
      --dry-run) DRY_RUN=1 ;;
      --no-backup) NO_BACKUP=1 ;;
      --backup-to)
        if [ $# -lt 2 ] || [ -z "$2" ]; then
          usage >&2
          exit 2
        fi
        BACKUP_TO=$2
        shift
        ;;
      --backup-to=?*) BACKUP_TO=${1#--backup-to=} ;;
      -h | --help)
        usage
        exit 0
        ;;
      *)
        usage >&2
        exit 2
        ;;
    esac
    shift
  done
  if [ "$DRY_RUN" = 0 ] && [ "$(id -u)" != 0 ]; then die "run as root"; fi
  if [ -n "$BACKUP_TO" ] && [ "$NO_BACKUP" = 1 ]; then
    die "--backup-to and --no-backup exclude each other"
  fi
  if [ "$PURGE" = 1 ] && [ -z "$BACKUP_TO" ] && [ "$NO_BACKUP" = 0 ] && [ -e "$DATA_DIR" ] \
    && [ "$DRY_RUN" = 0 ]; then
    choose_backup
  fi
  if [ -n "$BACKUP_TO" ]; then
    [ -d "$DATA_DIR" ] || die "--backup-to: there is no data to back up in $DATA_DIR"
    check_export_dir
  fi

  if have_systemd && systemctl cat "$UNIT" >/dev/null 2>&1; then
    PLAN+=("stop and disable $UNIT")
  fi
  [ -e "$UNIT_PATH" ] && PLAN+=("remove $UNIT_PATH")
  [ -d "$UNIT_PATH.d" ] && PLAN+=("remove the local drop-ins in $UNIT_PATH.d")
  [ -e "$PREFIX" ] && PLAN+=("remove $PREFIX (every installed version)")
  if [ "$PURGE" = 1 ]; then
    [ -e "$DATA_DIR" ] && PLAN+=("DELETE $DATA_DIR: configuration, admin and API keys, mirror, backups")
    [ -e "$CONF_DIR" ] && PLAN+=("DELETE $CONF_DIR (service settings)")
    getent passwd "$SERVICE_USER" >/dev/null && PLAN+=("delete the user '$SERVICE_USER'")
    getent group "$SERVICE_USER" >/dev/null && PLAN+=("delete the group '$SERVICE_USER'")
  fi
  if [ ${#PLAN[@]} -eq 0 ] && [ -z "$BACKUP_TO" ]; then
    say "Nothing to remove: Silene is not installed."
    exit 0
  fi
  if [ -n "$BACKUP_TO" ]; then
    PLAN=("export a backup first (silene backup create) to $BACKUP_TO" "${PLAN[@]}")
  fi

  say "Silene uninstall — planned changes:"
  local step answer
  for step in "${PLAN[@]}"; do say "  - $step"; done
  if [ "$PURGE" = 0 ]; then
    say "  kept: $DATA_DIR, $CONF_DIR and the '$SERVICE_USER' account (reinstalling reuses them;"
    say "        --purge deletes them). Published API keys stop working while Silene is removed."
  elif [ -z "$BACKUP_TO" ] && [ -e "$DATA_DIR" ]; then
    if [ "$NO_BACKUP" = 1 ]; then
      say "  no backup exported (--no-backup)."
    else
      say "  no backup chosen: add --backup-to DIR (silene backup create first) or --no-backup."
    fi
  fi
  if [ -n "$BACKUP_TO" ]; then
    say "  the backup holds no secret: source credentials are entered again after a restore."
  fi
  say ""
  if [ "$DRY_RUN" = 1 ]; then
    say "Dry run: nothing was changed."
    exit 0
  fi
  if [ "$ASSUME_YES" = 0 ]; then
    [ -t 0 ] || die "no terminal to confirm; rerun with --yes to accept the changes above"
    read -r -p "Proceed? [y/N] " answer
    case "$answer" in
      y | Y | yes | YES | o | O | oui) ;;
      *) die "cancelled; nothing was changed" ;;
    esac
  fi
  if [ -n "$BACKUP_TO" ]; then export_backup; fi

  if have_systemd && systemctl cat "$UNIT" >/dev/null 2>&1; then
    systemctl disable --now "$UNIT" || true
  fi
  rm -f -- "$UNIT_PATH"
  rm -rf -- "$UNIT_PATH.d"
  if have_systemd; then
    systemctl daemon-reload
    systemctl reset-failed "$UNIT" 2>/dev/null || true
  fi
  rm -rf -- "$PREFIX"
  if [ "$PURGE" = 1 ]; then
    rm -rf -- "$DATA_DIR" "$CONF_DIR"
    if getent passwd "$SERVICE_USER" >/dev/null; then userdel "$SERVICE_USER"; fi
    if getent group "$SERVICE_USER" >/dev/null; then groupdel "$SERVICE_USER"; fi
    say "Silene removed, data deleted."
  else
    say "Silene removed. Data kept in $DATA_DIR, settings in $CONF_DIR."
  fi
}

main "$@"
