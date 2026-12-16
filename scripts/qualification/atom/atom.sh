#!/usr/bin/env bash
# The AtoM qualification harness (lot L5-f; decisions D-5, I-43, I-48,
# I-49): AtoM 2.10.2 run by the development compose file of its own
# repository at the tag, populated with the AtoM projection of
# silene-synthetic-v1.
#
# Usage: scripts/qualification/atom/atom.sh COMMAND [ACTION]
#   install  start an instance and populate it (install.sh)
#   pull     pull the third-party images by digest (part of install)
#   mutate   change descriptions of the running instance (lots L5-c, L5-g):
#            ACTION is modify, hide (back to draft), show (published
#            again) or delete; the dataset ids come on stdin, one per line
#            (container/mutate.php, through AtoM's own model). The
#            descriptor (oai-repository.json) is kept current. Only the
#            harness changes AtoM: Silene never writes to it
#   logs     collect the instance's logs into DIR/logs
#   stop     remove the instance: containers, volumes, network (stop.sh)
#
# One instance per host: the compose file publishes port 63001 (nginx, the
# public site and /;oai) and binds 63002 (Elasticsearch) and 63003 (MySQL)
# on the loopback. Needs docker with compose, git, curl and python3, and
# vm.max_map_count of 262144 at least (Elasticsearch): install raises it
# when it can (root or sudo without a password), and stops otherwise.
#
# install, from scratch:
#   1. clones AtoM at tag v2.10.2 (shallow; the commit and the version
#      qubitConfiguration declares are checked);
#   2. pulls the images by digest (see pull below);
#   3. builds AtoM's image from the repository's own Dockerfile, its two
#      base images replaced by the pinned digests (Dockerfile.silene in
#      DIR); composer and npm install what the repository's lock files say;
#   4. projects the dataset (project.py) into DIR/share, mounted as /silene
#      in the AtoM container with container/;
#   5. starts the compose file's services but the job worker and gearmand
#      (the harness runs no job) with compose.override.yml: the images by
#      digest, the built image's source shared with nginx through a volume
#      instead of the checkout, development mode and Xdebug off, PHP's time
#      zone that of MySQL (UTC);
#   6. runs container/setup.sh in the AtoM container: tools:install,
#      arOaiPlugin, csv:import of the projection; then setup.sql through
#      MySQL (OAI-PMH settings, element visibility, the anonymous group
#      denied the non-communicable descriptions), the search index and the
#      caches rebuilt, PHP restarted;
#   7. maps dataset ids to AtoM's descriptions (atom-ids.json), waits for
#      OAI-PMH, writes the descriptor of the OAI-PMH repository for the
#      generic suite (oai_repository.py, oai-repository.json) and
#      instance.env.
#
# pull: each image by digest, three attempts with a growing wait. Docker
# Hub's images: Docker Hub, mirror.gcr.io (the same digest, so the same
# content), Docker Hub again; Elasticsearch's: its own registry three
# times. The reference that answered goes to DIR/images.env. Exit status
# 75: not run, Docker Hub's pull rate limit; 76: not run, a digest no
# registry has any more (update the pin). Neither is a harness failure
# (I-48): the JSON report named by SILENE_QUAL_REPORT says "not_run" with
# the reason, and no version is recorded.
#
# Environment:
#   SILENE_QUAL_WORKDIR    parent directory (default /tmp/silene-qualification)
#   SILENE_QUAL_ATOM_DIR   instance directory (default $WORKDIR/atom)
#   SILENE_QUAL_DATASET    silene-synthetic-v1.json (generated with seed
#                          20261214 into the instance directory if unset)
#   SILENE_QUAL_REPORT     JSON report written when the job is not run
#   SILENE_QUAL_ATOM_IMAGE an image built beforehand from DIR/Dockerfile.silene
#                          (a host whose containers cannot reach the build's
#                          downloads); the CI always builds
#   SILENE_QUAL_ATOM_COMPOSE_EXTRA  one more compose file, last (a host that
#                          refuses what the compose file asks, e.g. memlock
#                          for Elasticsearch); the CI uses none
#
# Every pin below changes by a pull request only, and the job then runs
# again (I-48): a new AtoM tag or image digest is a new qualification.
set -euo pipefail

# AtoM 2.10.2, tag v2.10.2 of Artefactual's repository; the commit is
# checked after the clone.
ATOM_VERSION="2.10.2"
ATOM_TAG="v2.10.2"
ATOM_COMMIT="02a70b8a4b23a805256abd0a14cd0f93e311a581"
ATOM_REPO="https://github.com/artefactual/atom.git"

