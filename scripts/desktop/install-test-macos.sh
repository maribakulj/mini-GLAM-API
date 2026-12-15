#!/usr/bin/env bash
# Install test of the macOS arm64 .pkg preview on a clean runner
# (lot L7-d; decisions D-6, I-24: a release gate).
#
#   install-test-macos.sh <installer.pkg> [port]
#
# 1. installs the package system-wide (sudo installer -target /) and
#    checks the installed files;
# 2. with a PATH where no Python resolves: `Silene --selfcheck`
#    (`silene selfcheck` run by the bundle's own interpreter), then a
#    headless launch (SILENE_DESKTOP_HEADLESS=1, no window, no dialog);
# 3. probe.sh --desktop: the assistant answers on loopback, and the
#    sign-in's session cookie is HttpOnly, SameSite=Strict, not Secure
#    (decision I-28);
# 4. stops the app (SIGTERM, graceful);
# 5. `Silene --webview-check`: the real window (WKWebView) follows the
#    one-time link to the setup wizard's form (I-28); a window that cannot
#    open fails the test;
# 6. uninstalls (bundle removed, receipt forgotten); the user data stay,
#    as with every uninstall.
#
# Logs (installer, launcher.log, app output) go to $INSTALL_TEST_LOGS.
# Written for the bash 3.2 of macOS.
set -euo pipefail

pkg=${1:?installer .pkg}
port=${2:-8765}
here=$(cd "$(dirname "$0")" && pwd)
app=/Applications/Silene.app
binary=$app/Contents/MacOS/Silene
resources=$app/Contents/Resources/app
data="$HOME/Library/Application Support/Silene"
logs=${INSTALL_TEST_LOGS:-${RUNNER_TEMP:-/tmp}/install-test}
# /usr/bin holds Apple's python3: the app runs without it.
clean_path=/bin:/usr/sbin:/sbin
app_pid=

fail() {
  echo "::error title=macOS install test::$*" >&2
  exit 1
}

collect() {
  if [ -n "$app_pid" ] && kill -0 "$app_pid" 2>/dev/null; then
    kill -KILL "$app_pid" 2>/dev/null || true
  fi
  if [ -f "$data/logs/launcher.log" ]; then
    cp "$data/logs/launcher.log" "$logs/launcher.log" || true
  fi
}
trap collect EXIT

# run_bounded <seconds> <command...>: the command's status, 124 on timeout.
run_bounded() {
  local limit=$1 pid end
  shift
  "$@" &
  pid=$!
  end=$((SECONDS + limit))
  while kill -0 "$pid" 2>/dev/null; do
    if [ "$SECONDS" -ge "$end" ]; then
      kill -KILL "$pid" 2>/dev/null || true
      wait "$pid" 2>/dev/null || true
      return 124
    fi
    sleep 1
  done
  wait "$pid"
}

# The app's environment: no Python on PATH, no interpreter variables.
no_python=(env -u PYTHONHOME -u PYTHONPATH -u PYTHONSTARTUP "PATH=$clean_path")

mkdir -p "$logs"
[ -f "$pkg" ] || fail "no package at $pkg"
[ "$(uname -m)" = arm64 ] || fail "the runner is $(uname -m), not arm64"
[ ! -e "$app" ] || fail "$app exists: not a clean runner"
[ ! -e "$data" ] || fail "$data exists: not a clean runner"
sw_vers | tee "$logs/os.txt"

echo "== Install (sudo installer -pkg ... -target /)"
sudo installer -pkg "$pkg" -target / -verbose | tee "$logs/installer.log"
receipts=$(pkgutil --pkgs | grep -i 'silene' || true)
[ "$(printf '%s\n' "$receipts" | grep -c .)" = 1 ] || fail "expected one receipt, got: $receipts"
pkgutil --files "$receipts" > "$logs/pkg-files.txt"
for file in "$binary" "$resources/silene/__main__.py" "$resources/app/desktop.py" \
  "$resources/app/main.py" "$resources/app/admin_ui/templates"; do
  [ -e "$file" ] || fail "not installed: $file"
done
[ -x "$binary" ] || fail "$binary is not executable"
file "$binary" | grep -q arm64 || fail "$binary is not an arm64 executable"

echo "== No Python on the app's PATH ($clean_path)"
for name in python python3 python3.12 pip pip3; do
  if "${no_python[@]}" /bin/sh -c "command -v $name" >/dev/null 2>&1; then
    fail "$name resolves on $clean_path"
  fi
done

echo "== Selfcheck (silene selfcheck, bundled interpreter)"
status=0
run_bounded 180 "${no_python[@]}" "$binary" --selfcheck || status=$?
cat "$data/logs/launcher.log" 2>/dev/null || true
[ "$status" = 0 ] || fail "Silene --selfcheck exited with $status"
grep -q '"ok": true' "$data/logs/launcher.log" || fail "selfcheck report not ok"
grep -q '"fts5": true' "$data/logs/launcher.log" || fail "FTS5 missing in the bundle's SQLite"

echo "== Headless launch on 127.0.0.1:$port"
"${no_python[@]}" SILENE_DESKTOP_HEADLESS=1 "$binary" --port "$port" > "$logs/app.out" 2>&1 &
app_pid=$!
"$here/probe.sh" --desktop "http://127.0.0.1:$port" "$data/data/bootstrap_admin.key" 180 "$app_pid"

echo "== Stop (SIGTERM)"
kill -TERM "$app_pid"
end=$((SECONDS + 60))
while kill -0 "$app_pid" 2>/dev/null && [ "$SECONDS" -lt "$end" ]; do sleep 1; done
if kill -0 "$app_pid" 2>/dev/null; then fail "the app did not stop within 60 s of SIGTERM"; fi
status=0
wait "$app_pid" || status=$?
app_pid=
# uvicorn shuts down, then re-raises the signal: 143 (128 + SIGTERM).
case "$status" in
  0 | 143) ;;
  *) fail "the app exited with $status after SIGTERM" ;;
esac
grep -q 'Application shutdown complete' "$data/logs/launcher.log" ||
  fail "no graceful shutdown in launcher.log"

echo "== Webview round trip (--webview-check, WKWebView)"
status=0
run_bounded 300 "${no_python[@]}" "$binary" --webview-check --port "$port" \
  > "$logs/webview-check.out" 2>&1 || status=$?
cat "$logs/webview-check.out"
# One JSON line, on stdout and in launcher.log; it never holds the link.
report=$(sed -n 's/.*desktop_webview_check //p' "$data/logs/launcher.log" | tail -n 1)
echo "webview check: ${report:-no report}"
[ "$status" = 0 ] || fail "Silene --webview-check exited with $status: ${report:-no report}"
printf '%s\n' "$report" | grep -q '"ok": true' || fail "webview check not ok: $report"
if grep -Eq 'setup-otp/[A-Za-z0-9_-]{16}' "$logs/webview-check.out" "$data/logs/launcher.log"; then
  fail "the one-time link reached a log"
fi

echo "== Uninstall"
sudo rm -rf "$app"
sudo pkgutil --forget "$receipts"
[ ! -e "$app" ] || fail "$app still there"
if pkgutil --pkgs | grep -qi 'silene'; then fail "receipt still registered"; fi
# The data are the user's: an uninstall never deletes them.
[ -s "$data/data/bootstrap_admin.key" ] || fail "uninstall removed the user data"
echo "macOS install test passed"
