#!/usr/bin/env bash
# Silene server installer (Linux server archive, lot L7-a).
#
# Decision D-6, I-12, INS-03, INS-08, INS-10, TST-23. Run it as root
# from the extracted archive:
#
#   sudo ./install.sh              install, or upgrade an existing install
#   sudo ./install.sh --enable     ... and enable and start the service
#   sudo ./install.sh --rollback   back to the previous version
#
# It shows the list of changes and asks before making any (--yes skips
# the question). It never uses the network: the archive holds the
# runtime and every dependency.
#
# Layout:
#   /opt/silene/<version>/        one read-only tree per version
#   /opt/silene/current           symlink to the version in service
#   /opt/silene/previous          symlink to the version before it
#   /var/lib/silene/              data (SILENE_HOME), kept by upgrades
#   /var/lib/silene/backups/      pre-upgrade copies (pre-upgrade-*)
#   /etc/silene/silene.env        service settings, kept by upgrades
#   /etc/systemd/system/silene.service
#
# Upgrade, two paths (I-12):
#  - service running under systemd, and the new version has
#    `silene update apply` (L7-b): the archive is copied beside the
#    installed one and `update apply` takes over as root: stop, backup
#    and migration as the silene user, switch of `current`, start, check
#    of /v1/livez, and by itself the restore and switch back when the new
#    version does not answer. Its JSON report is kept in
#    /var/lib/silene/backups/upgrade-*.json for --rollback.
#  - otherwise (service stopped, no systemd, older archive): stop if
#    needed, copy the data aside (pre-upgrade-*), switch `current`, run
#    `silene selfcheck` and `silene migrate` as the silene user; on
#    failure, put the copy back and switch back.
# `--rollback` points `current` back at `previous` and puts back the
# data of before the most recent upgrade between them (the backup of
# `update apply`, or the copy), and leaves the publication suspended at
# the next start (decision I-19).
set -euo pipefail
shopt -s inherit_errexit nullglob dotglob
umask 022
export LC_ALL=C

PREFIX=/opt/silene
DATA_DIR=/var/lib/silene
CONF_DIR=/etc/silene
ENV_FILE=$CONF_DIR/silene.env
UNIT=silene.service
UNIT_PATH=/etc/systemd/system/$UNIT
SERVICE_USER=silene
KEY_FILE=$DATA_DIR/data/bootstrap_admin.key
BACKUP_DIR=$DATA_DIR/backups
KEEP_BACKUPS=7
SYS_PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

ASSUME_YES=0
ENABLE=0
DRY_RUN=0
ACTION=auto

PLAN=()
NOTES=()

say() { printf '%s\n' "$*"; }
warn() { printf 'warning: %s\n' "$*" >&2; }
die() {
  printf 'install.sh: %s\n' "$*" >&2
  exit 1
}

usage() {
  cat <<'EOF'
Usage: sudo ./install.sh [--yes] [--enable] [--upgrade | --rollback] [--dry-run]

  (no option)  Install Silene, or upgrade the installed version.
  --upgrade    Same, but fail if Silene is not installed yet.
  --rollback   Switch back to the previous version, with the data of
               before the upgrade when that upgrade copied or migrated it.
  --enable     Enable the service at boot and start it now.
  --yes        Do not ask for confirmation (unattended install).
  --dry-run    Show what would be done and exit; nothing is changed.
  -h, --help   This help.

The installer works offline and never downloads anything.
EOF
}

# --- helpers -----------------------------------------------------------

kv() {  # file key -> last value of key=value in file, without sourcing it
  local line value=""
  if [ -r "$1" ]; then
    while IFS= read -r line || [ -n "$line" ]; do
      case "$line" in "$2="*) value=${line#*=} ;; esac
    done <"$1"
  fi
  printf '%s\n' "$value"
}

buildinfo() { kv "$SRC/BUILDINFO" "$1"; }

have_systemd() { [ -d /run/systemd/system ] && command -v systemctl >/dev/null 2>&1; }

service_active() { have_systemd && systemctl is-active --quiet "$UNIT"; }

version_of() {  # symlink -> version it points to, or empty
  if [ -L "$1" ]; then basename "$(readlink "$1")"; fi
}