# Images by digest (I-49), with the tag each was read from on 2026-12-16:
# php:8.3-fpm-alpine and composer:2 (the Dockerfile's FROM and COPY
# --from), nginx:latest, percona/percona-server:8.4, memcached:latest and
# elasticsearch-oss:7.10.2 (the compose file's). Each digest is the image
# list's. Registry "hub" is Docker Hub (with mirror.gcr.io as a fallback).
IMAGES=(
    "SILENE_PHP_IMAGE hub library/php sha256:549babadcc4a570e04a84c3741723277968ee5430a38b9e8bf09616aea09e6da"
    "SILENE_COMPOSER_IMAGE hub library/composer sha256:72b7358043c66f61f85234610172b9878ba503d9a88c208a9cf7875cb3d9381c"
    "SILENE_NGINX_IMAGE hub library/nginx sha256:de707b1306d43065f013aa76e07e2730dc380dd813e45cfd4d36a3cd54fc195d"
    "SILENE_PERCONA_IMAGE hub percona/percona-server sha256:b07e51c6f1875e52db619aca6cf2da877cadbc22185186396085ef51b3c657df"
    "SILENE_MEMCACHED_IMAGE hub library/memcached sha256:bea64a1872e8837d55614f1d00d70b03b94e9a262315228d54bcaa33978ed91b"
    "SILENE_ES_IMAGE docker.elastic.co elasticsearch/elasticsearch-oss sha256:2c257b68f361872e13bdd476cba152e232a314ec61b0eedfc1f71b628ba39432"
)
ATOM_IMAGE_TAG="silene-qual/atom:$ATOM_VERSION"

PROJECT="silene-atom"
SERVICES=(percona elasticsearch memcached atom nginx)
SITE_PORT="63001"
SITE_URL="http://127.0.0.1:$SITE_PORT"
# The compose file's own development credentials (docker/etc/environment).
DB_USER="atom"
DB_PASSWORD="atom_12345"
DB_NAME="atom"
# The administrator tools:install creates: a throwaway instance, not a secret.
ADMIN_EMAIL="admin@qualification.silene.invalid"
ADMIN_USER="silene-admin"
ADMIN_PASSWORD="silene-qual-admin"
MIN_MAP_COUNT=262144

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(git -C "$HERE" rev-parse --show-toplevel 2>/dev/null || (cd "$HERE/../../.." && pwd))"
PYTHON="${PYTHON:-python3}"

usage() {
    printf 'usage: %s install|pull|logs|stop\n' "$0" >&2
    printf '       %s mutate modify|hide|show|delete < ids\n' "$0" >&2
    exit 2
}

COMMAND="${1:-}"
ACTION="${2:-}"
WORKDIR="${SILENE_QUAL_WORKDIR:-/tmp/silene-qualification}"
DIR="${SILENE_QUAL_ATOM_DIR:-$WORKDIR/atom}"

log() { printf '[atom] %s\n' "$*" >&2; }

compose() {
    local files=(-f "$DIR/src/docker/docker-compose.dev.yml" -f "$HERE/compose.override.yml")
    if [ -n "${SILENE_QUAL_ATOM_COMPOSE_EXTRA:-}" ]; then
        files+=(-f "$SILENE_QUAL_ATOM_COMPOSE_EXTRA")
    fi
    docker compose -p "$PROJECT" --env-file "$DIR/compose.env" "${files[@]}" "$@"
}

# The compose project's containers, by label: stop and logs work even
# when the compose file could not be written.
project_containers() {
    docker ps -aq --filter "label=com.docker.compose.project=$PROJECT"
}

service_container() {
    docker ps -q \
        --filter "label=com.docker.compose.project=$PROJECT" \
        --filter "label=com.docker.compose.service=$1"
}

db() {
    local cid
    cid="$(service_container percona)"
    docker exec -i "$cid" mysql --user="$DB_USER" --password="$DB_PASSWORD" \
        --default-character-set=utf8mb4 "$DB_NAME" "$@"
}

# ---------------------------------------------------------------------------
# pull
# ---------------------------------------------------------------------------

RATE_LIMITED=0
PURGED=0

