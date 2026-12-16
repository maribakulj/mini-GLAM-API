#!/usr/bin/env bash
# The CollectiveAccess qualification harness (lot L5-h; decisions D-5,
# I-43, I-45, I-48, I-49): Providence 2.0.12 from its tag archive, run by
# PHP's built-in server on the host, its database in a mysql:8.0
# container, populated with the CollectiveAccess projection of
# silene-synthetic-v1.
#
# Usage: scripts/qualification/collectiveaccess/ca.sh COMMAND [ACTION]
#   install  start an instance and populate it (install.sh)
#   pull     pull the database image by digest (part of install)
#   mutate   change objects of the running instance (lots L5-h, L5-i):
#            ACTION is modify, hide (access 0), show (access 1 again),
#            delete or purge; the dataset ids come on stdin, one per line
#            (php/mutate.php, through Providence's own model). The
#            descriptor (oai-repository.json) is kept current. Only the
#            harness changes CollectiveAccess: Silene never writes to it
#   logs     collect the instance's logs into DIR/logs
#   stop     remove the instance: PHP's server, the database container
#            and its volume (stop.sh)
#
# One instance per host: PHP's server listens on 127.0.0.1:63101 and the
# database on 127.0.0.1:63103. Needs PHP 8.3 (curl, gd, intl, mbstring,
# mysqli, pdo_mysql, xml, zip, bcmath), composer 2, docker, curl,
# sha256sum and python3.
#
# install, from scratch:
#   1. downloads the archive of tag 2.0.12 from GitHub and checks its
#      SHA-256, the commit it was made from (git get-tar-commit-id) and the
#      version app/version.php declares; extracts it into DIR/src;
#   2. copies composer.lock (this directory's: the tag has none, decision
#      D-5) and installs what it locks, without development packages;
#      composer validate must find it current with the tag's composer.json;
#   3. pulls mysql:8.0 by digest (see pull below) and starts it, an empty
#      database ca for the user ca;
#   4. writes setup.php (the database, time zone UTC, no task queue) and
#      app/conf/local: GraphQL services on, representations without a
#      media file allowed, the OAI-PMH provider (oai_provider.conf);
#   5. installs the default profile (caUtils install), sets the
#      administrator's password and loads the oai_dc export mapping
#      (oai_dc.csv) the provider serves;
#   6. projects the dataset (project.py) and loads it (php/populate.php),
#      with the dedicated account (role silene_reader: GraphQL services,
#      search of objects, collections and representations);
#   7. starts PHP's server, then probes the dedicated account's write
#      points and the version it can read (probe.py: write-points.json,
#      version-search.json) and removes the write probe for good;
#   8. writes the descriptor of the OAI-PMH repository for the generic
#      suite (oai_repository.py, oai-repository.json) and instance.env.
#
# A local tree may be reused: DIR/src with the marker file .silene-ready
# holding the archive's SHA-256 and composer.lock's (written by step 2)
# skips steps 1 and 2.
#
# pull: the image by digest, three attempts with a growing wait: Docker
# Hub, mirror.gcr.io (the same digest, so the same content), Docker Hub
# again. Exit status 75: not run, Docker Hub's pull rate limit; 76: not
# run, a digest no registry has any more (update the pin). Neither is a
# harness failure (I-48): the JSON report named by SILENE_QUAL_REPORT
# says "not_run" with the reason, and no version is recorded.
#
# Environment:
#   SILENE_QUAL_WORKDIR    parent directory (default /tmp/silene-qualification)
#   SILENE_QUAL_CA_DIR     instance directory (default $WORKDIR/collectiveaccess)
#   SILENE_QUAL_DATASET    silene-synthetic-v1.json (generated with seed
#                          20261214 into the instance directory if unset)
#   SILENE_QUAL_REPORT     JSON report written when the job is not run
#
# Every pin below changes by a pull request only, and the job then runs
# again (I-48): a new tag, lock or image digest is a new qualification.
set -euo pipefail