nologin_shell() {
  local s
  for s in /usr/sbin/nologin /sbin/nologin /usr/bin/false /bin/false; do
    if [ -x "$s" ]; then
      printf '%s\n' "$s"
      return
    fi
  done
  die "no nologin shell found"
}

as_silene() {  # run a command as the service user, clean environment
  local runner
  if command -v runuser >/dev/null 2>&1; then
    runner=(runuser -u "$SERVICE_USER" --)
  elif command -v setpriv >/dev/null 2>&1; then
    runner=(setpriv "--reuid=$SERVICE_USER" "--regid=$SERVICE_USER" --init-groups --)
  else
    die "neither runuser nor setpriv is available"
  fi
  (cd "$DATA_DIR" && "${runner[@]}" env -i "PATH=$SYS_PATH" LANG=C.UTF-8 "$@")
}

silene_cli() { as_silene "$PREFIX/current/bin/silene" "$@"; }

env_value() {  # key default -> value in the env file, or the default
  local v
  v=$(kv "$ENV_FILE" "$1")
  printf '%s\n' "${v:-$2}"
}

switch_link() {  # name target: atomic symlink replacement in $PREFIX
  ln -sfn "$2" "$PREFIX/.$1.new"
  mv -fT "$PREFIX/.$1.new" "$PREFIX/$1"
}

entries() {  # dir -> names of its entries (pre-upgrade copies skip backups and the lock)
  local path name
  for path in "$1"/*; do
    name=${path##*/}
    case "$name" in backups | silene.lock) continue ;; esac
    printf '%s\n' "$name"
  done
}

data_entries() { entries "$DATA_DIR"; }

needed_kib() {
  local total=0 kib name
  while IFS= read -r name; do
    read -r kib _ < <(du -sk "$DATA_DIR/$name")
    total=$((total + kib))
  done < <(data_entries)
  printf '%s\n' "$total"
}

free_kib() {
  local avail
  read -r _ _ _ avail _ < <(df -Pk "$DATA_DIR" | tail -n 1)
  printf '%s\n' "$avail"
}

confirm() {
  say ""
  say "Silene $VERSION ($ARCH) — planned changes:"
  local step
  for step in "${PLAN[@]}"; do say "  - $step"; done
  for step in "${NOTES[@]}"; do say "  note: $step"; done
  say ""
  if [ "$DRY_RUN" = 1 ]; then
    say "Dry run: nothing was changed."
    exit 0
  fi
  if [ "$ASSUME_YES" = 1 ]; then return; fi
  if [ ! -t 0 ]; then die "no terminal to confirm; rerun with --yes to accept the changes above"; fi
  local answer
  read -r -p "Proceed? [y/N] " answer
  case "$answer" in
    y | Y | yes | YES | o | O | oui) ;;
    *) die "cancelled; nothing was changed" ;;
  esac
}

# --- pre-upgrade copy of the offline path (I-12) --------------------------
# A plain copy of SILENE_HOME taken with the service stopped, so that it
# works with any version on both sides; the assisted path uses the
# `.silene-backup` of `silene update migrate` (L7-b) instead.

snapshot_data() {  # name -> path of the copy
  local dest=$BACKUP_DIR/$1 entry
  as_silene mkdir -p -m 0700 "$BACKUP_DIR" "$dest"
  while IFS= read -r entry; do
    as_silene cp -a "$DATA_DIR/$entry" "$dest/"
  done < <(data_entries)
  printf '%s\n' "$dest"
}

restore_data() {  # copy path, aside name: put a copy back, keep the current data aside
  local src=$1 aside=$BACKUP_DIR/$2 entry
  as_silene mkdir -p -m 0700 "$aside"
  while IFS= read -r entry; do
    as_silene mv "$DATA_DIR/$entry" "$aside/"
  done < <(data_entries)
  while IFS= read -r entry; do
    as_silene cp -a "$src/$entry" "$DATA_DIR/"
  done < <(entries "$src")
}

latest() {  # glob words -> the last match in sort order, or empty
  local match="" path
  for path in "$@"; do match=$path; done
  printf '%s\n' "$match"
}

