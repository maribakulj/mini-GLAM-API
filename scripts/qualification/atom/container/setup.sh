#!/usr/bin/env bash
# Populate the AtoM instance with the AtoM projection (lot L5-f).
#
# Usage (inside the atom container, by atom.sh install):
#   bash /silene/setup.sh import   AtoM's installation, arOaiPlugin, the CSV
#   bash /silene/setup.sh index    the search index and the caches, once
#                                  atom.sh has run setup.sql through MySQL
#
# /silene holds the projection (project.py) and these scripts. import:
#   1. tools:install: the database, the search index, the site (its base
#      URL is the one Silene reads, http://127.0.0.1:63001) and an
#      administrator; no demo data;
#   2. tools:atom-plugins add arOaiPlugin: AtoM's own way to enable a
#      plugin (the setting is a serialized PHP array, not one SQL value);
#   3. csv:import of descriptions.csv, keymap source silene-synthetic-v1.
# A second import is refused: atom.sh starts from a fresh instance.
set -euo pipefail

SHARE=/silene
ATOM=/atom/src
MARKER="$ATOM/log/silene-populated"

log() { printf '[atom-setup] %s\n' "$*" >&2; }
# The CLI tasks load every translation catalogue (tools:install's fixtures):
# PHP's 512 MB limit of the image is not enough, as AtoM's documentation says.
symfony() { php -d memory_limit=-1 "$ATOM/symfony" "$@"; }

case "${1:-}" in
    import)
        if [ -e "$MARKER" ]; then
            log "already populated ($MARKER): start from a fresh instance"
            exit 3
        fi
        log "tools:install"
        symfony tools:install --no-confirmation \
            --database-host=percona --database-port=3306 --database-name=atom \
            --database-user="${ATOM_MYSQL_USERNAME:?}" --database-password="${ATOM_MYSQL_PASSWORD:?}" \
            --search-host=elasticsearch --search-port=9200 --search-index=atom \
            --site-title="Silene qualification (AtoM)" \
            --site-description="silene-synthetic-v1, AtoM projection" \
            --site-base-url="${SILENE_SITE_URL:?}" \
            --admin-email="${SILENE_ADMIN_EMAIL:?}" --admin-username="${SILENE_ADMIN_USER:?}" \
            --admin-password="${SILENE_ADMIN_PASSWORD:?}"
        log "arOaiPlugin"
        symfony tools:atom-plugins add arOaiPlugin
        log "csv:import descriptions.csv"
        symfony csv:import "$SHARE/descriptions.csv" --source-name=silene-synthetic-v1 \
            --no-confirmation
        mkdir -p "$(dirname "$MARKER")"
        date -u +%Y-%m-%dT%H:%M:%SZ > "$MARKER"
        ;;
    index)
        log "search:populate, caches"
        symfony search:populate
        symfony cc
        echo flush_all > /dev/tcp/memcached/11211
        ;;
    *)
        printf 'usage: setup.sh import|index\n' >&2
        exit 2
        ;;
esac
