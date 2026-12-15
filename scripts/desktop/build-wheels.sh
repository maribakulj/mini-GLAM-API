#!/usr/bin/env bash
# Build, as wheels, the desktop dependencies PyPI publishes as sdists only.
#
# Briefcase installs an app's requirements with `--only-binary :all:`;
# pywebview depends on proxy-tools, which has no wheel. Its pure-Python
# wheel is built here into build/desktop-wheels, which pyproject.toml's
# `requirement_installer_args` hands to pip as `--find-links`.
#
# The sdist is pinned by SHA-256 (sdist-requirements.txt) and built
# without build isolation, with the setuptools and wheel pinned in
# briefcase-requirements.txt: nothing is fetched at build time that a
# hash does not cover. Install that file first.
set -euo pipefail

cd "$(dirname "$0")/../.."
out=build/desktop-wheels
mkdir -p "$out"
python -m pip wheel --no-deps --no-build-isolation --require-hashes --no-binary proxy-tools \
  --wheel-dir "$out" -r scripts/desktop/sdist-requirements.txt
ls -l "$out"