prune_backups() {
  local copies=("$BACKUP_DIR"/pre-upgrade-*) i
  # Globs expand in C sort order and the names start with a UTC timestamp.
  # As the service user, who owns them: a root `rm -rf` in a directory
  # that user can write would follow whatever it put there.
  for ((i = 0; i < ${#copies[@]} - KEEP_BACKUPS; i++)); do
    as_silene rm -rf -- "${copies[$i]}"
  done
}

# --- assisted update (L7-b) ---------------------------------------------

# The `update apply` contract this installer speaks: `silene update
# capabilities --json` must announce it (contract "silene-update",
# version 3: `--unit-file`/`--unit-path`, `mark-restored`, a restore that
# suspends the publication in its own journalled switch, decision I-33).
# Asking the CLI itself, rather than looking for a function
# name in its source, works whatever the build ships (bytecode only, a
# renamed module) and refuses a contract this script does not know. An
# archive without the command (L7-a) exits non-zero: the offline path.
UPDATE_CONTRACT_VERSION=3

has_update_apply() {  # version dir [command...] -> it speaks our contract (and has those commands)
  local caps
  # Reads no data: run as root in a clean environment, offline.
  caps=$(cd / && env -i "PATH=$SYS_PATH" LANG=C.UTF-8 "$1/bin/silene" update capabilities --json 2>/dev/null) \
    || return 1
  printf '%s\n' "$caps" | "$1/python/bin/python3" -I -c '
import json, sys
try:
    caps = json.loads(sys.stdin.read())
except ValueError:
    sys.exit(1)
ok = (
    isinstance(caps, dict)
    and caps.get("contract") == "silene-update"
    and caps.get("version") == int(sys.argv[1])
    and isinstance(caps.get("commands"), dict)
    and all(name in caps["commands"] for name in ["apply", *sys.argv[2:]])
)
sys.exit(0 if ok else 1)
' "$UPDATE_CONTRACT_VERSION" "${@:2}"
}

livez_url() {
  # A wildcard listener is probed over the loopback; any other address
  # as is, an IPv6 literal in brackets. Off the loopback, `update apply`
  # names the declared public host in `Host` (the loopback exception,
  # I-17, does not cover it).
  local host port
  host=$(env_value SILENE_LISTEN_HOST 127.0.0.1)
  port=$(env_value SILENE_LISTEN_PORT 8000)
  case "$host" in
    0.0.0.0 | "") host=127.0.0.1 ;;
    :: | "[::]") host="[::1]" ;;
    \[*) ;;
    *:*) host="[$host]" ;;
  esac
  printf 'http://%s:%s/v1/livez\n' "$host" "$port"
}

save_report() {  # json name -> path of the report, written as the silene user
  local path=$BACKUP_DIR/$2
  as_silene mkdir -p -m 0700 "$BACKUP_DIR"
  # shellcheck disable=SC2016 # $1 expands in the inner shell
  printf '%s\n' "$1" | as_silene sh -c 'umask 077; cat >"$1"' sh "$path"
  printf '%s\n' "$path"
}

report_backup() {  # report path -> the "backup" it names, or empty
  "$PREFIX/current/python/bin/python3" -I -c '
import json, sys
try:
    data = json.load(open(sys.argv[1], encoding="utf-8"))
except (OSError, ValueError):
    data = {}
backup = data.get("backup") if isinstance(data, dict) else None
print(backup if isinstance(backup, str) else "")
' "$1"
}

report_status() {  # python, report text -> the "status" of its last JSON line, or empty
  printf '%s\n' "$2" | "$1" -I -c '
import json, sys
lines = [line for line in sys.stdin.read().splitlines() if line.strip()]
try:
    data = json.loads(lines[-1]) if lines else {}
except ValueError:
    data = {}
status = data.get("status") if isinstance(data, dict) else None
print(status if isinstance(status, str) else "")
'
}

