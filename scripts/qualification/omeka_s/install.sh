#!/usr/bin/env bash
# Install a real Omeka S instance for qualification (decision D-5).
#
# Usage: scripts/qualification/omeka_s/install.sh VERSION
#        VERSION is 4.2.1 or 4.1.1 (each pinned below by SHA-256).
#
# What it does, idempotently where it can:
#   1. downloads the official release archive and checks its SHA-256;
#   2. unpacks it and writes config/database.ini for MariaDB;
#   3. creates the database and its user (MariaDB admin access needed);
#   4. starts `php -S 127.0.0.1:PORT` with a router script (Omeka S needs
#      URL rewriting: everything that is not a real file goes to index.php),
#      detached so it outlives this shell;
#   5. installs Omeka S by a scripted POST to /install (no CSRF token on
#      that form: Omeka removes it on purpose);
#   6. inserts a bootstrap API key in SQL, used by populate.py only. Silene
#      itself reads the instance anonymously.
#
# Everything lives under $SILENE_QUAL_OMEKA_DIR, by default
# ${SILENE_QUAL_WORKDIR:-/tmp/silene-qualification}/omeka-VERSION; never
# inside the repository. Credentials go to credentials.json in that
# directory (mode 600): they are throwaway values for a local test
# instance, not secrets of any real deployment.
#
# Environment:
#   SILENE_QUAL_WORKDIR          parent directory (default /tmp/silene-qualification)
#   SILENE_QUAL_OMEKA_DIR        instance directory (default $WORKDIR/omeka-VERSION)
#   SILENE_QUAL_OMEKA_PORT       HTTP port (default 8421 for 4.2.1, 8411 for 4.1.1)
#   SILENE_QUAL_DB_HOST          MariaDB host (default 127.0.0.1)
#   SILENE_QUAL_DB_PORT          MariaDB port (default 3306)
#   SILENE_QUAL_DB_ROOT_USER     MariaDB admin user (default root)
#   SILENE_QUAL_DB_ROOT_PASSWORD MariaDB admin password; empty means root over
#                                the local socket (sandbox), set in CI
#   SILENE_QUAL_DB_NAME          database (default omeka_s_<version with _>)
#   SILENE_QUAL_DB_USER          database user (default silene_qual)
#   SILENE_QUAL_DB_PASSWORD      database user password (default silene-qual)
set -euo pipefail

VERSION="${1:-}"
case "$VERSION" in
    4.2.1)
        SHA256="cc27d1c7aca0209523d19aa285f4a08e29e34950dcc446951a7c1311de348e82"
        DEFAULT_PORT=8421
        ;;
    4.1.1)
        SHA256="b53c9eeb5e8479c6991de3c47197abac59be577884e7224f92f87758f2f14f7f"
        DEFAULT_PORT=8411
        ;;
    *)
        echo "usage: $0 4.2.1|4.1.1" >&2
        exit 2
        ;;
esac

log() { printf '[omeka-s %s] %s\n' "$VERSION" "$*" >&2; }

WORKDIR="${SILENE_QUAL_WORKDIR:-/tmp/silene-qualification}"
DIR="${SILENE_QUAL_OMEKA_DIR:-$WORKDIR/omeka-$VERSION}"
PORT="${SILENE_QUAL_OMEKA_PORT:-$DEFAULT_PORT}"
DB_HOST="${SILENE_QUAL_DB_HOST:-127.0.0.1}"
DB_PORT="${SILENE_QUAL_DB_PORT:-3306}"
DB_ROOT_USER="${SILENE_QUAL_DB_ROOT_USER:-root}"
DB_ROOT_PASSWORD="${SILENE_QUAL_DB_ROOT_PASSWORD:-}"
DB_NAME="${SILENE_QUAL_DB_NAME:-omeka_s_${VERSION//./_}}"
DB_USER="${SILENE_QUAL_DB_USER:-silene_qual}"
DB_PASSWORD="${SILENE_QUAL_DB_PASSWORD:-silene-qual}"
URL="http://127.0.0.1:$PORT"
URL_ZIP="https://github.com/omeka/omeka-s/releases/download/v$VERSION/omeka-s-$VERSION.zip"
ZIP="$DIR/omeka-s-$VERSION.zip"
DOCROOT="$DIR/omeka-s"
CREDENTIALS="$DIR/credentials.json"

case "$DIR" in
    "$(git -C "$(dirname "$0")" rev-parse --show-toplevel 2>/dev/null || echo /nonexistent)"*)
        log "refusing to install inside the repository: $DIR"
        exit 2
        ;;
esac

mkdir -p "$DIR"

# --- 1. archive ------------------------------------------------------------
if [ ! -f "$ZIP" ] || ! echo "$SHA256  $ZIP" | sha256sum --check --status; then
    log "downloading $URL_ZIP"
    curl -fsSL --retry 3 -o "$ZIP.part" "$URL_ZIP"
    mv "$ZIP.part" "$ZIP"
