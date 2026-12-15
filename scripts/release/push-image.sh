#!/usr/bin/env bash
# Push a merged multi-platform OCI layout, digests unchanged (lot L7-c).
#
#   scripts/release/push-image.sh LAYOUT REF REPOSITORY TAG [TAG...]
#
# LAYOUT is the directory oci_merge.py wrote, REF the name its index.json
# gives the image index, REPOSITORY e.g. ghcr.io/<owner>/silene or
# localhost:5000/silene. For each TAG: `skopeo copy --all
# --preserve-digests`, which refuses to convert anything, then reads the
# tag back and checks it names the same index digest, and that every
# platform manifest of the index is in the registry. Prints that digest.
#
# Credentials are the engine's (`docker login`; skopeo reads
# ~/.docker/config.json). DEST_TLS_VERIFY=false allows a plain-HTTP
# registry (the local one of the dry run), never needed for ghcr.io.
set -euo pipefail
shopt -s inherit_errexit
export LC_ALL=C

die() {
  printf 'push-image.sh: %s\n' "$*" >&2
  exit 1
}

[ $# -ge 4 ] || die "usage: push-image.sh LAYOUT REF REPOSITORY TAG [TAG...]"
layout=$1 ref=$2 repository=$3
shift 3
command -v skopeo >/dev/null || die "skopeo is required"
[ -f "$layout/index.json" ] || die "$layout is not an OCI layout"
tls=(--dest-tls-verify="${DEST_TLS_VERIFY:-true}")
read_tls=(--tls-verify="${DEST_TLS_VERIFY:-true}")

digest=$(python3 -I -c '
import json, sys
index = json.load(open(sys.argv[1]))
found = [m["digest"] for m in index["manifests"]
         if m.get("annotations", {}).get("org.opencontainers.image.ref.name") == sys.argv[2]]
if len(found) != 1:
    raise SystemExit(f"{len(found)} entries named {sys.argv[2]!r} in {sys.argv[1]}")
print(found[0])' "$layout/index.json" "$ref")
platforms=$(python3 -I -c '
import json, sys
index = json.load(open(sys.argv[1] + "/blobs/sha256/" + sys.argv[2].split(":", 1)[1]))
for m in index["manifests"]:
    print(m["digest"])' "$layout" "$digest")

for tag in "$@"; do
  [[ "$tag" =~ ^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$ ]] || die "invalid tag: $tag"
  printf '== push %s:%s (%s)\n' "$repository" "$tag" "$digest" >&2
  skopeo copy --quiet --all --preserve-digests --retry-times 3 "${tls[@]}" \
    "oci:$layout:$ref" "docker://$repository:$tag"
  remote=sha256:$(skopeo inspect --raw "${read_tls[@]}" "docker://$repository:$tag" | sha256sum | cut -d' ' -f1)
  [ "$remote" = "$digest" ] || die "$repository:$tag names $remote, not $digest"
done
for manifest in $platforms; do
  skopeo inspect --raw "${read_tls[@]}" "docker://$repository@$manifest" >/dev/null \
    || die "$repository@$manifest is missing"
done
printf '%s\n' "$digest"