apply_failure() {  # exit code, status -> nothing when upgraded, else why (for die)
  # The exit code and the report must agree (contract "silene-update"):
  # a Python that died (exit 1 with a traceback, 137 when killed) says
  # nothing about the data, and is never read as "restored".
  case "$1:$2" in
    0:updated) ;;
    1:migration_failed)
      printf '%s\n' "the migration to $VERSION failed; the data was restored and $CURRENT is in service"
      ;;
    2:rolled_back)
      printf '%s\n' "$VERSION did not start or did not answer on $3; the data was restored and $CURRENT is back in service"
      ;;
    3:*)
      printf '%s\n' "the upgrade failed and the automatic rollback too: the service is stopped or unhealthy; check 'systemctl status $UNIT' and $PREFIX/current"
      ;;
    4:failed | 4:refused)
      printf '%s\n' "'silene update apply' refused the upgrade; nothing was changed"
      ;;
    *)
      printf '%s\n' "'silene update apply' ended with exit code $1 and status '${2:-none}': the state of the service and the data is unknown; check 'systemctl status $UNIT', $PREFIX/current and $BACKUP_DIR"
      ;;
  esac
}

# --- steps --------------------------------------------------------------

verify_payload() {
  (cd "$SRC" && sha256sum --quiet --strict -c MANIFEST.sha256) \
    || die "the archive content does not match MANIFEST.sha256; extract it again"
}

ensure_account() {
  if ! getent group "$SERVICE_USER" >/dev/null; then
    groupadd --system "$SERVICE_USER"
  fi
  if ! getent passwd "$SERVICE_USER" >/dev/null; then
    useradd --system --gid "$SERVICE_USER" --home-dir "$DATA_DIR" --no-create-home \
      --shell "$(nologin_shell)" --comment "Silene service" "$SERVICE_USER"
  fi
}

ensure_dirs() {
  install -d -m 0755 -o root -g root "$PREFIX"
  install -d -m 0750 -o "$SERVICE_USER" -g "$SERVICE_USER" "$DATA_DIR"
  install -d -m 0750 -o root -g "$SERVICE_USER" "$CONF_DIR"
  if [ ! -e "$ENV_FILE" ]; then
    install -m 0640 -o root -g "$SERVICE_USER" "$SRC/share/silene.env" "$ENV_FILE"
  fi
}

copy_payload() {
  local dest=$PREFIX/$VERSION tmp=$PREFIX/.$VERSION.partial
  rm -rf -- "$tmp"
  cp -a "$SRC" "$tmp"
  chown -R root:root "$tmp"
  chmod -R go-w "$tmp"
  rm -rf -- "$dest"
  mv -T "$tmp" "$dest"
}

ensure_key() {
  # The service runs with SILENE_ENV=production, which needs a bootstrap
  # admin key: write a random one, 0600, as the silene user. It is never
  # printed.
  if [ -n "$(env_value SILENE_BOOTSTRAP_ADMIN_KEY "")" ] || [ -e "$KEY_FILE" ]; then return; fi
  as_silene mkdir -p -m 0700 "$DATA_DIR/data"
  as_silene "$PREFIX/current/python/bin/python3" -I -c '
import os, secrets, sys
fd = os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
os.write(fd, (secrets.token_urlsafe(32) + "\n").encode())
os.close(fd)
' "$KEY_FILE"
}

install_unit() {  # the unit of the current version
  if ! command -v systemctl >/dev/null 2>&1; then return; fi
  install -D -m 0644 -o root -g root "$PREFIX/current/systemd/$UNIT" "$UNIT_PATH"
  if have_systemd; then systemctl daemon-reload; fi
}

relabel() {
  if command -v selinuxenabled >/dev/null 2>&1 && selinuxenabled \
    && command -v restorecon >/dev/null 2>&1; then
    restorecon -R "$PREFIX" "$DATA_DIR" "$CONF_DIR"
    if [ -e "$UNIT_PATH" ]; then restorecon "$UNIT_PATH"; fi
  fi
}

check_and_migrate() {  # fresh|upgrade
  silene_cli selfcheck || return 1
  if [ "$1" = fresh ]; then
    silene_cli init >/dev/null || return 1
  fi
  silene_cli migrate >/dev/null || return 1
}

start_service() {
  if [ "$ENABLE" = 1 ]; then
    systemctl enable --now "$UNIT"
  elif [ "$WAS_ACTIVE" = 1 ]; then
    systemctl start "$UNIT"
  fi
}

