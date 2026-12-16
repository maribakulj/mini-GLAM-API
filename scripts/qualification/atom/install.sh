#!/usr/bin/env bash
# Start an AtoM 2.10.2 instance and populate it with the AtoM projection of
# silene-synthetic-v1 (lot L5-f).
#
# Usage: scripts/qualification/atom/install.sh
#
# See atom.sh for what it does, the pins and the environment.
exec "$(dirname "$0")/atom.sh" install "$@"
