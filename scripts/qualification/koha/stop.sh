#!/usr/bin/env bash
# Remove the Koha instance install.sh started: its containers, volumes and
# network (the database goes with them). The instance directory stays.
#
# Usage: scripts/qualification/koha/stop.sh marc21|unimarc
exec "$(dirname "$0")/koha.sh" stop "$@"
