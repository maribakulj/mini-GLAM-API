#!/usr/bin/env bash
# Stop the PHP server of the PMB qualification instance (see pmb.sh).
exec "$(dirname "$0")/pmb.sh" stop "$@"