pull_one() {
    local name="$1" registry="$2" repo="$3" digest="$4" attempt ref out
    local refs=()
    if [ "$registry" = hub ]; then
        refs=("docker.io/$repo@$digest" "mirror.gcr.io/$repo@$digest" "docker.io/$repo@$digest")
    else
        refs=("$registry/$repo@$digest" "$registry/$repo@$digest" "$registry/$repo@$digest")
    fi
    # An image already here under the same digest is the same content.
    for ref in "${refs[@]}"; do
        if docker image inspect "$ref" >/dev/null 2>&1; then
            log "$ref already present"
            printf '%s=%s\n' "$name" "$ref" >> "$DIR/images.env"
            return 0
        fi
    done
    for attempt in 1 2 3; do
        ref="${refs[$((attempt - 1))]}"
        log "pulling $ref (attempt $attempt of 3)"
        if out="$(docker pull --quiet "$ref" 2>&1)"; then
            printf '%s=%s\n' "$name" "$ref" >> "$DIR/images.env"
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
        printf '{\n  "profile": "atom",\n  "version": "%s",\n  "outcome": "not_run",\n  "reason": "%s",\n  "qualified": false\n}\n' \
            "$ATOM_VERSION" "$reason" > "$SILENE_QUAL_REPORT"
    fi
}

cmd_pull() {
    local spec name registry repo digest
    mkdir -p "$DIR"
    : > "$DIR/images.env"
    for spec in "${IMAGES[@]}"; do
        read -r name registry repo digest <<< "$spec"
        if ! pull_one "$name" "$registry" "$repo" "$digest"; then
            if [ "$RATE_LIMITED" = 1 ]; then
                not_run "pull_rate_limit"
                echo "::error::AtoM $ATOM_VERSION not run: Docker Hub pull rate limit (I-49)" >&2
                return 75
            fi
            if [ "$PURGED" = 1 ]; then
                not_run "digest_purged"
                echo "::error::AtoM $ATOM_VERSION not run: $repo@$digest is gone, update the pin (I-48)" >&2
                return 76
            fi
            return 1
        fi
    done
    log "images ready ($DIR/images.env)"
}

# ---------------------------------------------------------------------------
# stop and logs
# ---------------------------------------------------------------------------

cmd_stop() {
    local containers volume network
    containers="$(project_containers)"
    if [ -z "$containers" ]; then
        log "no AtoM instance in project $PROJECT"
    else
        # shellcheck disable=SC2086 # one container id per word
        docker rm -f -v $containers >/dev/null
        log "removed the containers of project $PROJECT"
    fi
    for volume in $(docker volume ls -q --filter "label=com.docker.compose.project=$PROJECT"); do
        docker volume rm "$volume" >/dev/null
    done
    for network in $(docker network ls -q --filter "label=com.docker.compose.project=$PROJECT"); do
        docker network rm "$network" >/dev/null
    done
}

# Each container's output and AtoM's own logs into DIR/logs; never fails
# (the workflow runs it always).
cmd_logs() {
    local out="$DIR/logs" cid service
    rm -rf "$out"
    mkdir -p "$out"
    for cid in $(project_containers); do
        service="$(docker inspect -f '{{index .Config.Labels "com.docker.compose.service"}}' "$cid" || echo "$cid")"
        docker logs "$cid" > "$out/$service.log" 2>&1 || true
    done
    cid="$(service_container atom)"
    if [ -n "$cid" ]; then
        docker cp "$cid:/atom/src/log" "$out/atom" >/dev/null 2>&1 || true
    fi
    if [ -f "$DIR/setup.log" ]; then
        cp "$DIR/setup.log" "$out/setup.log"
    fi
    log "logs in $out"
}

# ---------------------------------------------------------------------------
# install
# ---------------------------------------------------------------------------

check_map_count() {
    local current
    current="$(cat /proc/sys/vm/max_map_count 2>/dev/null || echo 0)"
    if [ "$current" -ge "$MIN_MAP_COUNT" ]; then
        return 0
    fi
    log "vm.max_map_count is $current: raising it to $MIN_MAP_COUNT (Elasticsearch)"
    if [ "$(id -u)" = 0 ]; then
        sysctl -q -w "vm.max_map_count=$MIN_MAP_COUNT"
    elif sudo -n true 2>/dev/null; then
        sudo -n sysctl -q -w "vm.max_map_count=$MIN_MAP_COUNT"
    else
        log "cannot raise vm.max_map_count: run sysctl -w vm.max_map_count=$MIN_MAP_COUNT as root"
        return 2
    fi
}

