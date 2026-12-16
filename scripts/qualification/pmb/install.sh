#!/usr/bin/env bash
# Start a PMB 8.1 qualification instance (see pmb.sh).
exec "$(dirname "$0")/pmb.sh" install "$@"
