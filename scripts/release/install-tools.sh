#!/usr/bin/env bash
# Install the pinned release tools (lot L7-c) into DIR/bin.
#
#   scripts/release/install-tools.sh [DIR] [syft] [cosign]
#
# DIR defaults to build/release/tools; with no tool named, both are
# installed. Each download is checked against the SHA-256 pinned in
# tools.lock before it is unpacked or run; an existing binary is kept only
# when its version matches the lock. Prints DIR/bin, to put on PATH.
# Linux amd64 or arm64; needs curl, tar and sha256sum.
set -euo pipefail
shopt -s inherit_errexit
export LC_ALL=C

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)

die() {
  printf 'install-tools.sh: %s\n' "$*" >&2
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

dir=${1:-$ROOT/build/release/tools}
shift || true
tools=("$@")
[ ${#tools[@]} -gt 0 ] || tools=(syft cosign)

case "$(uname -s)-$(uname -m)" in
  Linux-x86_64) arch=amd64 ;;
  Linux-aarch64 | Linux-arm64) arch=arm64 ;;
  *) die "unsupported platform: $(uname -s) $(uname -m) (Linux amd64 or arm64)" ;;
esac

mkdir -p "$dir/bin" "$dir/cache"

fetch() {  # url, file, sha256
  if [ ! -f "$2" ] || ! echo "$3  $2" | sha256sum --quiet -c - 2>/dev/null; then
    rm -f "$2"
    curl -fsSL --retry 3 -o "$2.part" "$1"
    mv "$2.part" "$2"
  fi
  echo "$3  $2" | sha256sum --quiet -c - || die "$(basename "$2") does not match the SHA-256 pinned in tools.lock"
}

install_syft() {
  local version sha file
  version=$(lock_value SYFT_VERSION)
  sha=$(lock_value "SYFT_SHA256_$arch")
  if [ -x "$dir/bin/syft" ] && "$dir/bin/syft" version 2>/dev/null | grep -qE "^Version: +$version$"; then
    return
  fi
  file="$dir/cache/syft_${version}_linux_$arch.tar.gz"
  fetch "https://github.com/anchore/syft/releases/download/v$version/syft_${version}_linux_$arch.tar.gz" "$file" "$sha"
  tar -xzf "$file" -C "$dir/bin" syft
  "$dir/bin/syft" version | grep -qE "^Version: +$version$" || die "syft does not report version $version"
}

install_cosign() {
  local version sha file
  version=$(lock_value COSIGN_VERSION)
  sha=$(lock_value "COSIGN_SHA256_$arch")
  if [ -x "$dir/bin/cosign" ] && "$dir/bin/cosign" version 2>/dev/null | grep -qE "^GitVersion: +v$version$"; then
    return
  fi
  file="$dir/cache/cosign-linux-$arch-$version"
  fetch "https://github.com/sigstore/cosign/releases/download/v$version/cosign-linux-$arch" "$file" "$sha"
  install -m 0755 "$file" "$dir/bin/cosign"
  "$dir/bin/cosign" version 2>/dev/null | grep -qE "^GitVersion: +v$version$" || die "cosign does not report version $version"
}

for tool in "${tools[@]}"; do
  case "$tool" in
    syft) install_syft ;;
    cosign) install_cosign ;;
    *) die "unknown tool: $tool (syft or cosign)" ;;
  esac
done
printf '%s\n' "$dir/bin"
