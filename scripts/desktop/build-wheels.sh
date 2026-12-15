#!/usr/bin/env bash
# Build, as wheels, the desktop dependencies PyPI publishes as sdists only.
#
# Briefcase installs an app's requirements with `--only-binary :all:`;
# pywebview depends on proxy-tools, which has no wheel. Its pure-Python
# wheel is built here into build/desktop-wheels, which pyproject.toml's
# `requirement_installer_args` hands to pip as `--find-links`.
set -euo pipefail

cd "$(dirname "$0")/../.."
out=build/desktop-wheels
mkdir -p "$out"
# Pinned: the only release, a pure-Python package.
python -m pip wheel --no-deps --wheel-dir "$out" "proxy-tools==0.1.0"
ls -l "$out"
