#!/usr/bin/env bash
# Start a CollectiveAccess 2.0.12 qualification instance (see ca.sh).
exec "$(dirname "$0")/ca.sh" install "$@"
