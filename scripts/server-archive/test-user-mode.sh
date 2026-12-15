#!/usr/bin/env bash
# Linux workstation test: the server archive in user mode (decision I-26).
#
#   test-user-mode.sh silene-server-<v>-linux-<arch>.tar.gz [port]
#
# Runs as root in a throwaway container of a declared system (ubuntu:22.04,
# ubuntu:24.04, debian:12, rockylinux:9 in the server-archive workflow),
# with scripts/server-archive mounted at /t and scripts/desktop at /d.
# Root only prepares the host: curl for the probe (installed when
# missing, which needs the network) and an ordinary account. Then, as that
# account, with no install.sh, no /etc/silene/silene.env and no SILENE_*
# variable:
#
#  1. the archive is extracted into the user's home directory;
#  2. `bin/silene selfcheck --json`, with a PATH where no Python resolves,
#     reports "fts5": true and the user's data directory as SILENE_HOME;
#  3. `bin/silene start --no-browser --port <port>` serves, and probe.sh
#     signs in with the key read from the file `start` names;
#  4. Ctrl+C (SIGINT) stops it gracefully;
#  5. nothing was written under /etc, /opt or /var/lib, and the extracted
#     archive is unchanged (MANIFEST.sha256, no extra file);
#  6. removing the two directories removes everything.
set -euo pipefail
# shellcheck disable=SC1091 # /etc/os-release is read on the tested host
os_name() { (. /etc/os-release && echo "$PRETTY_NAME"); }

archive=$(readlink -f "$1")
port=${2:-8765}
probe=${PROBE:-/d/probe.sh}
user=evaluator
work=$(mktemp -d)
server_pid=""

step() { printf '\n== %s\n' "$*"; }
fail() {
  printf 'FAIL: %s\n' "$*" >&2
  exit 1
}
cleanup() {
  if [ -n "$server_pid" ]; then kill -KILL "$server_pid" 2>/dev/null || true; fi
  rm -rf "$work"
}
trap cleanup EXIT

# The system paths an evaluation must leave alone (I-26), as a listing.
snapshot() {
  find /etc /opt /var/lib -xdev -printf '%p %y %s %m %u %T@\n' 2>/dev/null | LC_ALL=C sort
}
# same <sorted-a> <sorted-b>: equal, else the differing lines (coreutils
# only: rockylinux:9 has no diff).
same() {
  LC_ALL=C comm -3 "$1" "$2" >"$work/differ"
  [ -s "$work/differ" ] || return 0
  cat "$work/differ" >&2
  return 1
}

[ "$(id -u)" = 0 ] || fail "run as root (to prepare the container only)"
[ -f "$archive" ] || fail "no archive at $archive"
[ -x "$probe" ] || fail "no probe at $probe"
step "host: $(os_name)"

step "prepare the host (as root): curl for the probe, an ordinary account"
if ! command -v curl >/dev/null; then
  if command -v apt-get >/dev/null; then
    apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends curl ca-certificates >/dev/null
  else
    dnf install -y -q curl
  fi
fi
curl --version | head -n 1
useradd --create-home --shell /bin/bash "$user"
home=$(getent passwd "$user" | cut -d: -f6)
data=$home/.local/share/silene
# The app's PATH: the few tools bin/silene uses, no Python (INS-01).
tools=$work/bin
mkdir -p "$tools"
for tool in readlink dirname id stat; do ln -s "$(command -v "$tool")" "$tools/$tool"; done
chmod 0755 "$work" "$tools"
for name in python python3 pip pip3; do
  [ ! -e "$tools/$name" ] || fail "$name in the app's PATH"
done

# as_user <command...>: the account's own clean environment, PATH as given.
as_user() {
  runuser -u "$user" -- env -i "HOME=$home" "USER=$user" LANG=C.UTF-8 "$@"
}

snapshot >"$work/before"
grep -q "^/etc/passwd " "$work/before" || fail "cannot list /etc"

step "extract as $user into $home"
as_user PATH=/usr/bin:/bin tar -xzf "$archive" -C "$home"
src=$(echo "$home"/silene-server-*)
[ -x "$src/bin/silene" ] || fail "no bin/silene in $src"
if ! grep -q 'Apache License' "$src/LICENSE"; then fail "the archive carries no Apache LICENSE"; fi
[ ! -e /etc/silene/silene.env ] || fail "/etc/silene/silene.env exists: not user mode"
if as_user PATH="$tools" /bin/sh -c 'command -v python3 || command -v python'; then
  fail "a Python resolves on the app's PATH"
