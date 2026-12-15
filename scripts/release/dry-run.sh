#!/usr/bin/env bash
# Local release dry run (lot L7-c): what release.yml builds and checks,
# for this machine's architecture only, published and signed nowhere.
#
#   scripts/release/dry-run.sh [--e2e] [--no-registry]     (make release-dry-run)
#
#  1. the pinned syft (install-tools.sh, SHA-256 checked);
#  2. the OCI image (build-image.sh), loaded as silene:release-candidate,
#     and `silene selfcheck` in it without network;
#  3. the server archive (scripts/server-archive/build.sh);
#  4. a CycloneDX SBOM of each (sbom.sh);
#  5. the image index merged by digest (oci_merge.py) and pushed to a
#     throwaway registry on 127.0.0.1:5000, read back by digest
#     (push-image.sh), unless --no-registry;
#  6. build/release/bundle: archive, SBOMs and SHA256SUMS, verified by
#     bundle.py and `sha256sum -c`;
#  7. with --e2e, scripts/docker-e2e.sh on the release candidate.
#
# Needs docker (buildx), skopeo, curl, python3; the server archive and the
# image builds need the network. Output under build/release (git-ignored).
# Variables: REGISTRY_IMAGE (default the pinned registry:3.0.0),
# BUILDER and BUILD_CA (build-image.sh), E2E_BUILD_CA (docker-e2e.sh),
# SILENE_BUILD_CACHE (build.sh).
set -euo pipefail
shopt -s inherit_errexit
export LC_ALL=C

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)
OUT=$ROOT/build/release
REGISTRY_IMAGE=${REGISTRY_IMAGE:-registry:3.0.0@sha256:6c5666b861f3505b116bb9aa9b25175e71210414bd010d92035ff64018f9457e}

die() {
  printf 'dry-run.sh: %s\n' "$*" >&2
  exit 1
}
log() { printf '\n== %s\n' "$*"; }

e2e=no
registry=yes
for arg in "$@"; do
  case "$arg" in
    --e2e) e2e=yes ;;
    --no-registry) registry=no ;;
    -h | --help)
      sed -n '2,24p' "$0"
      exit 0
      ;;
    *) die "unknown option: $arg" ;;
  esac
done

for tool in docker skopeo curl python3 sha256sum; do
  command -v "$tool" >/dev/null || die "$tool is required"
done
case "$(uname -m)" in
  x86_64) arch=x86_64 platform=linux/amd64 ;;
  aarch64) arch=aarch64 platform=linux/arm64 ;;
  *) die "unsupported architecture: $(uname -m)" ;;
esac
version=$(sed -n 's/^version = "\(.*\)"$/\1/p' "$ROOT/pyproject.toml" | head -n 1)
rm -rf "$OUT/image" "$OUT/archives" "$OUT/layout" "$OUT/bundle"
mkdir -p "$OUT"

log "1. tools"
bin=$("$HERE/install-tools.sh" "$OUT/tools" syft)
export SYFT="$bin/syft"

log "2. image ($platform)"
"$HERE/build-image.sh" --platform "$platform" --out "$OUT/image" --load silene:release-candidate
image_tar=$(echo "$OUT"/image/silene-image-"$version"-linux-*.tar)
docker run --rm --network none silene:release-candidate silene selfcheck >/dev/null \
  || die "silene selfcheck failed in the image"

log "3. server archive ($arch)"
"$ROOT/scripts/server-archive/build.sh" --arch "$arch" --out "$OUT/archives"
archive=$OUT/archives/silene-server-$version-linux-$arch.tar.gz

log "4. SBOMs"
mkdir -p "$OUT/bundle"
"$HERE/sbom.sh" "$image_tar" "$OUT/bundle/$(basename "$image_tar" .tar).cdx.json"
"$HERE/sbom.sh" "$archive" "$OUT/bundle/$(basename "$archive" .tar.gz).cdx.json"

if [ "$registry" = yes ]; then
  log "5. image index by digest, pushed to a throwaway registry"
  python3 -I "$HERE/oci_merge.py" --out "$OUT/layout" --ref "$version" \
    --annotation "org.opencontainers.image.version=$version" "$image_tar" | tee "$OUT/index.json"
  name=silene-release-dry-run-$$
  docker run -d --name "$name" -p 127.0.0.1:5000:5000 "$REGISTRY_IMAGE" >/dev/null
  trap 'docker rm -f "$name" >/dev/null 2>&1 || true' EXIT
  for _ in $(seq 1 30); do
    if curl -fs -o /dev/null http://127.0.0.1:5000/v2/; then break; fi
    sleep 1
  done
  digest=$(DEST_TLS_VERIFY=false "$HERE/push-image.sh" "$OUT/layout" "$version" localhost:5000/silene "$version")
  grep -q "\"index_digest\": \"$digest\"" "$OUT/index.json" || die "pushed index $digest is not the merged one"
else
  log "5. skipped (--no-registry): the index is not merged nor pushed"
fi

log "6. bundle"
cp "$archive" "$OUT/bundle/"
python3 -I "$HERE/bundle.py" sums "$OUT/bundle"
python3 -I "$HERE/bundle.py" verify "$OUT/bundle"
(cd "$OUT/bundle" && sha256sum --strict -c SHA256SUMS)

if [ "$e2e" = yes ]; then
  log "7. docker-e2e on the release candidate"
  IMAGE=silene:release-candidate "$ROOT/scripts/docker-e2e.sh"
fi
log "dry run done: $OUT/bundle (nothing published, nothing signed)"
