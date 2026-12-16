#!/usr/bin/env bash
# Remove the AtoM instance install.sh started: its containers, volumes and
# network (the database and the index go with them). The instance
# directory stays.
#
# Usage: scripts/qualification/atom/stop.sh
exec "$(dirname "$0")/atom.sh" stop "$@"
