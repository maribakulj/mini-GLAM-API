#!/usr/bin/env bash
# Is the assistant of an installed Silene reachable? (lot L7-d)
#
#   probe.sh <base-url> <bootstrap-key-file> [timeout-seconds] [pid]
#
# Polls <base-url>/admin/login on loopback until it answers 200 (failing
# early when <pid>, the app, is gone), signs in with the admin key read
# from the file (never printed, never on a command line), and requires
# the setup wizard (/admin/ui/setup) to answer 200 with its form, and
# /v1/livez to answer 200. Needs curl only: no Python.
set -euo pipefail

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
  code -c "$work/jar" -b "$work/jar" --data-urlencode "api_key@-" "$base/admin/login")
if [ "$status" != 303 ]; then
  echo "probe: signing in with the admin key answered $status, not 303" >&2
  exit 1
fi

status=$(code -b "$work/jar" "$base/admin/ui/setup")
if [ "$status" != 200 ] || ! grep -q 'action="/admin/ui/setup/start"' "$work/body"; then
  echo "probe: the setup wizard answered $status without its form" >&2
  exit 1
fi
echo "probe: setup wizard 200"

status=$(code "$base/v1/livez")
[ "$status" = 200 ] || { echo "probe: /v1/livez answered $status" >&2; exit 1; }
echo "probe: assistant reachable at $base"
