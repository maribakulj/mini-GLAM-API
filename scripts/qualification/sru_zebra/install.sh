#!/usr/bin/env bash
# Build and start a Zebra SRU server for qualification (lot L5-a, I-40).
#
# Usage: scripts/qualification/sru_zebra/install.sh
#
# Needs Zebra 2.2.7 and YAZ 5.34 (Ubuntu 24.04: apt packages
# idzebra-2.0-utils, idzebra-2.0-common, libidzebra-2.0-mod-dom and yaz at
# the versions the workflow pins; idzebra-2.0-common, only recommended by
# the utils, holds the attribute sets conf/zebra.cfg reads). No Docker, no
# download.
#
# What it does, from scratch each time:
#   1. copies conf/ into the instance directory;
#   2. projects silene-synthetic-v1 into two MARCXML databases with
#      project.py: `public` (the dataset's public records) and `autre`
#      (its private records, canaries included);
#   3. indexes both into one Zebra register (shadow register, so the
#      tests can withdraw a record while the server runs);
#   4. starts zebrasrv, detached, on 127.0.0.1 with two listeners: PORT
#      describes itself in its explain, BARE_PORT has no explain record;
#   5. waits for the explain and writes instance.env, the variables the
#      qualification suite reads.
#
# Environment:
#   SILENE_QUAL_WORKDIR     parent directory (default /tmp/silene-qualification)
#   SILENE_QUAL_SRU_DIR     instance directory (default $WORKDIR/sru-zebra)
#   SILENE_QUAL_SRU_PORT    SRU port with an explain record (default 8210)
#   SILENE_QUAL_SRU_BARE_PORT  SRU port without one (default 8211)
#   SILENE_QUAL_DATASET     silene-synthetic-v1.json (generated with seed
#                           20261214 into the instance directory if unset)
set -euo pipefail

ZEBRA_VERSION="2.2.7"
YAZ_VERSION="5.34.0"
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(git -C "$HERE" rev-parse --show-toplevel 2>/dev/null || (cd "$HERE/../../.." && pwd))"
WORKDIR="${SILENE_QUAL_WORKDIR:-/tmp/silene-qualification}"
DIR="${SILENE_QUAL_SRU_DIR:-$WORKDIR/sru-zebra}"
PORT="${SILENE_QUAL_SRU_PORT:-8210}"
BARE_PORT="${SILENE_QUAL_SRU_BARE_PORT:-8211}"
PYTHON="${PYTHON:-python3}"

log() { printf '[sru-zebra] %s\n' "$*" >&2; }

case "$DIR" in
    "$ROOT"*)
        log "refusing to build inside the repository: $DIR"
        exit 2
        ;;
esac

for tool in zebraidx zebrasrv curl; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        log "$tool is missing (apt: idzebra-2.0-utils idzebra-2.0-common libidzebra-2.0-mod-dom yaz)"
        exit 2
    fi
done
# Without the attribute sets (bib1.att, default.idx...), zebrasrv answers
# the explain but every searchRetrieve with info:http/404.
if [ ! -f /usr/share/idzebra-2.0/tab/bib1.att ]; then
    log "/usr/share/idzebra-2.0/tab/bib1.att is missing (apt: idzebra-2.0-common)"
    exit 2
fi
found_zebra="$(zebraidx -V 2>&1 | head -n 1)"
if [ "$found_zebra" != "Zebra $ZEBRA_VERSION" ]; then
    log "expected Zebra $ZEBRA_VERSION, found: $found_zebra"
    exit 2
fi
found_yaz="$(zebrasrv -V 2>&1 | sed -n 's/^YAZ version: \([0-9.]*\).*/\1/p' | head -n 1)"
if [ -n "$found_yaz" ] && [ "$found_yaz" != "$YAZ_VERSION" ]; then
    log "expected YAZ $YAZ_VERSION, found: $found_yaz"
    exit 2
fi

# A server left by an earlier run is stopped first: the register is rebuilt.
"$HERE/stop.sh" >/dev/null 2>&1 || true
rm -rf "$DIR/register" "$DIR/shadow" "$DIR/lock" "$DIR/tmp" "$DIR/records"
mkdir -p "$DIR/register" "$DIR/shadow" "$DIR/lock" "$DIR/tmp"
cp "$HERE/conf/zebra.cfg" "$HERE/conf/dom-config.xml" "$HERE/conf/index.xsl" \
    "$HERE/conf/marc2dc.xsl" "$HERE/conf/cql2pqf.txt" "$DIR/"
sed -e "s|@PORT@|$PORT|g" -e "s|@BARE_PORT@|$BARE_PORT|g" -e "s|@DIR@|$DIR|g" \
    "$HERE/conf/yazgfs.xml.in" > "$DIR/yazgfs.xml"

DATASET="${SILENE_QUAL_DATASET:-}"
if [ -z "$DATASET" ]; then
    DATASET="$DIR/silene-synthetic-v1.json"
    log "generating silene-synthetic-v1 (seed 20261214)"
    "$PYTHON" "$ROOT/scripts/qualification/make_dataset.py" --seed 20261214 --out "$DATASET"
fi
"$PYTHON" "$HERE/project.py" --dataset "$DATASET" --out "$DIR/records"

log "indexing the databases public and autre"
(
    cd "$DIR"
    zebraidx -c zebra.cfg -v warn init
    zebraidx -c zebra.cfg -v warn -d public update records/public
    zebraidx -c zebra.cfg -v warn -d autre update records/autre
    zebraidx -c zebra.cfg -v warn commit
) 2> "$DIR/zebraidx.log" || {
    cat "$DIR/zebraidx.log" >&2
    exit 1
}

log "starting zebrasrv on 127.0.0.1:$PORT and :$BARE_PORT"
(cd "$DIR" && zebrasrv -f yazgfs.xml -l "$DIR/zebrasrv.log" -p "$DIR/zebrasrv.pid" -D)

URL="http://127.0.0.1:$PORT/public"
for _ in $(seq 1 50); do
    if curl --silent --fail --max-time 2 "$URL?operation=explain&version=1.2" 2>/dev/null \
        | grep -q "explainResponse"; then
        break
    fi
    sleep 0.2
done
if ! curl --silent --fail --max-time 2 "$URL?operation=explain&version=1.2" | grep -q "serverInfo"; then
    log "zebrasrv did not answer explain on $URL"
    tail -n 20 "$DIR/zebrasrv.log" >&2 || true
    exit 1
fi

cat > "$DIR/instance.env" <<EOF
SILENE_QUAL_SRU_URL=$URL
SILENE_QUAL_SRU_OTHER_URL=http://127.0.0.1:$PORT/autre
SILENE_QUAL_SRU_BARE_URL=http://127.0.0.1:$BARE_PORT/public
SILENE_QUAL_SRU_DIR=$DIR
SILENE_QUAL_SRU_VERSION=$ZEBRA_VERSION
SILENE_QUAL_SRU_PROJECTION=$DIR/records/projection.json
SILENE_QUAL_DATASET=$DATASET
EOF
log "ready: $URL (instance.env in $DIR)"
echo "$URL"
