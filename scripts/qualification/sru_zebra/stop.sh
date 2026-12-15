#!/usr/bin/env bash
# Stop the zebrasrv started by install.sh. The instance directory stays.
#
# Usage: scripts/qualification/sru_zebra/stop.sh
set -euo pipefail
WORKDIR="${SILENE_QUAL_WORKDIR:-/tmp/silene-qualification}"
DIR="${SILENE_QUAL_SRU_DIR:-$WORKDIR/sru-zebra}"
PIDFILE="$DIR/zebrasrv.pid"
if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
    kill "$(cat "$PIDFILE")"
    for _ in $(seq 1 25); do
        kill -0 "$(cat "$PIDFILE")" 2>/dev/null || break
        sleep 0.2
    done
    echo "stopped the Zebra SRU server of $DIR" >&2
else
    echo "no running Zebra SRU server in $DIR" >&2
fi
rm -f "$PIDFILE"