# Dockerfile.silene: the repository's Dockerfile with its two base images
# replaced by the pulled digests; nothing else changes.
write_dockerfile() {
    local php composer
    php="$(sed -n 's/^SILENE_PHP_IMAGE=//p' "$DIR/images.env")"
    composer="$(sed -n 's/^SILENE_COMPOSER_IMAGE=//p' "$DIR/images.env")"
    sed -e "s#^FROM php:8.3-fpm-alpine\$#FROM $php#" \
        -e "s#^COPY --from=composer:2 #COPY --from=$composer #" \
        "$DIR/src/Dockerfile" > "$DIR/Dockerfile.silene"
    if [ "$(grep -c -F -e "FROM $php" -e "COPY --from=$composer " "$DIR/Dockerfile.silene")" != 2 ] \
        || grep -q -E '^FROM php:|--from=composer:' "$DIR/Dockerfile.silene"; then
        log "the Dockerfile at $ATOM_TAG no longer has the expected base images"
        return 1
    fi
}

build_image() {
    local image="${SILENE_QUAL_ATOM_IMAGE:-}"
    if [ -n "$image" ]; then
        log "using the image built beforehand: $image"
        docker image inspect "$image" >/dev/null
    else
        image="$ATOM_IMAGE_TAG"
        log "building $image from $ATOM_TAG (composer and npm: the repository's lock files)"
        docker build --quiet --file "$DIR/Dockerfile.silene" --tag "$image" "$DIR/src" > "$DIR/build.out" 2>&1 || {
            tail -n 60 "$DIR/build.out" >&2
            return 1
        }
    fi
    printf 'SILENE_ATOM_IMAGE=%s\n' "$image" >> "$DIR/images.env"
}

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
    local cid
    cid="$(service_container percona)"
    for _ in $(seq 1 90); do
        if docker exec "$cid" mysqladmin --user="$DB_USER" --password="$DB_PASSWORD" ping >/dev/null 2>&1 \
            && db -e 'SELECT 1' >/dev/null 2>&1; then
            return 0
        fi
        sleep 2
    done
    log "MySQL did not answer"
    return 1
}

cmd_install() {
    local tool found status dataset cid
    case "$DIR" in
        "$ROOT"*)
            log "refusing to build inside the repository: $DIR"
            return 2
            ;;
    esac
    for tool in docker git curl "$PYTHON"; do
        if ! command -v "$tool" >/dev/null 2>&1; then
            log "$tool is missing"
            return 2
        fi
    done
    docker compose version >/dev/null
    check_map_count

    # An instance left by an earlier run is removed first, volumes included.
    cmd_stop >/dev/null 2>&1 || true
    mkdir -p "$DIR"
    : > "$DIR/setup.log"

    # 1. AtoM at its tag.
    if [ "$(git -C "$DIR/src" rev-parse HEAD 2>/dev/null || true)" != "$ATOM_COMMIT" ]; then
        log "AtoM at $ATOM_TAG"
        rm -rf "$DIR/src"
        git -c advice.detachedHead=false clone --quiet --depth 1 --branch "$ATOM_TAG" \
            "$ATOM_REPO" "$DIR/src"
    fi
    found="$(git -C "$DIR/src" rev-parse HEAD)"
    if [ "$found" != "$ATOM_COMMIT" ]; then
        log "$ATOM_TAG is $found, expected $ATOM_COMMIT"
        return 1
    fi
    if ! grep -q "const VERSION = '$ATOM_VERSION';" "$DIR/src/apps/qubit/config/qubitConfiguration.class.php"; then
        log "qubitConfiguration at $ATOM_TAG does not declare $ATOM_VERSION"
        return 1
    fi

    # 2. Images by digest; 3. AtoM's image.
    status=0
    cmd_pull || status=$?
    if [ "$status" != 0 ]; then
        return "$status"
    fi
    write_dockerfile
    build_image

    # 4. The projection, and the scripts the container runs.
    dataset="${SILENE_QUAL_DATASET:-}"
    if [ -z "$dataset" ]; then
        dataset="$DIR/silene-synthetic-v1.json"
        log "generating silene-synthetic-v1 (seed 20261214)"
        "$PYTHON" "$ROOT/scripts/qualification/make_dataset.py" --seed 20261214 --out "$dataset"
    fi
    rm -rf "$DIR/share"
    "$PYTHON" "$HERE/project.py" --dataset "$dataset" --out "$DIR/share"
    cp "$HERE/container/setup.sh" "$HERE/container/mutate.php" "$HERE/container/xdebug-off.ini" \
        "$DIR/share/"

    # 5. The services.
    {
        cat "$DIR/images.env"
        echo "SILENE_ATOM_SHARE=$DIR/share"
    } > "$DIR/compose.env"
    log "starting AtoM's services (project $PROJECT): ${SERVICES[*]}"
    compose up -d --no-build "${SERVICES[@]}" >> "$DIR/setup.log" 2>&1 || {
        tail -n 40 "$DIR/setup.log" >&2
        return 1
    }
    wait_for_mysql
    wait_for "Elasticsearch" "http://127.0.0.1:63002/_cluster/health" '"status"'

    # 6. AtoM's installation and the import, then the settings in SQL.
    cid="$(service_container atom)"
    log "installing AtoM and importing the projection (container/setup.sh)"
    docker exec -e SILENE_SITE_URL="$SITE_URL" -e SILENE_ADMIN_EMAIL="$ADMIN_EMAIL" \
        -e SILENE_ADMIN_USER="$ADMIN_USER" -e SILENE_ADMIN_PASSWORD="$ADMIN_PASSWORD" \
        "$cid" bash /silene/setup.sh import >> "$DIR/setup.log" 2>&1 || {
        tail -n 60 "$DIR/setup.log" >&2
        return 1
    }
    log "settings, element visibility and permissions (setup.sql)"
    db < "$DIR/share/setup.sql"
    docker exec "$cid" bash /silene/setup.sh index >> "$DIR/setup.log" 2>&1 || {
        tail -n 60 "$DIR/setup.log" >&2
        return 1
    }
    compose restart atom >> "$DIR/setup.log" 2>&1
    cid="$(service_container atom)"

    # 7. Dataset ids -> descriptions, readiness, the descriptor, instance.env.
    db --batch --raw --skip-column-names > "$DIR/ids.tsv" <<SQL
