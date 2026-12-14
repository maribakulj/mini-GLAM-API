#!/usr/bin/env bash
# Fail when requirements*.txt no longer match pyproject.toml (audit 2026-12, D-4).
#
# pip-compile keeps the existing pins of an output file it is given, so
# re-running it on a copy of each lockfile only changes something when a
# dependency was added, removed or re-constrained in pyproject.toml
# without regenerating the lock. Run with the same Python minor as the
# lock header (3.11) and pip-tools installed.
set -euo pipefail

cd "$(dirname "$0")/.."
workdir=$(mktemp -d)
trap 'rm -rf "$workdir"' EXIT

status=0
check() {
  local lock=$1
  shift
  cp "$lock" "$workdir/$lock"
  CUSTOM_COMPILE_COMMAND="pip-compile $* --generate-hashes --output-file=$lock --strip-extras pyproject.toml" \
    pip-compile --quiet "$@" --generate-hashes --strip-extras \
    --output-file="$workdir/$lock" pyproject.toml
  # Compare the pinned content only (the header names the output path).
  if ! diff -u <(grep -v '^#' "$lock") <(grep -v '^#' "$workdir/$lock"); then
    echo "::error file=$lock::$lock is out of date with pyproject.toml; regenerate it with pip-compile." >&2
    status=1
  fi
}

check requirements.txt
check requirements-dev.txt --extra=dev
exit "$status"
