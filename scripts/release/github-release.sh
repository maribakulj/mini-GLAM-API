#!/usr/bin/env bash
# The GitHub release of a version, as a transient draft (lot L7-e;
# decisions I-20, I-21): complete and verified, or absent.
#
#   scripts/release/github-release.sh preflight TAG
#   scripts/release/github-release.sh draft TAG DIR NOTES PRERELEASE   # prints the id
#   scripts/release/github-release.sh verify ID TAG DIR
#   scripts/release/github-release.sh publish ID PRERELEASE
#   scripts/release/github-release.sh latest TAG                       # prints true|false
#
# preflight  fails when a published release exists for TAG: a version is
#            never rewritten (I-20). Run before anything is pushed.
# draft      deletes the drafts an earlier, failed attempt left for TAG,
#            then creates a draft release (`draft: true`) with the notes
#            and uploads every file of DIR to it.
# verify     downloads the files of release ID, by its identifier, into an
#            empty directory; requires the same file list as DIR (none
#            missing, none extra) and identical bytes; checks every
#            Sigstore bundle with `cosign verify-blob`, the identity pinned
#            on this workflow at refs/tags/TAG and on a `push` trigger, and
#            `sha256sum --strict -c SHA256SUMS`.
# publish    publishes release ID (draft=false), pre-release per the plan,
#            marked latest only when `latest` says so for its tag.
# latest     true when TAG is a final version (vX.Y.Z) and no published
#            final release has a higher one: a fix for an older line
#            (v1.4.3 after v2.0.0) never takes `latest` from the newer
#            line, on the image or on GitHub.
#
# Everything goes through `gh api` (GH_TOKEN; `contents: write`) on
# $GITHUB_REPOSITORY. A failure before `publish` leaves a draft and nothing
# public: re-run the failed jobs (INSTALL.md, Re-running a release).
set -euo pipefail
shopt -s inherit_errexit
export LC_ALL=C

ISSUER=https://token.actions.githubusercontent.com
WORKFLOW_PATH=.github/workflows/release.yml
SAFE_NAME='^[A-Za-z0-9][A-Za-z0-9._+-]*$'

die() {
  printf 'github-release.sh: %s\n' "$*" >&2
  exit 1
}

repository=${GITHUB_REPOSITORY:?GITHUB_REPOSITORY is required}
command -v gh >/dev/null || die "gh is required"

# Pages of `gh api --paginate` are concatenated JSON arrays: one
# tab-separated line of FIELDS per item, only items whose KEY is VALUE.
pages_tsv() {  # FIELD[,FIELD...] [KEY=VALUE]
  python3 -I -c '
import json, sys
fields = sys.argv[1].split(",")
key, _, value = (sys.argv[2] if len(sys.argv) > 2 else "").partition("=")
text, decoder, position = sys.stdin.read(), json.JSONDecoder(), 0
while True:
    while position < len(text) and text[position].isspace():
        position += 1
    if position == len(text):
        break
    page, position = decoder.raw_decode(text, position)
    for item in page:
        if key and str(item.get(key)) != value:
            continue
        print("\t".join(json.dumps(item[f]) if isinstance(item[f], bool) else str(item[f]) for f in fields))' "$@"
}

releases_for() {  # TAG -> "<id>\t<draft>" lines
  local pages
  pages=$(gh api --paginate "repos/$repository/releases?per_page=100") \
    || die "cannot list the releases of $repository"
  pages_tsv id,draft "tag_name=$1" <<<"$pages"
}

refuse_published() {  # TAG, releases
  if awk -F'\t' '$2 == "false"' <<<"$2" | grep -q .; then
    die "a release is already published for $1: a published version is never rewritten (I-20); publish a new version"
  fi
}

is_latest() {  # TAG -> true|false
  local version pages other
  if ! [[ "$1" =~ ^v([0-9]+\.[0-9]+\.[0-9]+)$ ]]; then
    echo false
    return
  fi
  version=${BASH_REMATCH[1]}
  pages=$(gh api --paginate "repos/$repository/releases?per_page=100") \
    || die "cannot list the releases of $repository"
  while IFS=$'\t' read -r other _ _; do
    [[ "$other" =~ ^v([0-9]+\.[0-9]+\.[0-9]+)$ ]] || continue
    other=${BASH_REMATCH[1]}
    if [ "$other" != "$version" ] \
      && [ "$(printf '%s\n%s\n' "$other" "$version" | sort -V | tail -n 1)" = "$other" ]; then
      echo false
      return
    fi
  done < <(pages_tsv tag_name,draft,prerelease <<<"$pages" | awk -F'\t' '$2 == "false" && $3 == "false"')
  echo true
}

latest() {
  [ $# = 1 ] || die "usage: latest TAG"
  is_latest "$1"
}

check_flag() {
  case "$1" in true | false) ;; *) die "PRERELEASE must be true or false, not '$1'" ;; esac
}