# Providence 2.0.12: the archive GitHub serves for the tag, by SHA-256,
# and the commit the tag names.
CA_VERSION="2.0.12"
CA_TAG="2.0.12"
CA_COMMIT="49f5d21cbfdbe95568ddba77bcb78fa065bb4664"
CA_ARCHIVE_URL="https://github.com/collectiveaccess/providence/archive/refs/tags/$CA_TAG.tar.gz"
CA_ARCHIVE_SHA256="04bc88950576d319f96cd0cc9814aa01c71a7b2f853f5d74e1ad3f970401d094"

# mysql:8.0, the image list's digest, read on 2026-12-16 (I-49).
MYSQL_IMAGE="library/mysql"
MYSQL_DIGEST="sha256:7dcddc01f13bab2f15cde676d44d01f61fc9f99fe7785e86196dfc07d358ae2b"

CONTAINER="silene-qual-ca-mysql"
LABEL="silene.qualification=collectiveaccess"
SITE_PORT="63101"
DB_PORT="63103"
SITE_URL="http://127.0.0.1:$SITE_PORT"
# A throwaway instance: none of these is a secret.
DB_ROOT_PASSWORD="silene-qual-root"
DB_USER="ca"
DB_PASSWORD="silene-qual-ca"
DB_NAME="ca"
ADMIN_EMAIL="admin@qualification.silene.invalid"
ADMIN_USER="administrator"
ADMIN_PASSWORD="Silene-Qual-Admin1!"
READER_USER="silene-reader"
READER_PASSWORD="Silene-Qual-Read1!"

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(git -C "$HERE" rev-parse --show-toplevel 2>/dev/null || (cd "$HERE/../../.." && pwd))"
PYTHON="${PYTHON:-python3}"
PHP="${PHP:-php}"
COMPOSER="${COMPOSER_BIN:-composer}"

usage() {
    printf 'usage: %s install|pull|logs|stop\n' "$0" >&2
    printf '       %s mutate modify|hide|show|delete|purge < ids\n' "$0" >&2
    exit 2
}

COMMAND="${1:-}"
ACTION="${2:-}"
WORKDIR="${SILENE_QUAL_WORKDIR:-/tmp/silene-qualification}"
DIR="${SILENE_QUAL_CA_DIR:-$WORKDIR/collectiveaccess}"

log() { printf '[collectiveaccess] %s\n' "$*" >&2; }

php_ca() {
    CA_DIR="$DIR/src" "$PHP" -d memory_limit=-1 "$@"
}

# ---------------------------------------------------------------------------
# pull
# ---------------------------------------------------------------------------

RATE_LIMITED=0
PURGED=0

