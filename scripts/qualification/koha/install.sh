#!/usr/bin/env bash
# Start a Koha 25.11.11 instance with koha-testing-docker and populate it
# with the Koha projection of silene-synthetic-v1 (lot L5-b).
#
# Usage: scripts/qualification/koha/install.sh marc21|unimarc
#
# See koha.sh for what it does, the pins and the environment.
exec "$(dirname "$0")/koha.sh" install "$@"
