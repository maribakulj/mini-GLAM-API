#!/usr/bin/env bash
# Install, upgrade, rollback and uninstall under a real systemd (L7-a).
#
#   test-systemd.sh <archive A> <archive B>
#
# A and B are two builds of the same architecture with different version
# labels (build.sh --version). Runs as root on a disposable machine where
# systemd is PID 1 (the GitHub Ubuntu runner in the server-archive
# workflow), port 8000 free, curl installed.
#
#  1. install A with --enable: unit enabled and active, process run by
#     silene, hardening in place, /v1/livez answers;
#  2. upgrade to B with the service running (assisted update when B has
#     `silene update apply`, offline path otherwise): the data survives;
#  3. --rollback: A again, with the data of before the upgrade when the
#     upgrade copied or migrated it;
#  4. upgrade to B with the service stopped (offline path), then
#     --rollback: the pre-upgrade copy comes back;
#  5. uninstall keeps the data, a reinstall reuses it, --purge removes it.
set -euo pipefail

archive_a=$(readlink -f "$1")
archive_b=$(readlink -f "$2")
work=$(mktemp -d)
base=http://127.0.0.1:8000
trap 'rm -rf "$work"' EXIT

step() { printf '\n== %s\n' "$*"; }
fail() {
  printf 'FAIL: %s\n' "$*" >&2
  systemctl status silene --no-pager >&2 || true
  journalctl -u silene --no-pager -n 80 >&2 || true
  exit 1
}

[ "$(id -u)" = 0 ] || fail "run as root"
[ -d /run/systemd/system ] || fail "systemd is not running"

mkdir "$work/a" "$work/b"
tar -xzf "$archive_a" -C "$work/a"
tar -xzf "$archive_b" -C "$work/b"
src_a=$(echo "$work"/a/silene-server-*)
src_b=$(echo "$work"/b/silene-server-*)
version_a=$(sed -n 's/^SILENE_VERSION=//p' "$src_a/BUILDINFO")
version_b=$(sed -n 's/^SILENE_VERSION=//p' "$src_b/BUILDINFO")
[ "$version_a" != "$version_b" ] || fail "A and B have the same version label"

wait_livez() {
  local _
  for _ in $(seq 1 60); do
    if curl -fsS --max-time 2 "$base/v1/livez" >/dev/null 2>&1; then return 0; fi
    sleep 1
  done
  fail "/v1/livez did not answer"
}

expect_state() {  # version active|inactive
  [ "$(readlink /opt/silene/current)" = "$1" ] || fail "current is $(readlink /opt/silene/current), not $1"
  [ "$(systemctl is-active silene || true)" = "$2" ] || fail "the service is not $2"
  if [ "$2" = active ]; then wait_livez; fi
}

admin() {  # method path [json]
  curl -fsS --max-time 10 -X "$1" -H "x-api-key: $(cat /var/lib/silene/data/bootstrap_admin.key)" \
    -H 'content-type: application/json' ${3:+--data "$3"} "$base$2"
}

has_key() { admin GET "/admin/v1/keys/$1" >/dev/null 2>&1; }

step "1. install $version_a --enable"
"$src_a/install.sh" --yes --enable
expect_state "$version_a" active
[ "$(systemctl is-enabled silene)" = enabled ] || fail "the unit is not enabled"
pid=$(systemctl show -p MainPID --value silene)
[ "$(stat -c %U "/proc/$pid")" = silene ] || fail "the service does not run as silene"
for property in NoNewPrivileges=yes ProtectSystem=strict PrivateTmp=yes ProtectHome=yes; do
  [ "$(systemctl show -p "${property%%=*}" silene)" = "$property" ] || fail "unit: $property expected"
done
systemctl show -p ReadWritePaths silene | grep -q /var/lib/silene || fail "unit: ReadWritePaths"
exposure=$(systemd-analyze security silene.service | sed -n 's/.*Overall exposure level for silene.service: \([0-9.]*\).*/\1/p')
echo "systemd-analyze security: $exposure"
awk -v e="$exposure" 'BEGIN { exit !(e != "" && e + 0 < 3.0) }' || fail "exposure level $exposure"
admin POST /admin/v1/keys '{"key_id": "before-upgrade"}' >/dev/null
has_key before-upgrade || fail "key before-upgrade not created"

step "2. upgrade to $version_b, service running"
"$src_b/install.sh" --yes | tee "$work/upgrade.log"
expect_state "$version_b" active
[ "$(readlink /opt/silene/previous)" = "$version_a" ] || fail "previous is not $version_a"
has_key before-upgrade || fail "key before-upgrade lost by the upgrade"
# What the rollback must put back: the offline path always copies the
# data first; `update apply` backs it up only when it migrates something.
restores=yes
if grep -q 'assisted update' "$work/upgrade.log"; then
  echo "path: assisted (silene update apply)"
  cat /var/lib/silene/backups/upgrade-*.json
  if grep -q '"backup": null' /var/lib/silene/backups/upgrade-*.json; then restores=no; fi
else
  echo "path: offline"
fi
admin POST /admin/v1/keys '{"key_id": "after-upgrade"}' >/dev/null

step "3. rollback to $version_a"
/opt/silene/current/install.sh --rollback --yes
expect_state "$version_a" active
[ "$(readlink /opt/silene/previous)" = "$version_b" ] || fail "previous is not $version_b"
has_key before-upgrade || fail "key before-upgrade lost by the rollback"
if [ "$restores" = yes ] && has_key after-upgrade; then
  fail "the rollback kept the data written after the upgrade"
fi
if [ "$restores" = no ] && ! has_key after-upgrade; then
  fail "the rollback lost data although nothing was migrated"
fi

step "4. upgrade to $version_b, service stopped (offline path), and rollback"
systemctl stop silene
"$src_b/install.sh" --yes
expect_state "$version_b" inactive
systemctl start silene
expect_state "$version_b" active
has_key before-upgrade || fail "key before-upgrade lost by the offline upgrade"
admin POST /admin/v1/keys '{"key_id": "after-offline-upgrade"}' >/dev/null
/opt/silene/current/install.sh --rollback --yes
expect_state "$version_a" active
has_key before-upgrade || fail "key before-upgrade lost by the second rollback"
if has_key after-offline-upgrade; then fail "the rollback did not put the pre-upgrade copy back"; fi

step "5. uninstall keeps the data; reinstall reuses it; --purge removes it"
key_hash=$(sha256sum /var/lib/silene/data/bootstrap_admin.key)
/opt/silene/current/uninstall.sh --yes
[ ! -e /opt/silene ] || fail "/opt/silene is still there"
[ ! -e /etc/systemd/system/silene.service ] || fail "the unit is still there"
if curl -fsS --max-time 2 "$base/v1/livez" >/dev/null 2>&1; then fail "Silene still answers"; fi
[ "$(sha256sum /var/lib/silene/data/bootstrap_admin.key)" = "$key_hash" ] || fail "the admin key was not kept"
"$src_a/install.sh" --yes --enable
expect_state "$version_a" active
has_key before-upgrade || fail "the reinstall did not reuse the data"
"$src_a/uninstall.sh" --yes --purge
for path in /opt/silene /var/lib/silene /etc/silene /etc/systemd/system/silene.service; do
  [ ! -e "$path" ] || fail "$path is still there after --purge"
done
if getent passwd silene >/dev/null; then fail "the silene user is still there after --purge"; fi

step "PASS: $version_a -> $version_b under systemd $(systemctl --version | head -n 1 | cut -d' ' -f2)"
