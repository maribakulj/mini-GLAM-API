#!/usr/bin/env bash
# Release plan (lot L7-c): what this run of release.yml builds, whether it
# may publish, and which release TST-19 upgrades from.
#
#   scripts/release/plan.sh            # key=value lines on stdout
#
# Reads the GitHub Actions variables GITHUB_EVENT_NAME, GITHUB_REF_TYPE,
# GITHUB_REF_NAME and GITHUB_REPOSITORY_OWNER, and DRY_RUN (the
# workflow_dispatch input, "true" unless given). RELEASE_ROOT (default:
# this repository) is the checkout whose pyproject.toml and tags are read.
#
#   version           the project version (pyproject.toml)
#   tag               the release tag of this run, empty unless a tag ref
#   publish           true only for a v<version> tag pushed, or dispatched
#                     on such a tag with dry_run=false; false otherwise
#   prerelease        true when the version carries a pre-release part
#   image             ghcr.io/<owner>/silene
#   previous_tag      the newest final release tag (vX.Y.Z) older than
#                     this version (any, when this run is not a tag)
#   previous_version  previous_tag without the v
#   tst19             run when previous_tag exists, skip otherwise
#   tst19_reason      why, in one line
#
# A tag that does not match pyproject.toml fails the run: nothing is built
# under a name it does not carry.
set -euo pipefail
shopt -s inherit_errexit
export LC_ALL=C

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=${RELEASE_ROOT:-$(cd "$HERE/../.." && pwd)}

die() {
  printf 'plan.sh: %s\n' "$*" >&2
  exit 1
}

version=$(sed -n 's/^version = "\(.*\)"$/\1/p' "$ROOT/pyproject.toml" | head -n 1)
[ -n "$version" ] || die "no version in $ROOT/pyproject.toml"
[[ "$version" =~ ^([0-9]+\.[0-9]+\.[0-9]+)([0-9A-Za-z.+-]*)$ ]] || die "unexpected version: $version"
base=${BASH_REMATCH[1]}
prerelease=false
if [ -n "${BASH_REMATCH[2]}" ]; then prerelease=true; fi

event=${GITHUB_EVENT_NAME:-local}
tag=""
publish=false
if [ "${GITHUB_REF_TYPE:-}" = tag ]; then
  tag=${GITHUB_REF_NAME:-}
  [[ "$tag" =~ ^v[0-9]+\.[0-9]+\.[0-9]+ ]] || die "tag $tag is not a release tag (v<version>)"
  [ "${tag#v}" = "$version" ] || die "tag $tag does not match the pyproject.toml version $version"
  case "$event" in
    push) publish=true ;;
    workflow_dispatch) if [ "${DRY_RUN:-true}" = false ]; then publish=true; fi ;;
  esac
fi

owner=${GITHUB_REPOSITORY_OWNER:-maribakulj}
image="ghcr.io/${owner,,}/silene"

older() {  # a b -> success when version a < version b
  [ "$1" != "$2" ] && [ "$(printf '%s\n%s\n' "$1" "$2" | sort -V | head -n 1)" = "$1" ]
}

previous=""
while IFS= read -r candidate; do
  [[ "$candidate" =~ ^v([0-9]+\.[0-9]+\.[0-9]+)$ ]] || continue
  candidate=${BASH_REMATCH[1]}
  if [ -n "$tag" ] && ! older "$candidate" "$base"; then continue; fi
  if [ -z "$previous" ] || older "$previous" "$candidate"; then previous=$candidate; fi
done < <(git -C "$ROOT" tag --list 'v*')

if [ -n "$previous" ]; then
  tst19=run
  reason="upgrade from the previous release v$previous"
else
  tst19=skip
  if [ -n "$tag" ]; then
    reason="no final release tag (vX.Y.Z) older than $tag in this repository: no previous release to upgrade from, fresh install only"
  else
    reason="no final release tag (vX.Y.Z) in this repository: no previous release to upgrade from, fresh install only"
  fi
fi

cat <<EOF
version=$version
tag=$tag
publish=$publish
prerelease=$prerelease
image=$image
previous_tag=${previous:+v$previous}
previous_version=$previous
tst19=$tst19
tst19_reason=$reason
EOF
