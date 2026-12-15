#!/usr/bin/env bash
# Build the Linux server archive (lot L7-a, decision D-6).
#
#   scripts/server-archive/build.sh [--arch x86_64|aarch64] [--out DIR] [--version LABEL]
#
# Produces DIR/silene-server-<version>-linux-<arch>.tar.gz and refreshes
# DIR/SHA256SUMS over every archive in DIR. The archive holds:
#   - the python-build-standalone runtime pinned in runtime.lock, its
#     SHA-256 checked;
#   - the dependencies of requirements.txt, installed with
#     --require-hashes and binary wheels only, then the project wheel;
#   - the launcher, the systemd unit, install.sh, uninstall.sh, README.md
#     (payload/), LICENSE (Apache-2.0, decision I-27), BUILDINFO and
#     MANIFEST.sha256.
# pip is removed afterwards: nothing is installed on the target.
#
# The build is native: it runs the bundled Python, so --arch must match
# the build machine (CI uses an arm64 runner for aarch64). It needs the
# network (runtime and wheels) and curl, tar, gzip, sha256sum.
#
# Variables: SOURCE_DATE_EPOCH (default: last commit time) fixes every
# mtime in the archive; SILENE_BUILD_CACHE (default build/server-archive/
# cache) keeps the downloaded runtime between builds.
#
# --version overrides the label taken from pyproject.toml, e.g. to build a
# second archive for an upgrade test; the Python package keeps its version.
set -euo pipefail
shopt -s inherit_errexit
export LC_ALL=C

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)

die() {
  printf 'build.sh: %s\n' "$*" >&2
  exit 1
}
log() { printf '== %s\n' "$*"; }

lock_value() {  # key -> value in runtime.lock
  local line
  while IFS= read -r line; do
    case "$line" in "$1="*)
      printf '%s\n' "${line#*=}"
      return
      ;;
    esac
  done <"$HERE/runtime.lock"
  die "runtime.lock has no $1"
}

arch=$(uname -m)
out=$ROOT/dist/server-archive
label=""
while [ $# -gt 0 ]; do
  case "$1" in
    --arch)
      arch=$2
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
    -h | --help)
      sed -n '2,25p' "$0"
      exit 0
      ;;
    *) die "unknown option: $1" ;;
  esac
  shift
done

case "$arch" in
  x86_64 | aarch64) ;;
  *) die "unsupported architecture: $arch (x86_64 or aarch64)" ;;
esac
[ "$arch" = "$(uname -m)" ] || die "native builds only: this machine is $(uname -m), not $arch"

version=$(sed -n 's/^version = "\(.*\)"$/\1/p' "$ROOT/pyproject.toml" | head -n 1)
[ -n "$version" ] || die "no version in pyproject.toml"
label=${label:-$version}
[[ "$label" =~ ^[0-9A-Za-z][0-9A-Za-z._+-]*$ ]] || die "invalid version label: $label"

pbs_release=$(lock_value PBS_RELEASE)
pbs_python=$(lock_value PBS_PYTHON)
pbs_sha256=$(lock_value "PBS_SHA256_$arch")
py_minor=${pbs_python%.*}
runtime_file="cpython-$pbs_python+$pbs_release-$arch-unknown-linux-gnu-install_only_stripped.tar.gz"
runtime_url="https://github.com/astral-sh/python-build-standalone/releases/download/$pbs_release/${runtime_file//+/%2B}"

if [ -z "${SOURCE_DATE_EPOCH:-}" ]; then
  SOURCE_DATE_EPOCH=$(git -C "$ROOT" log -1 --format=%ct 2>/dev/null || echo 0)
fi
export SOURCE_DATE_EPOCH
commit=$(git -C "$ROOT" rev-parse HEAD 2>/dev/null || echo unknown)
if [ "$commit" != unknown ] && [ -n "$(git -C "$ROOT" status --porcelain -- app pyproject.toml requirements.txt scripts/server-archive 2>/dev/null)" ]; then
  commit="$commit-dirty"
fi

name="silene-server-$label-linux-$arch"
cache=${SILENE_BUILD_CACHE:-$ROOT/build/server-archive/cache}
work=$(mktemp -d "${TMPDIR:-/tmp}/silene-server-archive.XXXXXX")
trap 'rm -rf "$work"' EXIT
stage=$work/$name
mkdir -p "$cache" "$out" "$stage"

log "runtime: CPython $pbs_python ($pbs_release, $arch)"
runtime=$cache/$runtime_file
if [ ! -f "$runtime" ] || ! echo "$pbs_sha256  $runtime" | sha256sum --quiet -c -; then
  rm -f "$runtime"
  curl -fsSL --retry 3 -o "$runtime.part" "$runtime_url"
  mv "$runtime.part" "$runtime"
fi
echo "$pbs_sha256  $runtime" | sha256sum --quiet -c - \
  || die "$runtime_file does not match the SHA-256 pinned in runtime.lock"
tar -xzf "$runtime" -C "$stage"
py=$stage/python/bin/python3
[ -x "$py" ] || die "the runtime has no python/bin/python3"

export PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1 PIP_ROOT_USER_ACTION=ignore PYTHONDONTWRITEBYTECODE=1

log "dependencies: requirements.txt (hash-checked wheels)"
"$py" -I -B -m pip install --quiet --no-compile --only-binary=:all: --require-hashes \
  -r "$ROOT/requirements.txt"

log "project wheel"
# Build from a copy: an in-tree setuptools build would leave build/ and
# *.egg-info in the checkout.
mkdir -p "$work/src" "$work/wheels"
tar -C "$ROOT" --exclude=__pycache__ -cf - pyproject.toml README.md LICENSE app | tar -C "$work/src" -xf -
"$py" -I -B -m pip wheel --quiet --no-deps --wheel-dir "$work/wheels" "$work/src"
"$py" -I -B -m pip install --quiet --no-compile --no-deps --no-index "$work/wheels"/silene_api-*.whl
"$py" -I -B -m pip check
# direct_url.json records the temporary wheel path: drop it, the package
# then reads as silene-api==<version>.
site=$stage/python/lib/python$py_minor/site-packages
rm -f "$site"/silene_api-*.dist-info/direct_url.json
sed -i '/direct_url\.json,/d' "$site"/silene_api-*.dist-info/RECORD

mkdir -p "$stage/share"
"$py" -I -B -m pip freeze --exclude pip >"$stage/share/requirements.frozen.txt"

log "trim the runtime"
"$py" -I -B -m pip uninstall --quiet --yes pip
lib=$stage/python/lib
# python/bin keeps the interpreter only: the console scripts pip wrote
# carry the build path in their shebang, and bin/silene replaces them.
find "$stage/python/bin" -mindepth 1 ! -name python ! -name python3 ! -name "python$py_minor" -delete
sed -i '\#^\.\./\.\./\.\./bin/#d' "$site"/*.dist-info/RECORD
rm -rf "$stage/python/include" "$lib/pkgconfig" \
  "$lib/python$py_minor/"{ensurepip,idlelib,tkinter,turtledemo,turtle.py} \
  "$lib/python$py_minor/lib-dynload/"_tkinter*.so \
  "$lib/"tcl* "$lib/"tk* "$lib/"itcl* "$lib/"thread* "$lib/"libtcl*.so "$lib/"libtcl*tk*.so \
  "$stage/python/share/man"
# Bytecode for the stdlib and the packages: the install tree is read-only
# at run time. Hash-based pycs do not depend on mtimes.
# PYTHONHASHSEED=0 orders the frozenset constants the same way every time.
PYTHONHASHSEED=0 "$py" -s -B -m compileall -f -q -j 0 --invalidation-mode checked-hash -s "$stage" \
  -x '/(test|tests|idle_test|lib2to3/tests)/' "$lib/python$py_minor" >/dev/null || true

log "payload"
cp -a "$HERE/payload/." "$stage/"
# Apache-2.0 §4(a): a copy of the license with every redistribution (I-27).
cp "$ROOT/LICENSE" "$stage/LICENSE"
chmod 0755 "$stage/install.sh" "$stage/uninstall.sh" "$stage/bin/silene"
chmod -R go-w "$stage"
cat >"$stage/BUILDINFO" <<EOF
SILENE_VERSION=$label
SILENE_PACKAGE_VERSION=$version
SILENE_ARCH=$arch
SILENE_COMMIT=$commit
SOURCE_DATE_EPOCH=$SOURCE_DATE_EPOCH
PYTHON_VERSION=$pbs_python
PBS_RELEASE=$pbs_release
PBS_ASSET=$runtime_file
PBS_SHA256=$pbs_sha256
REQUIREMENTS_SHA256=$(sha256sum "$ROOT/requirements.txt" | cut -d' ' -f1)
EOF

log "smoke test of the staged tree"
home=$work/home
mkdir -p "$home"
env -i PATH=/usr/bin:/bin SILENE_HOME="$home" "$stage/bin/silene" selfcheck >/dev/null \
  || die "silene selfcheck failed in the staged tree"
env -i PATH=/usr/bin:/bin SILENE_HOME="$home" "$py" -I -B -c 'import app.main' >/dev/null 2>&1 \
  || die "app.main does not import in the staged tree"

(cd "$stage" && find . \( -type f -o -type l \) -print0 | sort -z | xargs -0 sha256sum) >"$work/MANIFEST"
mv "$work/MANIFEST" "$stage/MANIFEST.sha256"

log "archive"
find "$stage" -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +
tar -C "$work" --sort=name --owner=0 --group=0 --numeric-owner \
  --mtime="@$SOURCE_DATE_EPOCH" --format=gnu -cf - "$name" | gzip -n -9 >"$out/$name.tar.gz.part"
mv "$out/$name.tar.gz.part" "$out/$name.tar.gz"
(cd "$out" && sha256sum silene-server-*.tar.gz >SHA256SUMS)

log "done: $out/$name.tar.gz ($(du -h "$out/$name.tar.gz" | cut -f1))"
cat "$out/SHA256SUMS"