pull_one() {
    local repo="$1" digest="$2" attempt ref out
    local refs=("docker.io/$repo@$digest" "mirror.gcr.io/$repo@$digest" "docker.io/$repo@$digest")
    # An image already here under the same digest is the same content.
    for ref in "${refs[@]}"; do
        if docker image inspect "$ref" >/dev/null 2>&1; then
            log "$ref already present"
            printf 'SILENE_MYSQL_IMAGE=%s\n' "$ref" > "$DIR/images.env"
            return 0
        fi
    done
    for attempt in 1 2 3; do
        ref="${refs[$((attempt - 1))]}"
        log "pulling $ref (attempt $attempt of 3)"
        if out="$(docker pull --quiet "$ref" 2>&1)"; then
            printf 'SILENE_MYSQL_IMAGE=%s\n' "$ref" > "$DIR/images.env"
            return 0
        fi
        printf '%s\n' "$out" >&2
        case "$out" in
            *toomanyrequests* | *"rate limit"*) RATE_LIMITED=1 ;;
            *"manifest unknown"*)
                # The mirror may simply not have it; the registry is the source.
                case "$ref" in
                    mirror.gcr.io/*) ;;
                    *) PURGED=1 ;;
                esac
                ;;
        esac
        if [ "$attempt" != 3 ]; then
            sleep $((attempt * 20))
        fi
    done
    return 1
}

not_run() {
    local reason="$1"
    log "not run: $reason"
    if [ -n "${SILENE_QUAL_REPORT:-}" ]; then
        mkdir -p "$(dirname "$SILENE_QUAL_REPORT")"
        printf '{\n  "profile": "collectiveaccess",\n  "version": "%s",\n  "outcome": "not_run",\n  "reason": "%s",\n  "qualified": false\n}\n' \
            "$CA_VERSION" "$reason" > "$SILENE_QUAL_REPORT"
    fi
}

cmd_pull() {
    mkdir -p "$DIR"
    if ! pull_one "$MYSQL_IMAGE" "$MYSQL_DIGEST"; then
        if [ "$RATE_LIMITED" = 1 ]; then
            not_run "pull_rate_limit"
            echo "::error::CollectiveAccess $CA_VERSION not run: Docker Hub pull rate limit (I-49)" >&2
            return 75
        fi
        if [ "$PURGED" = 1 ]; then
            not_run "digest_purged"
            echo "::error::CollectiveAccess $CA_VERSION not run: $MYSQL_IMAGE@$MYSQL_DIGEST is gone, update the pin (I-48)" >&2
            return 76
        fi
        return 1
    fi
    log "image ready ($DIR/images.env)"
}

# ---------------------------------------------------------------------------
# stop and logs
# ---------------------------------------------------------------------------

stop_server() {
    local pid
    if [ -f "$DIR/php-server.pid" ]; then
        pid="$(cat "$DIR/php-server.pid")"
        if kill -0 "$pid" 2>/dev/null; then
            kill "$pid" 2>/dev/null || true
            log "stopped PHP's server ($pid)"
        fi
        rm -f "$DIR/php-server.pid"
    fi
}

cmd_stop() {
    local containers volume
    stop_server
    # By label or by name (a container left by an interrupted start has
    # its name), each id once.
    containers="$({ docker ps -aq --filter "label=$LABEL"; docker ps -aq --filter "name=^$CONTAINER\$"; } | sort -u)"
    if [ -n "$containers" ]; then
        # shellcheck disable=SC2086 # one container id per word
        docker rm -f -v $containers >/dev/null
        log "removed the database container"
    fi
    for volume in $(docker volume ls -q --filter "label=$LABEL"); do
        docker volume rm "$volume" >/dev/null
    done
}

# PHP's server log, the database's, CollectiveAccess's own logs and the
# install output into DIR/logs; never fails (the workflow runs it always).
cmd_logs() {
    local out="$DIR/logs" cid
    rm -rf "$out"
    mkdir -p "$out"
    for cid in $(docker ps -aq --filter "label=$LABEL"); do
        docker logs "$cid" > "$out/mysql.log" 2>&1 || true
    done
    for f in php-server.log setup.log write-points.json version-search.json ca-ids.json; do
        if [ -f "$DIR/$f" ]; then
            cp "$DIR/$f" "$out/$f"
        fi
    done
    if [ -d "$DIR/src/app/log" ]; then
        cp -r "$DIR/src/app/log" "$out/app-log" 2>/dev/null || true
    fi
    log "logs in $out"
}

# ---------------------------------------------------------------------------
# install
# ---------------------------------------------------------------------------

wait_for() {
    local what="$1" url="$2" needle="$3" tries="${4:-90}" body
    for _ in $(seq 1 "$tries"); do
        body="$(curl --silent --max-time 10 "$url" 2>/dev/null || true)"
        case "$body" in
            *"$needle"*) return 0 ;;
        esac
        sleep 2
    done
    log "$what did not answer: $url"
    return 1
}

wait_for_mysql() {
    for _ in $(seq 1 90); do
        if docker exec "$CONTAINER" mysql --user="$DB_USER" --password="$DB_PASSWORD" \
            --host=127.0.0.1 -e 'SELECT 1' "$DB_NAME" >/dev/null 2>&1; then
            return 0
        fi
        sleep 2
    done
    log "MySQL did not answer"
    return 1
}

# 1 and 2: the tag's archive, checked, and what composer.lock locks.
install_source() {
    local archive="$DIR/providence-$CA_TAG.tar.gz" found lock_sha marker
    lock_sha="$(sha256sum "$HERE/composer.lock" | cut -d' ' -f1)"
    marker="$CA_ARCHIVE_SHA256 $lock_sha"
    if [ -f "$DIR/src/.silene-ready" ] && [ "$(cat "$DIR/src/.silene-ready")" = "$marker" ]; then
        log "Providence $CA_VERSION already installed in $DIR/src"
        return 0
    fi
    log "Providence $CA_VERSION: $CA_ARCHIVE_URL"
    curl --fail --silent --show-error --location --retry 3 --output "$archive" "$CA_ARCHIVE_URL"
    found="$(sha256sum "$archive" | cut -d' ' -f1)"
    if [ "$found" != "$CA_ARCHIVE_SHA256" ]; then
        log "the archive's SHA-256 is $found, expected $CA_ARCHIVE_SHA256"
        return 1
    fi
    found="$(gzip -dc "$archive" | git get-tar-commit-id || true)"
    if [ "$found" != "$CA_COMMIT" ]; then
        log "the archive was made from ${found:-no commit}, expected $CA_COMMIT"
        return 1
    fi
    rm -rf "$DIR/src"
    mkdir -p "$DIR/src"
    tar -xzf "$archive" -C "$DIR/src" --strip-components=1
    if ! grep -q "define('__CollectiveAccess_Version__', '$CA_VERSION');" "$DIR/src/app/version.php"; then
        log "app/version.php at $CA_TAG does not declare $CA_VERSION"
        return 1
    fi
    cp "$HERE/composer.lock" "$DIR/src/composer.lock"
    if (cd "$DIR/src" && "$COMPOSER" validate --no-check-all --no-check-publish --no-interaction 2>&1) \
        | grep -q -i "lock file is not up to date"; then
        log "composer.lock is not current with composer.json at $CA_TAG"
        return 1
    fi
    log "composer install (composer.lock of the harness)"
    (cd "$DIR/src" && "$COMPOSER" install --no-dev --no-interaction --no-progress --prefer-dist \
        --no-scripts) >> "$DIR/setup.log" 2>&1 || {
        tail -n 40 "$DIR/setup.log" >&2
        return 1
    }
    printf '%s' "$marker" > "$DIR/src/.silene-ready"
}

# 3: the database.
start_database() {
    local image
    image="$(sed -n 's/^SILENE_MYSQL_IMAGE=//p' "$DIR/images.env")"
    docker volume create --label "$LABEL" "$CONTAINER-data" >/dev/null
    docker run -d --name "$CONTAINER" --label "$LABEL" \
        -p "127.0.0.1:$DB_PORT:3306" \
        -v "$CONTAINER-data:/var/lib/mysql" \
        -e MYSQL_ROOT_PASSWORD="$DB_ROOT_PASSWORD" -e MYSQL_DATABASE="$DB_NAME" \
        -e MYSQL_USER="$DB_USER" -e MYSQL_PASSWORD="$DB_PASSWORD" \
        "$image" >/dev/null
    wait_for_mysql
}

# 4: setup.php and the local configuration.
write_configuration() {
    cat > "$DIR/src/setup.php" <<EOF
<?php
define("__CA_DB_HOST__", '127.0.0.1');
define("__CA_DB_PORT__", '$DB_PORT');
define("__CA_DB_USER__", '$DB_USER');
define("__CA_DB_PASSWORD__", '$DB_PASSWORD');
define("__CA_DB_DATABASE__", '$DB_NAME');
define("__CA_APP_DISPLAY_NAME__", "Silene qualification");
define("__CA_ADMIN_EMAIL__", '$ADMIN_EMAIL');
define("__CA_AUTH_ADAPTER__", 'CaUsers');
date_default_timezone_set('UTC');
define("__CA_QUEUE_ENABLED__", 0);
define("__CA_DEFAULT_LOCALE__", "en_US");
define("__CA_USE_CLEAN_URLS__", 0);
define("__CA_APP_NAME__", "silenequal");
define("__CA_GOOGLE_MAPS_KEY__", "");
define('__CA_HC_INFO_KEY__', null);
define('__CA_CACHE_BACKEND__', 'file');
define("__CA_DB_USE_SSL__", false);
define('__CA_ALLOW_INSTALLER_TO_OVERWRITE_EXISTING_INSTALLS__', false);
define('__CA_STACKTRACE_ON_EXCEPTION__', false);
require(__DIR__."/app/helpers/post-setup.php");
EOF
    mkdir -p "$DIR/src/app/conf/local"
    cp "$HERE/conf/app.conf" "$HERE/conf/oai_provider.conf" "$DIR/src/app/conf/local/"
    # Caches of an earlier run hold the earlier configuration.
    rm -rf "$DIR/src/app/tmp/"* 2>/dev/null || true
}

start_server() {
    stop_server
    log "PHP's server on $SITE_URL"
    nohup "$PHP" -d memory_limit=1G -S "127.0.0.1:$SITE_PORT" -t "$DIR/src" \
        > "$DIR/php-server.log" 2>&1 < /dev/null &
    echo "$!" > "$DIR/php-server.pid"
    wait_for "PHP's server" "$SITE_URL/service.php/OAI/dc?verb=Identify" "<Identify>"
}

cmd_install() {
    local tool dataset
    case "$DIR" in
        "$ROOT"*)
            log "refusing to install inside the repository: $DIR"
            return 2
            ;;
    esac
    for tool in docker git curl sha256sum tar "$PHP" "$COMPOSER" "$PYTHON"; do
        if ! command -v "$tool" >/dev/null 2>&1; then
            log "$tool is missing"
            return 2
        fi
    done

    # An instance left by an earlier run is removed first, its volume included.
    cmd_stop >/dev/null 2>&1 || true
    mkdir -p "$DIR"
    : > "$DIR/setup.log"

    install_source
    local status=0
    cmd_pull || status=$?
    if [ "$status" != 0 ]; then
        return "$status"
    fi
    start_database
    write_configuration

    # 5. The default profile, the administrator, the export mapping.
    log "caUtils install (profile default)"
    (cd "$DIR/src/support" && php_ca bin/caUtils install --profile-name=default \
        --admin-email="$ADMIN_EMAIL") >> "$DIR/setup.log" 2>&1 || {
        tail -n 40 "$DIR/setup.log" >&2
        return 1
    }
    (cd "$DIR/src/support" && php_ca bin/caUtils reset-password --user="$ADMIN_USER" \
        --password="$ADMIN_PASSWORD") >> "$DIR/setup.log" 2>&1
    (cd "$DIR/src/support" && php_ca bin/caUtils load-export-mapping \
        --file="$HERE/conf/oai_dc.csv") >> "$DIR/setup.log" 2>&1 || {
        tail -n 20 "$DIR/setup.log" >&2
        return 1
    }

    # 6. The projection and the dedicated account.
    dataset="${SILENE_QUAL_DATASET:-}"
    if [ -z "$dataset" ]; then
        dataset="$DIR/silene-synthetic-v1.json"
        log "generating silene-synthetic-v1 (seed 20261214)"
        "$PYTHON" "$ROOT/scripts/qualification/make_dataset.py" --seed 20261214 --out "$dataset"
    fi
    "$PYTHON" "$HERE/project.py" --dataset "$dataset" --out "$DIR/projection.json"
    log "loading the projection (php/populate.php)"
    SILENE_PROJECTION="$DIR/projection.json" SILENE_IDS_OUT="$DIR/ca-ids.json" \
        SILENE_READER_USER="$READER_USER" SILENE_READER_PASSWORD="$READER_PASSWORD" \
        php_ca "$HERE/php/populate.php" 2>&1 | tee -a "$DIR/setup.log" >&2
    if [ "${PIPESTATUS[0]}" != 0 ]; then
        return 1
    fi

    # 7. The server, the dedicated account's write points and version.
    start_server
    printf '%s\n' "$READER_PASSWORD" > "$DIR/reader-password"
    printf '%s\n' "$ADMIN_PASSWORD" > "$DIR/admin-password"
    chmod 600 "$DIR/reader-password" "$DIR/admin-password"
    log "probing the dedicated account (probe.py)"
    "$PYTHON" "$HERE/probe.py" --base-url "$SITE_URL" --user "$READER_USER" \
        --password-file "$DIR/reader-password" --admin-user "$ADMIN_USER" \
        --admin-password-file "$DIR/admin-password" --version "$CA_VERSION" --out "$DIR"
    printf 'silene-write-probe\n' | SILENE_ACTION=purge php_ca "$HERE/php/mutate.php" >> "$DIR/setup.log"

    # 8. The descriptor and instance.env.
    local oai_url="$SITE_URL/service.php/OAI/dc"
    "$PYTHON" "$HERE/oai_repository.py" --dataset "$dataset" \
        --projection "$DIR/projection.json" --ids "$DIR/ca-ids.json" \
        --oai-url "$oai_url" --mutate "$HERE/ca.sh" --out "$DIR/oai-repository.json"

    cat > "$DIR/instance.env" <<EOF
SILENE_QUAL_CA_URL=$SITE_URL
SILENE_QUAL_CA_OAI_URL=$oai_url
SILENE_QUAL_CA_VERSION=$CA_VERSION
SILENE_QUAL_CA_USER=$READER_USER
SILENE_QUAL_CA_PASSWORD_FILE=$DIR/reader-password
SILENE_QUAL_CA_DIR=$DIR
SILENE_QUAL_CA_SRC=$DIR/src
SILENE_QUAL_CA_DB_CONTAINER=$CONTAINER
SILENE_QUAL_CA_PROJECTION=$DIR/projection.json
SILENE_QUAL_CA_IDS=$DIR/ca-ids.json
SILENE_QUAL_CA_WRITE_POINTS=$DIR/write-points.json
SILENE_QUAL_CA_VERSION_SEARCH=$DIR/version-search.json
SILENE_QUAL_DATASET=$dataset
SILENE_QUAL_OAI_REPOSITORY=$DIR/oai-repository.json
EOF
    log "ready: $SITE_URL (instance.env in $DIR)"
    echo "$SITE_URL"
}

# The harness's own changes to the instance's objects (php/mutate.php).
cmd_mutate() {
    local ids
    case "$ACTION" in
        modify | hide | show | delete | purge) ;;
        *) usage ;;
    esac
    if [ ! -f "$DIR/src/setup.php" ]; then
        log "no CollectiveAccess instance in $DIR"
        return 1
    fi
    ids="$(cat)"
    printf '%s\n' "$ids" | SILENE_ACTION="$ACTION" php_ca "$HERE/php/mutate.php"
    if [ -f "$DIR/oai-repository.json" ] && [ "$ACTION" != purge ]; then
        printf '%s\n' "$ids" | "$PYTHON" "$HERE/oai_repository.py" apply \
            --descriptor "$DIR/oai-repository.json" --action "$ACTION"
    fi
}

case "$COMMAND" in
    install) cmd_install ;;
    pull) cmd_pull ;;
    mutate) cmd_mutate ;;
    logs) cmd_logs ;;
    stop) cmd_stop ;;
    *) usage ;;
esac