# --- flows --------------------------------------------------------------

plan_common() {
  if ! getent passwd "$SERVICE_USER" >/dev/null; then
    PLAN+=("create the system user and group '$SERVICE_USER' (no login shell, home $DATA_DIR)")
  fi
  [ -d "$PREFIX" ] || PLAN+=("create $PREFIX (root, 0755)")
  [ -d "$DATA_DIR" ] || PLAN+=("create $DATA_DIR (silene, 0750): configuration, keys and data")
  [ -e "$ENV_FILE" ] || PLAN+=("create $ENV_FILE (root:silene, 0640): service settings, listen 127.0.0.1:8000")
  if [ -z "$(env_value SILENE_BOOTSTRAP_ADMIN_KEY "")" ] && [ ! -e "$KEY_FILE" ]; then
    PLAN+=("generate the admin key in $KEY_FILE (silene, 0600; never printed)")
  fi
  if command -v systemctl >/dev/null 2>&1; then
    PLAN+=("install the systemd unit $UNIT_PATH (replaced on each upgrade)")
  else
    NOTES+=("systemctl not found: no unit is installed; start Silene with your process manager")
  fi
  if command -v selinuxenabled >/dev/null 2>&1 && selinuxenabled; then
    PLAN+=("restore the default SELinux labels of $PREFIX, $DATA_DIR and $CONF_DIR (restorecon)")
  fi
}

plan_service() {
  if [ "$ENABLE" = 1 ]; then
    have_systemd || die "--enable needs a running systemd"
    PLAN+=("enable $UNIT at boot and start it now")
  elif [ "$WAS_ACTIVE" = 1 ]; then
    PLAN+=("start $UNIT again")
  elif have_systemd; then
    NOTES+=("the service is not started; start it with: sudo systemctl enable --now $UNIT")
  else
    NOTES+=("systemd is not running here: nothing is started (the end of the output says how)")
  fi
}

do_install() {
  plan_common
  PLAN+=("copy this archive to $PREFIX/$VERSION (root, read-only) and point $PREFIX/current to it")
  PLAN+=("run 'silene selfcheck', 'silene init' and 'silene migrate' as $SERVICE_USER")
  if [ -n "$(ls -A "$DATA_DIR" 2>/dev/null)" ]; then
    NOTES+=("$DATA_DIR already holds data: it is kept and reused")
  fi
  plan_service
  confirm

  verify_payload
  ensure_account
  ensure_dirs
  copy_payload
  switch_link current "$VERSION"
  ensure_key
  install_unit
  relabel
  check_and_migrate fresh || die "the post-install checks failed; see the messages above"
  start_service
  finish "installed"
}

do_upgrade() {
  if [ "$(printf '%s\n%s\n' "$CURRENT" "$VERSION" | sort -V | tail -n 1)" = "$CURRENT" ]; then
    NOTES+=("$VERSION is older than the installed $CURRENT: a newer schema may refuse to open")
  fi
  # Nothing from the archive runs before its content is checked: the
  # contract probe below executes its `silene`, as root.
  verify_payload
  if [ "$WAS_ACTIVE" = 1 ] && has_update_apply "$SRC"; then
    do_assisted_upgrade
  else
    do_offline_upgrade
  fi
}

