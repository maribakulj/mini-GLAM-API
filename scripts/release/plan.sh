#!/usr/bin/env bash
# Release plan (lots L7-c, L7-e; decisions I-20, I-22, I-23, I-25): what
# this run of release.yml builds, whether it may publish, which release
# TST-19 upgrades from, and which platform signatures it makes.
#
#   scripts/release/plan.sh            # key=value lines on stdout
#
# Reads the GitHub Actions variables GITHUB_EVENT_NAME, GITHUB_REF_TYPE,
# GITHUB_REF_NAME and GITHUB_REPOSITORY_OWNER, and the repository
# variables SIGNPATH_ORGANIZATION_ID, SIGNPATH_PROJECT_SLUG,
# SIGNPATH_SIGNING_POLICY_SLUG and MACOS_SIGNING (docs/signing.md).
# RELEASE_ROOT (default: this repository) is the checkout whose
# pyproject.toml is read. The published releases of the reference
# repository are listed with `gh api` (GH_TOKEN).
#
#   version            the project version (pyproject.toml)
#   tag                the release tag of this run, empty unless a tag ref
#   publish            true only for a v<version> tag pushed (I-20): a
#                      workflow_dispatch is always a dry run
#   prerelease         true when the version carries a pre-release part
#   image              ghcr.io/<owner>/silene, where this run publishes
#   sign_windows       true when publish and SIGNPATH_PROJECT_SLUG is set
#   sign_macos         true when publish and MACOS_SIGNING=developer-id
#   tst19_repository   the reference repository whose releases TST-19
#                      reads (a fork inherits tags, not releases: I-23)
#   tst19_image        the reference image, distinct from `image`
#   previous_tag       the newest final release (vX.Y.Z, published, not a
#                      pre-release) of the reference repository older than
#                      this version (the newest, when this run is no tag)
#   previous_version   previous_tag without the v
#   previous_identity  the certificate identity its signatures carry
#   tst19              run when previous_tag exists; skip only when the
#                      reference repository has no earlier final release
#   tst19_reason       why, in one line
#
# Fails, so that nothing is built under a wrong name or plan: on a tag that
# does not match pyproject.toml, on SignPath variables set in part, on a
# MACOS_SIGNING other than empty or developer-id, and when the releases of
# the reference repository cannot be listed.
set -euo pipefail
shopt -s inherit_errexit
export LC_ALL=C

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=${RELEASE_ROOT:-$(cd "$HERE/../.." && pwd)}
REFERENCE_REPOSITORY=maribakulj/mini-GLAM-API
REFERENCE_IMAGE=ghcr.io/maribakulj/silene
WORKFLOW_PATH=.github/workflows/release.yml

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
  # I-20: the tag push is the only publishing path; a dispatch never publishes.
  if [ "$event" = push ]; then publish=true; fi
fi

owner=${GITHUB_REPOSITORY_OWNER:-maribakulj}
image="ghcr.io/${owner,,}/silene"

# Platform signing (I-25): enabled by repository variables, never secrets.
signpath_set=0
for variable in SIGNPATH_ORGANIZATION_ID SIGNPATH_PROJECT_SLUG SIGNPATH_SIGNING_POLICY_SLUG; do
  if [ -n "${!variable:-}" ]; then signpath_set=$((signpath_set + 1)); fi
done
case "$signpath_set" in
  0 | 3) ;;
  *) die "SIGNPATH_ORGANIZATION_ID, SIGNPATH_PROJECT_SLUG and SIGNPATH_SIGNING_POLICY_SLUG must be set together (docs/signing.md)" ;;
esac
case "${MACOS_SIGNING:-}" in
  "" | developer-id) ;;
  *) die "MACOS_SIGNING is '${MACOS_SIGNING}': empty (unsigned) or developer-id only (docs/signing.md)" ;;
esac
sign_windows=false
sign_macos=false
if [ "$publish" = true ] && [ "$signpath_set" = 3 ]; then sign_windows=true; fi
if [ "$publish" = true ] && [ "${MACOS_SIGNING:-}" = developer-id ]; then sign_macos=true; fi

older() {  # a b -> success when version a < version b
  [ "$1" != "$2" ] && [ "$(printf '%s\n%s\n' "$1" "$2" | sort -V | head -n 1)" = "$1" ]
}

# I-23: the previous release is a published final release of the reference
# repository, never a tag alone (an abandoned tag has no release, I-20).
command -v gh >/dev/null || die "gh is required to list the releases of $REFERENCE_REPOSITORY"
if ! pages=$(gh api --paginate "repos/$REFERENCE_REPOSITORY/releases?per_page=100"); then
  die "cannot list the releases of $REFERENCE_REPOSITORY (GitHub API): TST-19 needs them"
fi
finals=$(python3 -I -c '
import json, sys
text, decoder, position = sys.stdin.read(), json.JSONDecoder(), 0
while True:
    while position < len(text) and text[position].isspace():
        position += 1
    if position == len(text):
        break
    page, position = decoder.raw_decode(text, position)
    for release in page:
        if not release.get("draft") and not release.get("prerelease"):
            print(release["tag_name"])' <<<"$pages") || die "unreadable release list from $REFERENCE_REPOSITORY"

previous=""
while IFS= read -r candidate; do
  [[ "$candidate" =~ ^v([0-9]+\.[0-9]+\.[0-9]+)$ ]] || continue
  candidate=${BASH_REMATCH[1]}
  if [ -n "$tag" ] && ! older "$candidate" "$base"; then continue; fi
  if [ -z "$previous" ] || older "$previous" "$candidate"; then previous=$candidate; fi
done <<<"$finals"

identity=""
if [ -n "$previous" ]; then
  tst19=run
  reason="upgrade from the previous release v$previous of $REFERENCE_REPOSITORY"
  identity="https://github.com/$REFERENCE_REPOSITORY/$WORKFLOW_PATH@refs/tags/v$previous"
else
  tst19=skip
  if [ -n "$tag" ]; then
    reason="first release: $REFERENCE_REPOSITORY has no final release older than $tag, fresh install only"
  else
    reason="first release: $REFERENCE_REPOSITORY has no final release yet, fresh install only"
  fi
fi

cat <<EOF
version=$version
tag=$tag
publish=$publish
prerelease=$prerelease
image=$image
sign_windows=$sign_windows
sign_macos=$sign_macos
tst19_repository=$REFERENCE_REPOSITORY
tst19_image=$REFERENCE_IMAGE
previous_tag=${previous:+v$previous}
previous_version=$previous
previous_identity=$identity
tst19=$tst19
tst19_reason=$reason
EOF