preflight() {
  [ $# = 1 ] || die "usage: preflight TAG"
  local found
  found=$(releases_for "$1")
  refuse_published "$1" "$found"
  printf 'preflight %s: no published release; %s draft(s) left by an earlier attempt\n' \
    "$1" "$(grep -c . <<<"$found" || true)" >&2
}

draft() {
  [ $# = 4 ] || die "usage: draft TAG DIR NOTES PRERELEASE"
  local tag=$1 dir=$2 notes=$3 prerelease=$4 found id file name
  check_flag "$prerelease"
  [ -d "$dir" ] || die "no directory $dir"
  [ -f "$notes" ] || die "no notes file $notes"
  found=$(releases_for "$tag")
  refuse_published "$tag" "$found"
  while IFS=$'\t' read -r id _; do
    [ -n "$id" ] || continue
    printf 'deleting the draft %s left for %s\n' "$id" "$tag" >&2
    gh api -X DELETE "repos/$repository/releases/$id" >/dev/null \
      || die "cannot delete the draft $id"
  done <<<"$found"
  id=$(gh api -X POST "repos/$repository/releases" -f tag_name="$tag" -f name="$tag" \
    -F body=@"$notes" -F draft=true -F prerelease="$prerelease" -f make_latest=false \
    | python3 -I -c 'import json, sys; release = json.load(sys.stdin); assert release["draft"] is True; print(release["id"])') \
    || die "cannot create the draft release of $tag"
  [[ "$id" =~ ^[0-9]+$ ]] || die "unexpected release id: $id"
  for file in "$dir"/*; do
    name=$(basename "$file")
    [ -f "$file" ] || die "$name is not a regular file"
    [[ "$name" =~ $SAFE_NAME ]] || die "unsafe asset name: $name"
    gh api -X POST "https://uploads.github.com/repos/$repository/releases/$id/assets?name=$name" \
      -H "Content-Type: application/octet-stream" --input "$file" >/dev/null \
      || die "cannot upload $name to the draft $id"
  done
  printf '%s\n' "$id"
}

verify() {
  [ $# = 3 ] || die "usage: verify ID TAG DIR"
  local id=$1 tag=$2 dir=$3 assets asset_id name state expected got bundle
  [[ "$id" =~ ^[0-9]+$ ]] || die "unexpected release id: $id"
  [ -f "$dir/SHA256SUMS" ] || die "no SHA256SUMS in $dir"
  command -v cosign >/dev/null || die "cosign is required"
  work=$(mktemp -d) # global: the EXIT trap outlives this function
  trap 'rm -rf "$work"' EXIT
  mkdir "$work/downloaded"
  assets=$(gh api --paginate "repos/$repository/releases/$id/assets?per_page=100") \
    || die "cannot list the files of the draft $id"
  while IFS=$'\t' read -r asset_id name state; do
    [ -n "$asset_id" ] || continue
    [[ "$name" =~ $SAFE_NAME ]] || die "unexpected file name in the draft: $name"
    [ "$state" = uploaded ] || die "$name is $state in the draft, not uploaded"
    [ ! -e "$work/downloaded/$name" ] || die "$name is twice in the draft"
    gh api -H "Accept: application/octet-stream" "repos/$repository/releases/assets/$asset_id" \
      >"$work/downloaded/$name" || die "cannot download $name from the draft"
  done < <(pages_tsv id,name,state <<<"$assets")

  expected=$(cd "$dir" && find . -maxdepth 1 -type f -printf '%f\n' | sort)
  got=$(cd "$work/downloaded" && find . -maxdepth 1 -type f -printf '%f\n' | sort)
  if [ "$expected" != "$got" ]; then
    die "the draft's files differ from the release bundle: $(diff <(echo "$expected") <(echo "$got") | grep '^[<>]' | tr '\n' ' ')"
  fi
  while IFS= read -r name; do
    cmp -s "$dir/$name" "$work/downloaded/$name" || die "$name in the draft differs from the bundle"
  done <<<"$expected"

  (
    cd "$work/downloaded"
    for bundle in *.sigstore.json; do
      [ -e "$bundle" ] || die "no Sigstore bundle in the draft"
      cosign verify-blob --bundle "$bundle" \
        --certificate-identity "https://github.com/$repository/$WORKFLOW_PATH@refs/tags/$tag" \
        --certificate-oidc-issuer "$ISSUER" --certificate-github-workflow-trigger push \
        "${bundle%.sigstore.json}" >&2 \
        || die "the signature of ${bundle%.sigstore.json} does not verify"
    done
    [ -f SHA256SUMS.sigstore.json ] || die "SHA256SUMS is not signed in the draft"
    sha256sum --strict -c SHA256SUMS >&2 || die "SHA256SUMS does not match the draft's files"
  )
  printf 'draft %s verified: %s files, as built and signed\n' "$id" "$(grep -c . <<<"$expected")" >&2
}

publish() {
  [ $# = 2 ] || die "usage: publish ID PRERELEASE"
  local id=$1 prerelease=$2 latest=false draft_state tag
  [[ "$id" =~ ^[0-9]+$ ]] || die "unexpected release id: $id"
  check_flag "$prerelease"
  tag=$(gh api "repos/$repository/releases/$id" \
    | python3 -I -c 'import json, sys; print(json.load(sys.stdin)["tag_name"])') \
    || die "cannot read the release $id"
  if [ "$prerelease" = false ]; then latest=$(is_latest "$tag"); fi
  gh api -X PATCH "repos/$repository/releases/$id" -F draft=false \
    -F prerelease="$prerelease" -f make_latest="$latest" >/dev/null \
    || die "cannot publish the release $id"
  draft_state=$(gh api "repos/$repository/releases/$id" \
    | python3 -I -c 'import json, sys; print(str(json.load(sys.stdin)["draft"]).lower())')
  [ "$draft_state" = false ] || die "the release $id is still a draft"
  printf 'release %s published (prerelease: %s, latest: %s)\n' "$id" "$prerelease" "$latest" >&2
}

[ $# -ge 1 ] || die "usage: github-release.sh preflight|draft|verify|publish|latest ..."
command=$1
shift
case "$command" in
  preflight | draft | verify | publish | latest) "$command" "$@" ;;
  *) die "unknown command: $command" ;;
esac
