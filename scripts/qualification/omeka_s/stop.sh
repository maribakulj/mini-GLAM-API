#!/usr/bin/env bash
# Stop the PHP server of an Omeka S qualification instance started by
# install.sh. MariaDB and the instance directory are left in place.
#
# Usage: scripts/qualification/omeka_s/stop.sh VERSION
set -euo pipefail
VERSION="${1:?usage: $0 VERSION}"
DIR="${SILENE_QUAL_OMEKA_DIR:-${SILENE_QUAL_WORKDIR:-/tmp/silene-qualification}/omeka-$VERSION}"
if [ -f "$DIR/php-server.pid" ] && kill -0 "$(cat "$DIR/php-server.pid")" 2>/dev/null; then
    kill "$(cat "$DIR/php-server.pid")"
    echo "stopped the Omeka S $VERSION PHP server" >&2
else
    echo "no running PHP server for Omeka S $VERSION in $DIR" >&2
fi
rm -f "$DIR/php-server.pid"
