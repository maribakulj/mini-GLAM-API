#!/usr/bin/env bash
# Remove the CollectiveAccess qualification instance (see ca.sh).
exec "$(dirname "$0")/ca.sh" stop "$@"
