#!/usr/bin/env bash
# Offline install test of the Linux server archive (lot L7-a, TST-23).
#
#   test-install.sh silene-server-<v>-linux-<arch>.tar.gz [port]
#
# Runs as root on a throwaway host without systemd, normally a container
# started with `--network none` (ubuntu:22.04, ubuntu:24.04, debian:12,
# rockylinux:9 in the server-archive workflow). Needs only bash and the
# base system: no Python, no curl (HTTP goes through /dev/tcp).
#
#  1. --dry-run and an unconfirmed run change nothing;
#  2. install.sh --yes creates the account, the directories and the key;
#  3. `silene selfcheck` as silene with a PATH that holds no Python;
#  4. `silene run` as silene answers on /v1/livez and /admin/login;
#  5. a second install.sh --yes is a no-op;
#  6. uninstall.sh --yes --backup-to exports a backup (`silene backup
#     create`, L6-g) and keeps the data; --purge without a backup choice
#     is refused; --purge --backup-to exports with the extracted archive's
#     own program (the installed one is gone), then removes everything.
set -euo pipefail
# shellcheck disable=SC1091 # /etc/os-release is read on the tested host
os_name() { (. /etc/os-release && echo "$PRETTY_NAME"); }

archive=$(readlink -f "$1")
port=${2:-8000}
work=$(mktemp -d)
server_pid=""

step() { printf '\n== %s\n' "$*"; }
fail() {
  printf 'FAIL: %s\n' "$*" >&2
  exit 1
}
cleanup() {
  if [ -n "$server_pid" ]; then kill "$server_pid" 2>/dev/null || true; fi
  rm -rf "$work"
}
trap cleanup EXIT

http_get() {  # path -> status code on stdout, body in $work/body
  local status
  exec 3<>"/dev/tcp/127.0.0.1/$port" || return 1
  printf 'GET %s HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n' "$1" >&3
  cat <&3 >"$work/response"
  exec 3>&-
  read -r _ status _ <"$work/response"
  sed '1,/^\r$/d' "$work/response" >"$work/body"
  printf '%s\n' "$status"
}

[ "$(id -u)" = 0 ] || fail "run as root"
step "host: $(os_name), python3 in PATH: $(command -v python3 || echo none)"

tar -xzf "$archive" -C "$work"
src=$(echo "$work"/silene-server-*)
version=$(sed -n 's/^SILENE_VERSION=//p' "$src/BUILDINFO")

step "dry run and unconfirmed run change nothing"
"$src/install.sh" --dry-run
if "$src/install.sh" </dev/null; then fail "install.sh ran without confirmation"; fi
for path in /opt/silene /var/lib/silene /etc/silene; do
  [ ! -e "$path" ] || fail "$path exists before the confirmed install"
done
if getent passwd silene >/dev/null; then fail "the silene user exists before the confirmed install"; fi

step "install --yes"
"$src/install.sh" --yes
[ "$(readlink /opt/silene/current)" = "$version" ] || fail "/opt/silene/current does not point to $version"
[ "$(stat -c '%U %a' /var/lib/silene)" = "silene 750" ] || fail "/var/lib/silene owner or mode"
[ "$(stat -c '%U %G %a' /etc/silene/silene.env)" = "root silene 640" ] || fail "silene.env owner or mode"
[ "$(stat -c '%U %a' /var/lib/silene/data/bootstrap_admin.key)" = "silene 600" ] || fail "admin key owner or mode"
[ "$(stat -c %U /opt/silene/current/bin/silene)" = root ] || fail "the install tree is not owned by root"
shell=$(getent passwd silene | cut -d: -f7)
case "$shell" in */nologin | */false) ;; *) fail "silene has a login shell: $shell" ;; esac

step "selfcheck as silene, PATH without Python"
mkdir -p "$work/bin"
for tool in readlink dirname id stat; do ln -s "$(command -v "$tool")" "$work/bin/$tool"; done
chmod 0755 "$work" "$work/bin"
runuser -u silene -- env -i "PATH=$work/bin" /opt/silene/current/bin/silene selfcheck

step "silene run answers"
(cd /var/lib/silene && exec runuser -u silene -- env -i PATH=/usr/bin:/bin \
  /opt/silene/current/bin/silene run --host 127.0.0.1 --port "$port") >"$work/server.log" 2>&1 &
server_pid=$!
status=""
for _ in $(seq 1 60); do
  status=$(http_get /v1/livez 2>/dev/null) && [ "$status" = 200 ] && break
  sleep 1
done
[ "$status" = 200 ] || {
  cat "$work/server.log"
  fail "/v1/livez did not answer 200"
}
grep -q '"ok"' "$work/body" || fail "/v1/livez body: $(cat "$work/body")"
[ "$(http_get /admin/login)" = 200 ] || fail "/admin/login did not answer 200"
[ "$(http_get /docs)" = 404 ] || fail "/docs is exposed (SILENE_ENV is not production)"
kill "$server_pid"
wait "$server_pid" 2>/dev/null || true
server_pid=""

step "second install --yes is a no-op"
key_before=$(sha256sum /var/lib/silene/data/bootstrap_admin.key)
"$src/install.sh" --yes
[ "$(sha256sum /var/lib/silene/data/bootstrap_admin.key)" = "$key_before" ] || fail "the admin key changed"

exported() {  # dir: one .silene-backup (a zip archive), root's, 0600
  local found
  found=$(find "$1" -maxdepth 1 -name '*-uninstall.silene-backup' -type f)
  [ -n "$found" ] || fail "no backup exported to $1"
  [ "$(stat -c '%U %a' "$found")" = "root 600" ] || fail "$found: owner or mode"
  [ "$(head -c 2 "$found")" = PK ] || fail "$found is not an archive"
}

step "uninstall with an exported backup keeps the data"
/opt/silene/current/uninstall.sh --yes --backup-to "$work/export-keep"
exported "$work/export-keep"
[ ! -e /opt/silene ] || fail "/opt/silene is still there"
[ -f /var/lib/silene/data/bootstrap_admin.key ] || fail "the data was not kept"
getent passwd silene >/dev/null || fail "the silene user was removed without --purge"

step "uninstall --purge needs a backup choice"
if "$src/uninstall.sh" --yes --purge; then fail "--purge without --backup-to nor --no-backup ran"; fi
[ -f /var/lib/silene/data/bootstrap_admin.key ] || fail "the refused --purge deleted the data"

step "uninstall --purge --backup-to exports, then removes everything"
"$src/uninstall.sh" --yes --purge --backup-to "$work/export-purge"
exported "$work/export-purge"
for path in /opt/silene /var/lib/silene /etc/silene; do
  [ ! -e "$path" ] || fail "$path is still there after --purge"
done
if getent passwd silene >/dev/null; then fail "the silene user is still there after --purge"; fi

step "PASS: $version on $(os_name)"