fi
if ! echo "$SHA256  $ZIP" | sha256sum --check --status; then
    log "SHA-256 mismatch for $ZIP (expected $SHA256, got $(sha256sum "$ZIP" | cut -d' ' -f1))"
    exit 1
fi
log "archive verified: sha256 $SHA256"

# --- 2. unpack and configure ------------------------------------------------
if [ ! -f "$DOCROOT/index.php" ]; then
    rm -rf "$DIR/unpack"
    mkdir -p "$DIR/unpack"
    unzip -q "$ZIP" -d "$DIR/unpack"
    mv "$DIR/unpack/omeka-s" "$DOCROOT"
    rmdir "$DIR/unpack"
fi
cat >"$DOCROOT/config/database.ini" <<INI
user     = "$DB_USER"
password = "$DB_PASSWORD"
dbname   = "$DB_NAME"
host     = "$DB_HOST"
port     = "$DB_PORT"
INI
chmod -R u+rwX "$DOCROOT/files" "$DOCROOT/logs"

# --- 3. database ---------------------------------------------------------------
db_admin() {
    if [ -n "$DB_ROOT_PASSWORD" ]; then
        MYSQL_PWD="$DB_ROOT_PASSWORD" mysql --protocol=TCP -h "$DB_HOST" -P "$DB_PORT" -u "$DB_ROOT_USER" "$@"
    else
        mysql -u root "$@"
    fi
}
db_omeka() {
    MYSQL_PWD="$DB_PASSWORD" mysql --protocol=TCP -h "$DB_HOST" -P "$DB_PORT" -u "$DB_USER" "$DB_NAME" "$@"
}
db_admin <<SQL
CREATE DATABASE IF NOT EXISTS \`$DB_NAME\` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER IF NOT EXISTS '$DB_USER'@'%' IDENTIFIED BY '$DB_PASSWORD';
CREATE USER IF NOT EXISTS '$DB_USER'@'localhost' IDENTIFIED BY '$DB_PASSWORD';
GRANT ALL PRIVILEGES ON \`$DB_NAME\`.* TO '$DB_USER'@'%';
GRANT ALL PRIVILEGES ON \`$DB_NAME\`.* TO '$DB_USER'@'localhost';
FLUSH PRIVILEGES;
SQL
log "database $DB_NAME ready on $DB_HOST:$DB_PORT"

# --- 4. PHP built-in server with a router ---------------------------------------
cat >"$DIR/router.php" <<'PHP'
<?php
// Router for `php -S`: the equivalent of Omeka S's .htaccess.
// Real files are served as they are, .ini files and dotfiles are refused,
// everything else goes to index.php.
$docroot = $_SERVER['DOCUMENT_ROOT'];
$path = rawurldecode(parse_url($_SERVER['REQUEST_URI'], PHP_URL_PATH) ?: '/');
if (preg_match('#(\.ini$|/\.)#i', $path)) {
    http_response_code(403);
    return true;
}
if ($path !== '/' && is_file($docroot . $path) && !preg_match('/\.(php[0-9]?|phtml|phps|phar)$/i', $path)) {
    return false;
}
$_SERVER['SCRIPT_NAME'] = '/index.php';
$_SERVER['PHP_SELF'] = '/index.php';
$_SERVER['SCRIPT_FILENAME'] = $docroot . '/index.php';
chdir($docroot);
require $docroot . '/index.php';
PHP

server_up() { curl -s -o /dev/null --max-time 5 "$URL/" ; }
if [ -f "$DIR/php-server.pid" ] && kill -0 "$(cat "$DIR/php-server.pid")" 2>/dev/null && server_up; then
    log "PHP server already running on $URL (pid $(cat "$DIR/php-server.pid"))"
else
    log "starting PHP $(php -r 'echo PHP_VERSION;') built-in server on $URL"
    APPLICATION_ENV=production setsid nohup \
        php -d memory_limit=512M -d post_max_size=64M -d upload_max_filesize=64M \
        -S "127.0.0.1:$PORT" -t "$DOCROOT" "$DIR/router.php" \
        >"$DIR/php-server.log" 2>&1 </dev/null &
    echo $! >"$DIR/php-server.pid"
    for _ in $(seq 1 30); do
        server_up && break
        sleep 1
    done
    server_up || { log "PHP server did not answer; see $DIR/php-server.log"; exit 1; }
fi

# --- 5. Omeka S installation ------------------------------------------------------

if [ ! -f "$CREDENTIALS" ]; then
    umask 077
    ADMIN_PASSWORD="$(php -r 'echo bin2hex(random_bytes(12));')"
    KEY_IDENTITY="$(php -r '$c="abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"; $s=""; for ($i=0;$i<32;$i++) { $s.=$c[random_int(0,61)]; } echo $s;')"
    KEY_CREDENTIAL="$(php -r '$c="abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"; $s=""; for ($i=0;$i<32;$i++) { $s.=$c[random_int(0,61)]; } echo $s;')"
    cat >"$CREDENTIALS" <<JSON
{
  "note": "Throwaway credentials of a local Omeka S qualification instance (D-5). The API key serves populate.py only; Silene reads anonymously.",
  "version": "$VERSION",
  "url": "$URL",
  "admin_email": "admin@example.com",
  "admin_password": "$ADMIN_PASSWORD",
  "key_identity": "$KEY_IDENTITY",
  "key_credential": "$KEY_CREDENTIAL"
}
JSON
    umask 022
fi
cred() { php -r '$j=json_decode(file_get_contents($argv[1]), true); echo $j[$argv[2]];' "$CREDENTIALS" "$1"; }
ADMIN_EMAIL="$(cred admin_email)"
ADMIN_PASSWORD="$(cred admin_password)"
KEY_IDENTITY="$(cred key_identity)"
KEY_CREDENTIAL="$(cred key_credential)"

table_count() {
    db_omeka -N -e "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='$DB_NAME'" 2>/dev/null || echo 0
}
installed() {
    [ "$(table_count)" != "0" ] \
        && [ -n "$(db_omeka -N -e "SELECT value FROM setting WHERE id='version'" 2>/dev/null)" ] \
        && [ "$(db_omeka -N -e "SELECT COUNT(*) FROM user WHERE email='$ADMIN_EMAIL'" 2>/dev/null)" = "1" ]
}

if installed; then
    log "Omeka S already installed in $DB_NAME"
else
    if [ "$(table_count)" != "0" ]; then
        # A failed installation leaves the schema without its first user:
        # the database belongs to this harness, start it again.
        log "partial installation found in $DB_NAME: recreating the database"
        db_admin -e "DROP DATABASE \`$DB_NAME\`; CREATE DATABASE \`$DB_NAME\` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
    fi
    log "installing Omeka S through POST /install"
    curl -fsS -o "$DIR/install-form.html" "$URL/install"
    status="$(curl -sS -o "$DIR/install-response.html" -w '%{http_code}' \
        --data-urlencode "user[email]=$ADMIN_EMAIL" \
        --data-urlencode "user[email-confirm]=$ADMIN_EMAIL" \
        --data-urlencode "user[name]=Silene qualification" \
        --data-urlencode "user[password-confirm][password]=$ADMIN_PASSWORD" \
        --data-urlencode "user[password-confirm][password-confirm]=$ADMIN_PASSWORD" \
        --data-urlencode "settings[installation_title]=Silene qualification (silene-synthetic-v1)" \
        --data-urlencode "settings[time_zone]=UTC" \
        --data-urlencode "settings[locale]=" \
        --data-urlencode "submit=Submit" \
        "$URL/install")"
    if ! installed; then
        log "installation failed (HTTP $status); see $DIR/install-response.html and $DIR/php-server.log"
        grep -o '<ul class="errors">.*</ul>\|class="error[^"]*">[^<]*' "$DIR/install-response.html" >&2 || true
        exit 1
    fi
    log "installed (HTTP $status)"
fi

# --- 6. bootstrap API key (population only) ---------------------------------------
if [ "$(db_omeka -N -e "SELECT COUNT(*) FROM api_key WHERE id='$KEY_IDENTITY'")" = "0" ]; then
    HASH="$(php -r 'echo password_hash($argv[1], PASSWORD_BCRYPT);' "$KEY_CREDENTIAL")"
    OWNER="$(db_omeka -N -e "SELECT id FROM user WHERE email='$ADMIN_EMAIL'")"
    db_omeka -e "INSERT INTO api_key (id, owner_id, label, credential_hash, created) VALUES ('$KEY_IDENTITY', $OWNER, 'silene-qualification-bootstrap', '$HASH', NOW())"
    log "bootstrap API key inserted"
fi

check="$(curl -s -o /dev/null -w '%{http_code}' "$URL/api/users?key_identity=$KEY_IDENTITY&key_credential=$KEY_CREDENTIAL")"
if [ "$check" != "200" ]; then
    log "the bootstrap API key does not authenticate (HTTP $check)"
    exit 1
fi

# HEAD answers 405 on the API: read the headers of a GET.
served="$(curl -s -D - -o /dev/null "$URL/api/items" | tr -d '\r' | sed -n 's/^[Oo]meka-[Ss]-[Vv]ersion: //p')"
log "ready: $URL (Omeka-S-Version: ${served:-absent})"
log "credentials: $CREDENTIALS"
cat >"$DIR/instance.env" <<ENV
SILENE_QUAL_OMEKA_VERSION=$VERSION
SILENE_QUAL_OMEKA_URL=$URL
SILENE_QUAL_OMEKA_DIR=$DIR
SILENE_QUAL_OMEKA_CREDENTIALS=$CREDENTIALS
ENV
echo "$URL"
