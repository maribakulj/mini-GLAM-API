#!/usr/bin/env bash
# CycloneDX SBOM of a release artefact, with the syft pinned in tools.lock
# (lot L7-c).
#
#   scripts/release/sbom.sh ARTEFACT OUTPUT.cdx.json
#
# ARTEFACT is an OCI archive (silene-image-<v>-linux-<arch>.tar, from
# build-image.sh) or a server archive (silene-server-<v>-linux-<arch>.tar.gz,
# from scripts/server-archive/build.sh), which is unpacked in a temporary
# directory first so that syft sees the bundled runtime and packages.
# SYFT names the binary (default: syft on PATH; install-tools.sh puts the
# pinned one in build/release/tools/bin).
set -euo pipefail
shopt -s inherit_errexit
export LC_ALL=C

die() {
  printf 'sbom.sh: %s\n' "$*" >&2
  exit 1
}

[ $# -eq 2 ] || die "usage: sbom.sh ARTEFACT OUTPUT.cdx.json"
artefact=$1 output=$2
syft=${SYFT:-syft}
command -v "$syft" >/dev/null || die "$syft not found (scripts/release/install-tools.sh)"
[ -f "$artefact" ] || die "$artefact does not exist"
case "$output" in *.cdx.json) ;; *) die "the output must end in .cdx.json" ;; esac

base=$(basename "$artefact")
work=$(mktemp -d "${TMPDIR:-/tmp}/silene-sbom.XXXXXX")
trap 'rm -rf "$work"' EXIT
case "$base" in
  silene-image-*-linux-*.tar)
    stem=${base%.tar}
    name=silene prefix=silene-image-
    source="oci-archive:$artefact"
    ;;
  silene-server-*-linux-*.tar.gz)
    stem=${base%.tar.gz}
    name=silene-server prefix=silene-server-
    tar -xzf "$artefact" -C "$work"
    [ -d "$work/$stem" ] || die "$base does not unpack to $stem/"
    source="dir:$work/$stem"
    ;;
  *) die "unknown artefact: $base" ;;
esac
version=${stem#"$prefix"}
version=${version%-linux-*}

"$syft" scan --quiet "$source" --source-name "$name" --source-version "$version" \
  -o "cyclonedx-json=$output"
printf '== %s: %s\n' "$output" "$("$syft" version | sed -n 's/^Version: *//p' | sed 's/^/syft /')"