fi

step "selfcheck --json, PATH without Python"
as_user PATH="$tools" "$src/bin/silene" selfcheck --json >"$work/selfcheck.json" ||
  {
    cat "$work/selfcheck.json"
    fail "silene selfcheck failed"
  }
cat "$work/selfcheck.json"
grep -q '"ok": true' "$work/selfcheck.json" || fail "selfcheck not ok"
grep -q '"fts5": true' "$work/selfcheck.json" || fail "FTS5 missing in the bundled SQLite"
grep -q "\"home\": \"$data\"" "$work/selfcheck.json" ||
  fail "SILENE_HOME is not the user's data directory $data"

step "start --no-browser --port $port"
log=$work/start.log
pidfile=$work/start.pid
touch "$log" "$pidfile"
chown "$user" "$log" "$pidfile"
# The python process itself (bin/silene execs it): Ctrl+C goes to it.
# shellcheck disable=SC2016 # expanded by the inner shell
as_user PATH="$tools" /bin/sh -c 'echo $$ >"$1"; exec "$2" start --no-browser --port "$3" >"$4" 2>&1' \
  sh "$pidfile" "$src/bin/silene" "$port" "$log" &
runner_pid=$!
for _ in $(seq 1 20); do
  server_pid=$(cat "$pidfile")
  [ -n "$server_pid" ] && break
  sleep 0.5
done
[ -n "$server_pid" ] || fail "start did not run"
# `start` names the key file (never the key, never the link on a non-tty).
key_file=""
for _ in $(seq 1 60); do
  key_file=$(sed -n 's/^Admin key (for CLI\/API access): read it from //p' "$log")
  [ -n "$key_file" ] && break
  kill -0 "$server_pid" 2>/dev/null || break
  sleep 1
done
cat "$log"
[ "$key_file" = "$data/data/bootstrap_admin.key" ] || fail "start named the key file '$key_file'"
[ "$(stat -c '%U %a' "$key_file")" = "$user 600" ] || fail "admin key owner or mode"
if grep -q 'setup-otp' "$log"; then fail "start wrote the one-time link to a non-terminal"; fi
as_user PATH=/usr/bin:/bin "$probe" "http://127.0.0.1:$port" "$key_file" 120 "$server_pid"

step "stop (Ctrl+C)"
kill -INT "$server_pid"
for _ in $(seq 1 60); do
  kill -0 "$server_pid" 2>/dev/null || break
  sleep 1
done
if kill -0 "$server_pid" 2>/dev/null; then fail "start did not stop within 60 s of Ctrl+C"; fi
server_pid=""
wait "$runner_pid" 2>/dev/null || true
grep -q 'Application shutdown complete' "$log" || fail "no graceful shutdown"
if (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null; then fail "port $port still open"; fi
# The configuration is a revision (decision I-31): pointer and revision 1.
if [ ! -f "$data/config/active.json" ] || [ ! -f "$data/config/revisions/1/silene.yaml" ]; then
  fail "no configuration revision in $data"
fi

step "nothing written under /etc, /opt or /var/lib; the archive is unchanged"
snapshot >"$work/after"
same "$work/before" "$work/after" || fail "the evaluation changed /etc, /opt or /var/lib"
(cd "$src" && sha256sum --quiet -c MANIFEST.sha256) || fail "the extracted archive changed"
(cd "$src" && find . \( -type f -o -type l \) ! -path ./MANIFEST.sha256 | sed 's|^\./||' | LC_ALL=C sort) \
  >"$work/files"
sed 's/^[0-9a-f]*  \.\///' "$src/MANIFEST.sha256" | LC_ALL=C sort >"$work/manifest"
same "$work/manifest" "$work/files" || fail "files were added to the extracted archive"

step "remove: the extracted archive and the data directory"
as_user PATH=/usr/bin:/bin rm -rf "$src" "$data"
if [ -e "$src" ] || [ -e "$data" ]; then fail "something is left after the removal"; fi

step "PASS: user mode on $(os_name)"
