#!/usr/bin/env bash
# Populate the KTD instance with the Koha projection (lot L5-b).
#
# Usage (inside the koha container, as root, by install.sh):
#   bash /silene/setup.sh
#
# /silene holds the projection (project.py) and these scripts. In order:
#   1. setup.sql: preferences, framework rows, codes, patron, OAI sets;
#   2. bulkmarcimport.pl loads records.xml (biblios and their items);
#   3. delete_biblios.pl deletes the records of deleted.txt;
#   4. build_oai_sets.pl fills oai_sets_biblios, deleted records included;
#   5. Zebra is rebuilt, caches flushed, Apache and Koha's daemons
#      restarted (KTD's restart_all).
# A second run is refused: install.sh starts from a fresh instance.
set -euo pipefail

INSTANCE="${KOHA_INSTANCE:-kohadev}"
SHARE=/silene
KOHA=/kohadevbox/koha
LOGS="/var/log/koha/$INSTANCE"
MARKER="/var/lib/koha/$INSTANCE/silene-populated"

log() { printf '[koha-setup] %s\n' "$*" >&2; }
flush_memcached() { echo flush_all > /dev/tcp/memcached/11211; }

if [ -e "$MARKER" ]; then
    log "already populated ($MARKER): start from a fresh instance"
    exit 3
fi

log "preferences, framework, codes, patron and OAI sets (setup.sql)"
koha-mysql "$INSTANCE" < "$SHARE/setup.sql"
# The framework is cached: the import must see the rows just written.
flush_memcached

log "importing records.xml with bulkmarcimport.pl"
koha-shell "$INSTANCE" -c \
    "perl $KOHA/misc/migration_tools/bulkmarcimport.pl -b -m MARCXML --file $SHARE/records.xml -l $LOGS/silene-bulkmarcimport.log" \
    > "$LOGS/silene-bulkmarcimport.out" 2>&1 || {
    tail -n 40 "$LOGS/silene-bulkmarcimport.out" >&2
    exit 1
}
if grep -q "ERROR" "$LOGS/silene-bulkmarcimport.out"; then
    grep "ERROR" "$LOGS/silene-bulkmarcimport.out" | head -n 20 >&2
    log "bulkmarcimport.pl reported errors"
    exit 1
fi

log "deleting the records of deleted.txt"
koha-shell "$INSTANCE" -c "perl $SHARE/delete_biblios.pl $SHARE/deleted.txt" >&2

log "building the OAI sets"
koha-shell "$INSTANCE" -c "perl $KOHA/misc/migration_tools/build_oai_sets.pl -r -v" \
    > "$LOGS/silene-build_oai_sets.out" 2>&1 || {
    tail -n 40 "$LOGS/silene-build_oai_sets.out" >&2
    exit 1
}

log "rebuilding Zebra"
koha-rebuild-zebra -f -v "$INSTANCE" > "$LOGS/silene-rebuild-zebra.out" 2>&1 || {
    tail -n 40 "$LOGS/silene-rebuild-zebra.out" >&2
    exit 1
}

log "flushing caches, restarting Apache and Koha's daemons"
flush_memcached
service apache2 restart >&2
chown -R "$INSTANCE-koha:$INSTANCE-koha" "$LOGS"
service koha-common restart >&2

touch "$MARKER"
log "populated"
