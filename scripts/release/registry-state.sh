#!/usr/bin/env bash
# Is this version already in the registry, and with which content?
# (lot L7-e; decision I-20: a re-run of the failed jobs is idempotent)
#
#   scripts/release/registry-state.sh REPOSITORY TAG DIGEST
#
# Prints `absent` when REPOSITORY:TAG does not exist (nothing pushed yet),
# `present` when it names DIGEST (the index verified by image-index: a
# re-run, nothing to push again). Fails when it names another digest
# ("version already published with another content": a version keeps one
# content, a new attempt is a new version) and on any other registry
# error, which is never taken for an absence.
#
# The digest is the SHA-256 of the raw manifest the registry serves, as
# push-image.sh computes it. Credentials are the engine's (`docker login`).
set -euo pipefail
shopt -s inherit_errexit
export LC_ALL=C

die() {
  printf 'registry-state.sh: %s\n' "$*" >&2
  exit 1
}

[ $# = 3 ] || die "usage: registry-state.sh REPOSITORY TAG DIGEST"
repository=$1 tag=$2 expected=$3
[[ "$expected" =~ ^sha256:[0-9a-f]{64}$ ]] || die "not a digest: $expected"
command -v skopeo >/dev/null || die "skopeo is required"

errors=$(mktemp)
manifest=$(mktemp)
trap 'rm -f "$errors" "$manifest"' EXIT
if ! skopeo inspect --raw --retry-times 3 "docker://$repository:$tag" >"$manifest" 2>"$errors"; then
  if grep -qiE 'manifest unknown|name unknown|not found' "$errors"; then
    echo absent
    exit 0
  fi
  die "cannot tell whether $repository:$tag exists: $(tr '\n' ' ' <"$errors")"
fi
remote=sha256:$(sha256sum "$manifest" | cut -d' ' -f1)
[ "$remote" = "$expected" ] \
  || die "$repository:$tag already exists with $remote, not the verified $expected: version already published with another content; publish a new version (INSTALL.md, Re-running a release)"
echo present
