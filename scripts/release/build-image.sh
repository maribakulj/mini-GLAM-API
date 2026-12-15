#!/usr/bin/env bash
# Build the OCI image for one platform, natively (lot L7-c).
#
#   scripts/release/build-image.sh --platform linux/amd64|linux/arm64 \
#       [--out DIR] [--version LABEL] [--load TAG]
#
# Writes DIR/silene-image-<version>-linux-<arch>.tar, an OCI archive with
# one image manifest (no BuildKit attestations: provenance and SBOM are
# made by the release workflow), the OCI labels source/revision/version,
# and timestamps clamped to SOURCE_DATE_EPOCH (default: last commit time).
# --load TAG also copies it into the local Docker engine (skopeo) for
# docker-e2e and smoke tests. The platform must be the machine's: CI builds
# arm64 on the ubuntu-24.04-arm runner, never under emulation.
#
# The builder is a docker-container BuildKit pinned in tools.lock
# (BUILDKIT_IMAGE). BUILDER=default uses the engine's own builder instead
# (needs the containerd image store for OCI output), e.g. on a workstation
# whose registry access goes through a proxy; BUILD_CA=<pem> trusts that
# proxy's CA during the build (the shipped Dockerfile is not modified).
set -euo pipefail
shopt -s inherit_errexit
export LC_ALL=C

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)

die() {
  printf 'build-image.sh: %s\n' "$*" >&2
  exit 1
}

lock_value() {  # key -> value in tools.lock
  local line
  while IFS= read -r line; do
    case "$line" in "$1="*)
      printf '%s\n' "${line#*=}"
      return
      ;;
    esac
  done <"$HERE/tools.lock"
  die "tools.lock has no $1"
}

platform=""
out=$ROOT/dist/image
label=""
load=""
while [ $# -gt 0 ]; do
  case "$1" in
    --platform)
      platform=$2
      shift
      ;;
    --out)
      out=$2
      shift
      ;;
    --version)
      label=$2
      shift
      ;;
    --load)
      load=$2
      shift
      ;;
    -h | --help)
      sed -n '2,20p' "$0"
      exit 0
      ;;
    *) die "unknown option: $1" ;;
  esac
  shift
done

case "$platform" in
  linux/amd64) arch=amd64 native=x86_64 ;;
  linux/arm64) arch=arm64 native=aarch64 ;;
  *) die "--platform linux/amd64 or linux/arm64 expected, got '${platform}'" ;;
esac
[ "$(uname -m)" = "$native" ] || die "native builds only: this machine is $(uname -m), not $native"

version=$(sed -n 's/^version = "\(.*\)"$/\1/p' "$ROOT/pyproject.toml" | head -n 1)
label=${label:-$version}
[[ "$label" =~ ^[0-9A-Za-z][0-9A-Za-z._+-]*$ ]] || die "invalid version label: $label"
if [ -z "${SOURCE_DATE_EPOCH:-}" ]; then
  SOURCE_DATE_EPOCH=$(git -C "$ROOT" log -1 --format=%ct 2>/dev/null || echo 0)
fi
export SOURCE_DATE_EPOCH
revision=$(git -C "$ROOT" rev-parse HEAD 2>/dev/null || echo unknown)
source_url=${SOURCE_URL:-https://github.com/${GITHUB_REPOSITORY:-maribakulj/mini-GLAM-API}}

builder=${BUILDER:-silene-release}
if [ "$builder" != default ] && ! docker buildx inspect "$builder" >/dev/null 2>&1; then
  docker buildx create --name "$builder" --driver docker-container \
    --driver-opt "image=$(lock_value BUILDKIT_IMAGE)" >/dev/null
fi

work=$(mktemp -d "${TMPDIR:-/tmp}/silene-image.XXXXXX")
trap 'rm -rf "$work"' EXIT
dockerfile=$ROOT/Dockerfile
extra=()
if [ -n "${BUILD_CA:-}" ]; then
  dockerfile=$work/Dockerfile
  awk '{print} /^FROM /{print "COPY --from=buildca ca.pem /usr/local/share/ca-certificates/build.crt"; print "ENV PIP_CERT=/usr/local/share/ca-certificates/build.crt SSL_CERT_FILE=/usr/local/share/ca-certificates/build.crt"}' \
    "$ROOT/Dockerfile" >"$dockerfile"
  mkdir -p "$work/ca" && cp "$BUILD_CA" "$work/ca/ca.pem"
  extra+=(--build-context "buildca=$work/ca" --network host)
  for var in HTTP_PROXY HTTPS_PROXY NO_PROXY http_proxy https_proxy no_proxy; do
    if [ -n "${!var:-}" ]; then extra+=(--build-arg "$var=${!var}"); fi
  done
fi

mkdir -p "$out"
name="silene-image-$label-linux-$arch"
printf '== build %s (%s, SOURCE_DATE_EPOCH=%s, builder %s)\n' "$name" "$platform" "$SOURCE_DATE_EPOCH" "$builder"
docker buildx build --builder "$builder" --platform "$platform" \
  --provenance=false --sbom=false \
  --build-arg "SOURCE_DATE_EPOCH=$SOURCE_DATE_EPOCH" \
  --label "org.opencontainers.image.title=Silene" \
  --label "org.opencontainers.image.source=$source_url" \
  --label "org.opencontainers.image.revision=$revision" \
  --label "org.opencontainers.image.version=$label" \
  --label "org.opencontainers.image.licenses=Apache-2.0" \
  --output "type=oci,dest=$out/$name.tar.part,rewrite-timestamp=true" \
  -f "$dockerfile" "${extra[@]}" "$ROOT"
mv "$out/$name.tar.part" "$out/$name.tar"

if [ -n "$load" ]; then
  command -v skopeo >/dev/null || die "--load needs skopeo"
  skopeo copy --quiet "oci-archive:$out/$name.tar" "docker-daemon:$load"
  [ "$(docker image inspect --format '{{.Architecture}}' "$load")" = "$arch" ] \
    || die "$load is not a $arch image"
fi
printf '== done: %s (%s)\n' "$out/$name.tar" "$(du -h "$out/$name.tar" | cut -f1)"
