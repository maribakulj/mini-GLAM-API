#!/usr/bin/env bash
# Silene server uninstaller (Linux server archive, lot L7-a, INS-09).
#
#   sudo /opt/silene/current/uninstall.sh            remove the program, keep the data
#   sudo /opt/silene/current/uninstall.sh --purge    also delete the data and the account
#
# Shows the list of changes and asks before making any (--yes skips the
# question). Without --purge, /var/lib/silene (configuration, admin and
# API keys, mirror, backups), /etc/silene and the silene account stay:
# installing the archive again picks them up as they were.
set -euo pipefail
export LC_ALL=C

PREFIX=/opt/silene
DATA_DIR=/var/lib/silene
CONF_DIR=/etc/silene
UNIT=silene.service
UNIT_PATH=/etc/systemd/system/$UNIT
SERVICE_USER=silene

ASSUME_YES=0
PURGE=0
DRY_RUN=0
PLAN=()

say() { printf '%s\n' "$*"; }
die() {
  printf 'uninstall.sh: %s\n' "$*" >&2
  exit 1
}

usage() {
  cat <<'EOF'
Usage: sudo uninstall.sh [--yes] [--purge] [--dry-run]

  (no option)  Stop and remove the service and the program in /opt/silene.
               The data in /var/lib/silene, the settings in /etc/silene and
               the silene account are kept.
  --purge      Also delete /var/lib/silene, /etc/silene and the account:
               admin and API keys, configuration, mirror and backups are
               lost for good.
  --yes        Do not ask for confirmation.
  --dry-run    Show what would be done and exit.
EOF
}

have_systemd() { [ -d /run/systemd/system ] && command -v systemctl >/dev/null 2>&1; }

main() {
  while [ $# -gt 0 ]; do
    case "$1" in
      --yes | -y) ASSUME_YES=1 ;;
      --purge) PURGE=1 ;;
      --dry-run) DRY_RUN=1 ;;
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
  if [ ${#PLAN[@]} -eq 0 ]; then
    say "Nothing to remove: Silene is not installed."
    exit 0
  fi

  say "Silene uninstall — planned changes:"
  local step answer
  for step in "${PLAN[@]}"; do say "  - $step"; done
  if [ "$PURGE" = 0 ]; then
    say "  kept: $DATA_DIR, $CONF_DIR and the '$SERVICE_USER' account (reinstalling reuses them;"
    say "        --purge deletes them). Published API keys stop working while Silene is removed."
  else
    say "  To keep a copy first:  sudo tar -C / -czf silene-data.tar.gz ${DATA_DIR#/} ${CONF_DIR#/}"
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
