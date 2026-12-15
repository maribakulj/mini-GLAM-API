#!/usr/bin/env bash
# Fetch and verify the previous release's x86_64 server archive for TST-19
# (lot L7-e; decision I-23).
#
#   scripts/release/previous-archive.sh REPOSITORY TAG DIR
#
# Reads the published release TAG of REPOSITORY (the reference repository
# plan.sh names, never the run's owner: a fork inherits tags, not
# releases) with `gh api` (GH_TOKEN), downloads into DIR its
# silene-server-<version>-linux-x86_64.tar.gz, SHA256SUMS and
# SHA256SUMS.sigstore.json, checks the signature of SHA256SUMS with
# `cosign verify-blob` (identity pinned on release.yml at refs/tags/TAG),
# then the archive against it, and prints the archive's path.
#
# Every release of this chain carries its server archive: a release
# without it, or without a signed SHA256SUMS, fails (exit 1). TST-19 is
# never skipped here; only the absence of any earlier release (plan.sh)
# skips it.
set -euo pipefail
shopt -s inherit_errexit
export LC_ALL=C

ISSUER=https://token.actions.githubusercontent.com
WORKFLOW_PATH=.github/workflows/release.yml

die() {
  printf 'previous-archive.sh: %s\n' "$*" >&2
  exit 1
}

[ $# = 3 ] || die "usage: previous-archive.sh REPOSITORY TAG DIR"
repository=$1 tag=$2 dir=$3
[[ "$tag" =~ ^v([0-9]+\.[0-9]+\.[0-9]+)$ ]] || die "not a final release tag: $tag"
version=${BASH_REMATCH[1]}
archive=silene-server-$version-linux-x86_64.tar.gz
for tool in gh cosign sha256sum; do
  command -v "$tool" >/dev/null || die "$tool is required"
done

release=$(gh api "repos/$repository/releases/tags/$tag") \
  || die "no published release $tag in $repository: TST-19 needs it (I-23)"
assets=$(python3 -I -c '
import json, sys
release = json.load(sys.stdin)
if release.get("draft") or release.get("tag_name") != sys.argv[1]:
    raise SystemExit("not the published release " + sys.argv[1])
for asset in release.get("assets", []):
    print(str(asset["id"]) + "\t" + asset["name"])' "$tag" <<<"$release") \
  || die "unexpected answer for the release $tag of $repository"

mkdir -p "$dir"
for name in "$archive" SHA256SUMS SHA256SUMS.sigstore.json; do
  id=$(awk -F'\t' -v n="$name" '$2 == n { print $1 }' <<<"$assets")
  [ -n "$id" ] || die "the release $tag of $repository has no $name: every release of this chain carries it; TST-19 cannot run (I-23)"
  gh api -H "Accept: application/octet-stream" "repos/$repository/releases/assets/$id" >"$dir/$name" \
    || die "cannot download $name from the release $tag"
done

cosign verify-blob --bundle "$dir/SHA256SUMS.sigstore.json" \
  --certificate-identity "https://github.com/$repository/$WORKFLOW_PATH@refs/tags/$tag" \
  --certificate-oidc-issuer "$ISSUER" --certificate-github-workflow-trigger push \
  "$dir/SHA256SUMS" >&2 \
  || die "the signature of SHA256SUMS of $tag does not verify"
line=$(awk -v n="$archive" '$2 == n' "$dir/SHA256SUMS")
[ -n "$line" ] || die "SHA256SUMS of $tag does not list $archive"
(cd "$dir" && sha256sum --strict -c - <<<"$line" >&2) || die "$archive does not match SHA256SUMS of $tag"
printf '%s\n' "$dir/$archive"
