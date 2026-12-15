#!/usr/bin/env bash
# Is the assistant of an installed Silene reachable? (lots L7-d, L7-e)
#
#   probe.sh [--desktop] <base-url> <bootstrap-key-file> [timeout-seconds] [pid]
#
# Polls <base-url>/admin/login on loopback until it answers 200 (failing
# early when <pid>, the app, is gone), signs in with the admin key read
# from the file (never printed, never on a command line), and requires
# the setup wizard (/admin/ui/setup) to answer 200 with its form, and
# /v1/livez to answer 200. Needs curl only: no Python.
#
# The session cookie of the sign-in (303) must be HttpOnly and
# SameSite=Strict. It must be Secure (SEC-14: `silene run`, `silene
# start`, the server archive, the image), except with --desktop: the
# desktop launcher's loopback server leaves Secure out (decision I-28).
# The wizard is then asked with that cookie, sent from a private header
# file: curl versions differ on Secure cookies over http://127.0.0.1.
set -euo pipefail

mode=server
if [ "${1:-}" = --desktop ]; then
  mode=desktop
  shift
fi
base=${1:?base URL}
key_file=${2:?bootstrap key file}
timeout=${3:-120}
pid=${4:-}

case "$base" in
  http://127.0.0.1:* | http://localhost:*) ;;
  *)
    echo "probe: $base is not a loopback URL" >&2
    exit 2
    ;;
esac

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

code() { curl -sS -o "$work/body" -w '%{http_code}' "$@" 2>/dev/null || echo 000; }

deadline=$((SECONDS + timeout))
status=000
while [ "$SECONDS" -lt "$deadline" ]; do
  if [ -n "$pid" ] && ! kill -0 "$pid" 2>/dev/null; then
    echo "probe: the app (pid $pid) exited before answering" >&2
    exit 1
  fi
  status=$(code "$base/admin/login")
  [ "$status" = 200 ] && break
  sleep 1
done
if [ "$status" != 200 ]; then
  echo "probe: $base/admin/login did not answer 200 within ${timeout}s (last: $status)" >&2
  exit 1
fi
echo "probe: sign-in page 200"

[ -s "$key_file" ] || { echo "probe: no admin key at $key_file" >&2; exit 1; }
status=$(tr -d '\r\n' < "$key_file" |
  code -D "$work/headers" --data-urlencode "api_key@-" "$base/admin/login")
if [ "$status" != 303 ]; then
  echo "probe: signing in with the admin key answered $status, not 303" >&2
  exit 1
fi

# The attributes only: the cookie's value is a credential, never printed.
cookie=$(tr -d '\r' < "$work/headers" | grep -i '^set-cookie: *silene_admin_session=' || true)
[ "$(printf '%s\n' "$cookie" | grep -c .)" = 1 ] ||
  { echo "probe: the sign-in did not set exactly one session cookie" >&2; exit 1; }
attributes=$(printf '%s\n' "$cookie" | cut -d';' -f2- | tr '[:upper:]' '[:lower:]' | tr -d ' ')
has() { case ";$attributes;" in *";$1;"*) return 0 ;; esac; return 1; }
has httponly || { echo "probe: the session cookie is not HttpOnly" >&2; exit 1; }
has samesite=strict || { echo "probe: the session cookie is not SameSite=Strict" >&2; exit 1; }
if [ "$mode" = desktop ]; then
  if has secure; then
    echo "probe: the desktop session cookie is Secure on loopback (I-28)" >&2
    exit 1
  fi
  echo "probe: session cookie HttpOnly, SameSite=Strict, not Secure (desktop, loopback)"
else
  has secure || { echo "probe: the session cookie is not Secure (SEC-14)" >&2; exit 1; }
  echo "probe: session cookie HttpOnly, SameSite=Strict, Secure"
fi
umask 077
printf '%s\n' "$cookie" | sed -E 's/^[^:]*: *([^;]*).*/Cookie: \1/' > "$work/cookie"

status=$(code -H "@$work/cookie" "$base/admin/ui/setup")
if [ "$status" != 200 ] || ! grep -q 'action="/admin/ui/setup/start"' "$work/body"; then
  echo "probe: the setup wizard answered $status without its form" >&2
  exit 1
fi
echo "probe: setup wizard 200"

status=$(code "$base/v1/livez")
[ "$status" = 200 ] || { echo "probe: /v1/livez answered $status" >&2; exit 1; }
echo "probe: assistant reachable at $base"