SELECT k.source_id, io.id, io.oai_local_identifier, s.slug, st.status_id, COALESCE(kp.source_id, '')
FROM keymap k
JOIN information_object io ON io.id = k.target_id
JOIN slug s ON s.object_id = io.id
JOIN status st ON st.object_id = io.id AND st.type_id = 158
LEFT JOIN keymap kp ON kp.target_id = io.parent_id AND kp.source_name = k.source_name
    AND kp.target_name = 'information_object'
WHERE k.source_name = 'silene-synthetic-v1' AND k.target_name = 'information_object';
SQL
    "$PYTHON" "$HERE/export_ids.py" --projection "$DIR/share/projection.json" \
        --tsv "$DIR/ids.tsv" --out "$DIR/atom-ids.json"

    local oai_url="$SITE_URL/;oai"
    wait_for "OAI-PMH" "$oai_url?verb=Identify" "<Identify>"

    "$PYTHON" "$HERE/oai_repository.py" --dataset "$dataset" \
        --projection "$DIR/share/projection.json" --ids "$DIR/atom-ids.json" \
        --oai-url "$oai_url" --mutate "$HERE/atom.sh" --out "$DIR/oai-repository.json"

    cat > "$DIR/instance.env" <<EOF
SILENE_QUAL_ATOM_SITE_URL=$SITE_URL
SILENE_QUAL_ATOM_OAI_URL=$oai_url
SILENE_QUAL_ATOM_VERSION=$ATOM_VERSION
SILENE_QUAL_ATOM_CONTAINER=$cid
SILENE_QUAL_ATOM_DB_CONTAINER=$(service_container percona)
SILENE_QUAL_ATOM_DIR=$DIR
SILENE_QUAL_ATOM_PROJECTION=$DIR/share/projection.json
SILENE_QUAL_ATOM_IDS=$DIR/atom-ids.json
SILENE_QUAL_DATASET=$dataset
SILENE_QUAL_OAI_REPOSITORY=$DIR/oai-repository.json
EOF
    log "ready: $oai_url (instance.env in $DIR)"
    echo "$oai_url"
}

# The harness's own changes to the instance's descriptions (container/mutate.php).
cmd_mutate() {
    local cid ids
    case "$ACTION" in
        modify | hide | show | delete) ;;
        *) usage ;;
    esac
    cid="$(service_container atom)"
    if [ -z "$cid" ]; then
        log "no running AtoM instance in project $PROJECT"
        return 1
    fi
    ids="$(cat)"
    printf '%s\n' "$ids" |
        docker exec -i -e SILENE_ACTION="$ACTION" "$cid" \
            php -d memory_limit=-1 /atom/src/symfony tools:run /silene/mutate.php
    if [ -f "$DIR/oai-repository.json" ]; then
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
