#!/usr/bin/env bash
# Start a local MariaDB for the Omeka S qualification harness, without
# systemd (sandboxes, developer machines). GitHub Actions does not use this
# script: the workflow runs the `mariadb:11.4` service container instead.
#
# Usage: scripts/qualification/omeka_s/mariadb_local.sh
#
# Installs `mariadb-server` with apt when it is missing (needs root),
# starts `mariadbd` detached from the calling shell and waits until it
# answers. Idempotent: a running server is left alone.
set -euo pipefail

log() { printf '[mariadb_local] %s\n' "$*" >&2; }

if ! command -v mariadbd >/dev/null 2>&1; then
    log "mariadb-server missing: installing it with apt"
    if [ "$(id -u)" -ne 0 ]; then
        log "not root: install mariadb-server yourself" && exit 1
    fi
    apt-get install -y mariadb-server >/dev/null \
        || { apt-get update >/dev/null && apt-get install -y mariadb-server >/dev/null; }
fi

if mariadb-admin ping >/dev/null 2>&1; then
    log "MariaDB already running"
    exit 0
fi

install -d -o mysql -g mysql /run/mysqld
log_file="${SILENE_QUAL_MARIADB_LOG:-/tmp/silene-qualification-mariadb.log}"
# setsid + nohup: the server survives the shell that started it.
setsid nohup mariadbd --user=mysql >"$log_file" 2>&1 < /dev/null &

for _ in $(seq 1 60); do
    if mariadb-admin ping >/dev/null 2>&1; then
        log "MariaDB is up (log: $log_file)"
        exit 0
    fi
    sleep 1
done
log "MariaDB did not start; see $log_file"
exit 1