do_assisted_upgrade() {
  local stamp report="" rc=0 url path why
  stamp=$(date -u +%Y%m%dT%H%M%SZ)
  url=$(livez_url)
  plan_common
  PLAN+=("copy this archive to $PREFIX/$VERSION, beside $CURRENT")
  PLAN+=("hand over to its 'silene update apply': stop $UNIT, back up then migrate the data as $SERVICE_USER, install the unit of $VERSION in $UNIT_PATH, point $PREFIX/current to $VERSION, start $UNIT and wait for $url")
  PLAN+=("if $VERSION does not answer: 'update apply' restores the backup, puts the unit of $CURRENT back and $CURRENT back in service")
  PLAN+=("on success, point $PREFIX/previous to $CURRENT and keep the report in $BACKUP_DIR/upgrade-$stamp-$CURRENT-to-$VERSION.json")
  if [ "$ENABLE" = 1 ]; then PLAN+=("enable $UNIT at boot"); fi
  confirm

  verify_payload
  ensure_account
  ensure_dirs
  copy_payload
  ensure_key
  relabel
  # The unit stays the one of $CURRENT until the migration succeeded:
  # `update apply` installs the new one then, and puts this one back on
  # a rollback, before $CURRENT starts again.
  report=$(cd / && env -i "PATH=$SYS_PATH" LANG=C.UTF-8 "$PREFIX/$VERSION/bin/silene" update apply \
    --install-root "$PREFIX" --new "$VERSION" --home "$DATA_DIR" --service "$UNIT" \
    --user "$SERVICE_USER" --group "$SERVICE_USER" --health-url "$url" \
    --unit-file "$PREFIX/$VERSION/systemd/$UNIT" --unit-path "$UNIT_PATH") || rc=$?
  path=$(save_report "$report" "upgrade-$stamp-$CURRENT-to-$VERSION.json")
  why=$(apply_failure "$rc" "$(report_status "$PREFIX/$VERSION/python/bin/python3" "$report")" "$url")
  if [ -n "$why" ]; then die "$why (report: $path)"; fi
  relabel
  switch_link previous "$CURRENT"
  if [ "$ENABLE" = 1 ]; then systemctl enable "$UNIT"; fi
  finish "upgraded from $CURRENT (assisted update)"
}

do_offline_upgrade() {
  local need free stamp name copy="" old_previous
  old_previous=$(version_of "$PREFIX/previous")
  stamp=$(date -u +%Y%m%dT%H%M%SZ)
  name=pre-upgrade-$stamp-$CURRENT-to-$VERSION
  plan_common
  if [ "$WAS_ACTIVE" = 1 ]; then PLAN+=("stop $UNIT"); fi
  if [ -n "$(data_entries)" ]; then
    need=$(needed_kib)
    free=$(free_kib)
    if [ "$free" -le $((need + need / 10 + 1024)) ]; then
      die "not enough space in $DATA_DIR for the pre-upgrade copy: ${need} KiB needed, ${free} KiB free"
    fi
    PLAN+=("copy the data to $BACKUP_DIR/$name (${need} KiB; the $KEEP_BACKUPS most recent copies are kept)")
  fi
  PLAN+=("copy this archive to $PREFIX/$VERSION and point $PREFIX/current to it ($PREFIX/previous -> $CURRENT)")
  PLAN+=("run 'silene selfcheck' and 'silene migrate' as $SERVICE_USER; on failure, put the data copy back and switch back to $CURRENT")
  plan_service
  confirm

  verify_payload
  ensure_account
  ensure_dirs
  if [ "$WAS_ACTIVE" = 1 ]; then systemctl stop "$UNIT"; fi
  if [ -n "$(data_entries)" ]; then copy=$(snapshot_data "$name"); fi
  copy_payload
  switch_link previous "$CURRENT"
  switch_link current "$VERSION"
  ensure_key
  install_unit
  relabel
  if ! check_and_migrate upgrade; then
    warn "the upgrade checks failed: switching back to $CURRENT"
    if [ -n "$copy" ]; then restore_data "$copy" "failed-upgrade-$stamp-$CURRENT-to-$VERSION"; fi
    switch_link current "$CURRENT"
    if [ -n "$old_previous" ]; then switch_link previous "$old_previous"; else rm -f "$PREFIX/previous"; fi
    install_unit
    if [ "$WAS_ACTIVE" = 1 ]; then systemctl start "$UNIT"; fi
    die "upgrade to $VERSION failed; $CURRENT is current again and the data is restored (the failed state is in $BACKUP_DIR/failed-upgrade-$stamp-$CURRENT-to-$VERSION)"
  fi
  prune_backups
  start_service
  finish "upgraded from $CURRENT"
}

do_same() {
  plan_common
  NOTES+=("$VERSION is already installed and current: its files are left as they are")
  if [ "$WAS_ACTIVE" = 0 ]; then
    PLAN+=("run 'silene selfcheck' and 'silene migrate' as $SERVICE_USER")
  fi
  plan_service
  confirm

  ensure_account
  ensure_dirs
  ensure_key
  install_unit
  relabel
  if [ "$WAS_ACTIVE" = 0 ]; then
    check_and_migrate upgrade || die "the checks failed; see the messages above"
  fi
  if [ "$ENABLE" = 1 ]; then systemctl enable --now "$UNIT"; fi
  finish "already installed"
}

stamp_of() {  # backups entry -> its UTC timestamp (names start with <kind>-<stamp>-)
  local name=${1##*/}
  name=${name#pre-upgrade-}
  name=${name#upgrade-}
  printf '%s\n' "${name%%-*}"
}

pick_rollback() {  # previous current -> sets RB_KIND (backup|copy|none) and RB_PATH
  # The most recent upgrade from $1 to $2 decides alone what goes back:
  # its report (assisted path) or its pre-upgrade copy (offline path),
  # whichever is newer. A newer report without a backup (nothing was
  # migrated) restores nothing: an older copy predates the data in
  # service and putting it back would lose what came after.
  local copy report
  copy=$(latest "$BACKUP_DIR/pre-upgrade-"*"-$1-to-$2")
  report=$(latest "$BACKUP_DIR/upgrade-"*"-$1-to-$2.json")
  if [ -n "$copy" ] && [ -n "$report" ]; then
    if [[ "$(stamp_of "$report")" > "$(stamp_of "$copy")" ]]; then copy=""; else report=""; fi
  fi
  RB_KIND=none
  RB_PATH=""
  if [ -n "$report" ]; then
    RB_PATH=$(report_backup "$report")
    if [ -n "$RB_PATH" ]; then RB_KIND=backup; fi
  elif [ -n "$copy" ]; then
    RB_KIND=copy
    RB_PATH=$copy
  fi
}

mark_restored() {  # version, copy: a suspended configuration revision (I-19, I-33)
  as_silene "$PREFIX/$1/bin/silene" update mark-restored --archive "${2##*/}" \
    --created-at "$(stamp_of "$2")" --json >/dev/null
}

do_rollback() {
  local previous stamp mark=0
  previous=$(version_of "$PREFIX/previous")
  [ -n "$CURRENT" ] || die "Silene is not installed"
  if [ -z "$previous" ] || [ ! -d "$PREFIX/$previous" ]; then
    die "no previous version to go back to"
  fi
  stamp=$(date -u +%Y%m%dT%H%M%SZ)
  pick_rollback "$previous" "$CURRENT"
  VERSION=$previous
  if [ "$WAS_ACTIVE" = 1 ]; then PLAN+=("stop $UNIT"); fi
  case "$RB_KIND" in
    backup)
      PLAN+=("restore the backup taken before the upgrade ($RB_PATH) with 'silene update restore' of $CURRENT, as $SERVICE_USER")
      NOTES+=("changes made since the upgrade (configuration, keys, imports) are lost; that backup is kept")
      NOTES+=("a restored backup leaves the publication suspended: check it, then resume it from the console (decisions I-19, I-33)")
      ;;
    copy)
      PLAN+=("put back the data copied before the upgrade ($RB_PATH); the current data is moved to $BACKUP_DIR/rolled-back-$stamp-$CURRENT")
      NOTES+=("changes made since the upgrade (configuration, keys, imports) are in that rolled-back copy, not in service")
      if has_update_apply "$PREFIX/$previous" mark-restored; then
        mark=1
        PLAN+=("leave the publication suspended ('silene update mark-restored' of $previous, as $SERVICE_USER; decisions I-19, I-33)")
      else
        NOTES+=("$previous cannot record a restore: the publication is NOT suspended; check it before the service serves (decision I-19)")
      fi
      ;;
    *)
      NOTES+=("nothing to put back from the upgrade $previous -> $CURRENT (no copy, or it migrated nothing): the data is left as it is")
      ;;
  esac
  PLAN+=("point $PREFIX/current to $previous ($PREFIX/previous -> $CURRENT)")
  PLAN+=("run 'silene selfcheck' as $SERVICE_USER")
  plan_service
  confirm

  if [ "$WAS_ACTIVE" = 1 ]; then systemctl stop "$UNIT"; fi
  if [ "$RB_KIND" = backup ]; then
    silene_cli update restore --backup "$RB_PATH" >/dev/null \
      || die "'silene update restore' failed; $CURRENT is still current and the service is stopped"
  elif [ "$RB_KIND" = copy ]; then
    restore_data "$RB_PATH" "rolled-back-$stamp-$CURRENT"
    # After the copy is in place: restore_data moves the data directory,
    # a revision written before would go with it.
    if [ "$mark" = 1 ]; then
      mark_restored "$previous" "$RB_PATH" \
        || die "the data copied before the upgrade is back, but the restore could not be recorded: the service is stopped and $CURRENT is still current. Fix the cause, then run --rollback again or suspend the publication by hand (decision I-19)"
    fi
  fi
  switch_link current "$previous"
  switch_link previous "$CURRENT"
  install_unit
  silene_cli selfcheck || die "selfcheck failed after the rollback; see the messages above"
  start_service
  finish "rolled back from $CURRENT"
}

finish() {
  local host port
  host=$(env_value SILENE_LISTEN_HOST 127.0.0.1)
  port=$(env_value SILENE_LISTEN_PORT 8000)
  say ""
  say "Silene $VERSION: $1."
  say ""
  if service_active; then
    say "The service is running:  systemctl status $UNIT"
  elif have_systemd; then
    say "Start the service:       sudo systemctl enable --now $UNIT"
  else
    say "Start Silene (no systemd here):"
    say "  sudo -u $SERVICE_USER $PREFIX/current/bin/silene run --host $host --port $port"
  fi
  if [ "$1" != installed ]; then return; fi
  say ""
  say "First sign-in:"
  say "  1. Open http://$host:$port/admin/login on this server"
  say "     (from your computer: ssh -L $port:$host:$port <this server>, then the same URL)."
  if [ -n "$(env_value SILENE_BOOTSTRAP_ADMIN_KEY "")" ]; then
    say "  2. Sign in with the admin key set in $ENV_FILE (SILENE_BOOTSTRAP_ADMIN_KEY)."
  else
    say "  2. Sign in with the admin key:  sudo cat $KEY_FILE"
  fi
  say "  3. Follow the setup wizard. The API stays private until you publish."
  say "Publishing on a public name (HTTPS through Caddy or nginx): see INSTALL.md."
}

main() {
  while [ $# -gt 0 ]; do
    case "$1" in
      --yes | -y) ASSUME_YES=1 ;;
      --enable) ENABLE=1 ;;
      --upgrade) ACTION=upgrade ;;
      --rollback) ACTION=rollback ;;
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

  SRC=$(cd "$(dirname "$(readlink -f "$0")")" && pwd -P)
  [ -f "$SRC/BUILDINFO" ] || die "BUILDINFO not found next to install.sh"
  VERSION=$(buildinfo SILENE_VERSION)
  ARCH=$(buildinfo SILENE_ARCH)
  [[ "$VERSION" =~ ^[0-9A-Za-z][0-9A-Za-z._+-]*$ ]] || die "invalid version in BUILDINFO: '$VERSION'"
  [ "$ARCH" = "$(uname -m)" ] || die "this archive is for $ARCH, this machine is $(uname -m)"
  [ "$(uname -s)" = Linux ] || die "Linux only"
  if [ "$DRY_RUN" = 0 ] && [ "$(id -u)" != 0 ]; then
    die "run as root (sudo ./install.sh); --dry-run shows the plan without root"
  fi

  CURRENT=$(version_of "$PREFIX/current")
  WAS_ACTIVE=0
  if service_active; then WAS_ACTIVE=1; fi

  case "$ACTION" in
    rollback) do_rollback ;;
    upgrade)
      [ -n "$CURRENT" ] || die "--upgrade: Silene is not installed (no $PREFIX/current)"
      if [ "$CURRENT" = "$VERSION" ]; then do_same; else do_upgrade; fi
      ;;
    auto)
      if [ -z "$CURRENT" ]; then
        do_install
      elif [ "$CURRENT" = "$VERSION" ]; then
        do_same
      else
        do_upgrade
      fi
      ;;
  esac
}

# Sourced (tests), only the functions are defined.
if [ "${BASH_SOURCE[0]}" = "$0" ]; then main "$@"; fi
