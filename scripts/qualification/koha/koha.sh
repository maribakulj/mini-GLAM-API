#!/usr/bin/env bash
# The Koha qualification harness (lot L5-b; decisions D-5, I-46, I-48,
# I-49): Koha 25.11.11 run by koha-testing-docker (KTD), populated with
# the Koha projection of silene-synthetic-v1.
#
# Usage: scripts/qualification/koha/koha.sh COMMAND marc21|unimarc [ACTION]
#   install  start an instance and populate it (install.sh)
#   pull     pull the images by digest (part of install)
#   mutate   change records of the running instance (lots L5-c, L5-d):
#            ACTION is modify, hide, show, delete, hide-items or
#            show-items (the OpacHiddenItems rules), the dataset ids come
#            on stdin, one per line (container/mutate.pl); the OAI-PMH
#            suites' incremental harvests need real changes. The
#            descriptor (oai-repository.json) is kept current: a later
#            suite starts from what the source serves now. Only the
#            harness changes Koha: Silene never writes to it
#   logs     collect the instance's logs into DIR/logs
#   stop     remove the instance: containers, volumes, network (stop.sh)
#
# One instance per MARC flavour (I-46), one at a time on a host: KTD
# publishes ports 8080 (OPAC) and 8081 (staff), the harness 9998 (Zebra's
# public Z39.50/SRU server). Needs docker with compose, git, curl and
# python3.
#
# install, from scratch:
#   1. clones KTD and koha-misc4dev at their pinned commits, and Koha at
#      tag v25.11.11-1 (shallow; the commit and Koha.pm's version are
#      checked);
#   2. pulls the images by digest (see pull below);
#   3. projects the dataset (project.py) into DIR/share, mounted as
#      /silene in the container with container/;
#   4. copies KTD's templates and turns Zebra's public server on
#      (koha-sites.conf: ENABLE_SRU, port 9998), writes KTD's .env and
#      starts KTD's light compose file with compose.override.yml;
#   5. waits for KTD's /ktd_ready (SILENE_QUAL_KOHA_TIMEOUT seconds,
#      default 1800), then runs container/setup.sh in the container;
#   6. maps dataset ids to biblionumbers (koha-ids.json), waits for
#      OAI-PMH, the OPAC and SRU, writes the descriptor of the OAI-PMH
#      repository for the generic suite (oai_repository.py,
#      oai-repository.json) and instance.env.
#
# pull: each image by digest, three attempts with a growing wait: Docker
# Hub, mirror.gcr.io (the same digest, so the same content), Docker Hub
# again. The reference that answered goes to DIR/images.env. Exit status
# 75: not run, Docker Hub's pull rate limit; 76: not run, a digest no
# registry has any more (update the pin). Neither is a harness failure
# (I-48): the JSON report named by SILENE_QUAL_REPORT says "not_run" with
# the reason, and no version is recorded.
#
# Environment:
#   SILENE_QUAL_WORKDIR   parent directory (default /tmp/silene-qualification)
#   SILENE_QUAL_KOHA_DIR  instance directory (default $WORKDIR/koha-FLAVOUR)
#   SILENE_QUAL_DATASET   silene-synthetic-v1.json (generated with seed
#                         20261214 into the instance directory if unset)
#   SILENE_QUAL_REPORT    JSON report written when the job is not run
#
# Every pin below changes by a pull request only, and the job then runs
# again (I-48): a new KTD image or Koha tag is a new qualification.
set -euo pipefail

# Koha 25.11.11, tag v25.11.11-1 of the official repository (its GitHub
# mirror); the commit is checked after the clone.
KOHA_VERSION="25.11.11"
KOHA_TAG="v25.11.11-1"
KOHA_COMMIT="7a92d045b19eb3d588352b1e907820f7475615f5"
KOHA_REPO="https://github.com/Koha-Community/Koha.git"
# What Koha::Template::Plugin::Asset appends to the OPAC's assets.
KOHA_ASSET_SUFFIX="_25.1111000"

# KTD, branch 25.11, and koha-misc4dev, branch main, each at a pinned
# commit: KTD gives the compose file, run.sh and the templates;
# koha-misc4dev the instance's set-up (do_all_you_can_do.pl).
KTD_REPO="https://gitlab.com/koha-community/koha-testing-docker.git"
KTD_COMMIT="7eb2fcdf1f09e4ff1e78a0367f115ef4377a28c9"
MISC4DEV_REPO="https://gitlab.com/koha-community/koha-misc4dev.git"
MISC4DEV_COMMIT="b216e7de97bc801658b92f3f5496487a5297ce6b"

# Images by digest (I-49), with the tag each was read from on 2026-12-15.
# koha/koha-testing:25.11-bookworm is rebuilt every month: the digest is
# its image list (amd64 manifest
# sha256:3ce39366c2717b260c7200fc51fbd37adb6b3e8df696d28882274b50e19717e8,
# pushed 2026-11-26). mariadb:10.5 and memcached are KTD's defaults.
KTD_IMAGE_TAG="25.11-bookworm"
IMAGES=(
    "SILENE_KTD_IMAGE koha/koha-testing sha256:27fa7f2d451f0777f90ef6c80fc5aa5ad37de604f328eb44c7c9ea1d8a07b9e2"
    "SILENE_DB_IMAGE library/mariadb sha256:a530aeeefd82f4fa5150f391b6c75462140904780338766f6b03acecb1cca3ce"
    "SILENE_MEMCACHED_IMAGE library/memcached sha256:bea64a1872e8837d55614f1d00d70b03b94e9a262315228d54bcaa33978ed91b"
)

KOHA_INSTANCE="kohadev"
OPAC_PORT="8080"
SRU_PORT="9998"

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(git -C "$HERE" rev-parse --show-toplevel 2>/dev/null || (cd "$HERE/../../.." && pwd))"
PYTHON="${PYTHON:-python3}"

usage() {
    printf 'usage: %s install|pull|logs|stop marc21|unimarc\n' "$0" >&2
    printf '       %s mutate marc21|unimarc modify|hide|show|delete|hide-items|show-items < ids\n' "$0" >&2
    exit 2
}

COMMAND="${1:-}"
FLAVOUR="${2:-}"
ACTION="${3:-}"
case "$FLAVOUR" in
    marc21 | unimarc) ;;
    *) usage ;;
esac
WORKDIR="${SILENE_QUAL_WORKDIR:-/tmp/silene-qualification}"
DIR="${SILENE_QUAL_KOHA_DIR:-$WORKDIR/koha-$FLAVOUR}"
PROJECT="silene-koha-$FLAVOUR"
MARCFLAVOUR="$(printf '%s' "$FLAVOUR" | tr '[:lower:]' '[:upper:]')"

log() { printf '[koha-%s] %s\n' "$FLAVOUR" "$*" >&2; }

# The compose project's containers, by label: stop and logs work even
# when the compose file could not be written.
project_containers() {
    docker ps -aq --filter "label=com.docker.compose.project=$PROJECT"
}

koha_container() {
    docker ps -q \
        --filter "label=com.docker.compose.project=$PROJECT" \
        --filter "label=com.docker.compose.service=koha"
}

# ---------------------------------------------------------------------------
# pull
# ---------------------------------------------------------------------------

RATE_LIMITED=0
PURGED=0

pull_one() {
    local name="$1" repo="$2" digest="$3" attempt ref out
    # An image already here under the same digest is the same content: a
    # host that pulled it once (a developer's machine) need not pull again.
    for ref in "docker.io/$repo@$digest" "mirror.gcr.io/$repo@$digest"; do
        if docker image inspect "$ref" >/dev/null 2>&1; then
            log "$ref already present"
            printf '%s=%s\n' "$name" "$ref" >> "$DIR/images.env"
            return 0
        fi
    done
    for attempt in 1 2 3; do
        if [ "$attempt" = 2 ]; then
            ref="mirror.gcr.io/$repo@$digest"
        else
            ref="docker.io/$repo@$digest"
        fi
        log "pulling $ref (attempt $attempt of 3)"
        if out="$(docker pull --quiet "$ref" 2>&1)"; then
            printf '%s=%s\n' "$name" "$ref" >> "$DIR/images.env"
            return 0
        fi
        printf '%s\n' "$out" >&2
        case "$out" in
            *toomanyrequests* | *"rate limit"*) RATE_LIMITED=1 ;;
            *"manifest unknown"*)
                # The mirror may simply not have it; Docker Hub is the source.
                if [ "$attempt" != 2 ]; then PURGED=1; fi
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
        printf '{\n  "profile": "koha",\n  "version": "%s",\n  "facts": {"variant": "%s"},\n  "outcome": "not_run",\n  "reason": "%s",\n  "qualified": false\n}\n' \
            "$KOHA_VERSION" "$FLAVOUR" "$reason" > "$SILENE_QUAL_REPORT"
    fi
}

cmd_pull() {
    local spec name repo digest
    mkdir -p "$DIR"
    : > "$DIR/images.env"
    for spec in "${IMAGES[@]}"; do
        read -r name repo digest <<< "$spec"
        if ! pull_one "$name" "$repo" "$digest"; then
            if [ "$RATE_LIMITED" = 1 ]; then
                not_run "pull_rate_limit"
                echo "::error::Koha $KOHA_VERSION ($FLAVOUR) not run: Docker Hub pull rate limit (I-49)" >&2
                return 75
            fi
            if [ "$PURGED" = 1 ]; then
                not_run "digest_purged"
                echo "::error::Koha $KOHA_VERSION ($FLAVOUR) not run: $repo@$digest is gone, update the pin (I-48)" >&2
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
        log "no Koha instance in project $PROJECT"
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

# Each container's output, Koha's own logs (the set-up's included) and
# Apache's, into DIR/logs; never fails (the workflow runs it always).
cmd_logs() {
    local out="$DIR/logs" cid service
    rm -rf "$out"
    mkdir -p "$out"
    for cid in $(project_containers); do
        service="$(docker inspect -f '{{index .Config.Labels "com.docker.compose.service"}}' "$cid" || echo "$cid")"
        docker logs "$cid" > "$out/$service.log" 2>&1 || true
    done
    cid="$(koha_container)"
    if [ -n "$cid" ]; then
        docker cp "$cid:/var/log/koha/$KOHA_INSTANCE" "$out/koha" >/dev/null 2>&1 || true
        docker cp "$cid:/var/log/apache2" "$out/apache2" >/dev/null 2>&1 || true
    fi
    log "logs in $out"
}

# ---------------------------------------------------------------------------
# install
# ---------------------------------------------------------------------------

fetch_at() {
    local repo="$1" commit="$2" dest="$3"
    if [ "$(git -C "$dest" rev-parse HEAD 2>/dev/null || true)" = "$commit" ]; then
        return 0
    fi
    rm -rf "$dest"
    git clone --quiet "$repo" "$dest"
    git -C "$dest" -c advice.detachedHead=false checkout --quiet "$commit"
}

wait_for() {
    local what="$1" url="$2" needle="$3" body
    for _ in $(seq 1 60); do
        body="$(curl --silent --max-time 10 "$url" 2>/dev/null || true)"
        case "$body" in
            *"$needle"*) return 0 ;;
        esac
        sleep 2
    done
    log "$what did not answer: $url"
    return 1
}

cmd_install() {
    local tool found status dataset cid started now last_report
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
    # KTD gives the instance user the caller's uid (LOCAL_USER_ID), and
    # Apache refuses to serve as root: say so now, not after the build.
    if [ "$(id -u)" = 0 ]; then
        log "run as a non-root user: KTD's Apache would run as root and refuse to start"
        return 2
    fi

    # An instance left by an earlier run is removed first, volumes included.
    cmd_stop >/dev/null 2>&1 || true
    mkdir -p "$DIR"

    # 1. Sources at their pins.
    log "KTD at $KTD_COMMIT, koha-misc4dev at $MISC4DEV_COMMIT"
    fetch_at "$KTD_REPO" "$KTD_COMMIT" "$DIR/ktd"
    fetch_at "$MISC4DEV_REPO" "$MISC4DEV_COMMIT" "$DIR/misc4dev"
    if [ "$(git -C "$DIR/koha" rev-parse HEAD 2>/dev/null || true)" != "$KOHA_COMMIT" ]; then
        log "Koha at $KOHA_TAG"
        rm -rf "$DIR/koha"
        git -c advice.detachedHead=false clone --quiet --depth 1 --branch "$KOHA_TAG" \
            "$KOHA_REPO" "$DIR/koha"
    fi
    found="$(git -C "$DIR/koha" rev-parse HEAD)"
    if [ "$found" != "$KOHA_COMMIT" ]; then
        log "$KOHA_TAG is $found, expected $KOHA_COMMIT"
        return 1
    fi
    if ! grep -q "\$VERSION = \"$KOHA_VERSION.000\"" "$DIR/koha/Koha.pm"; then
        log "Koha.pm at $KOHA_TAG does not declare $KOHA_VERSION.000"
        return 1
    fi

    # 2. Images by digest.
    status=0
    cmd_pull || status=$?
    if [ "$status" != 0 ]; then
        return "$status"
    fi

    # 3. The projection, and the scripts the container runs.
    dataset="${SILENE_QUAL_DATASET:-}"
    if [ -z "$dataset" ]; then
        dataset="$DIR/silene-synthetic-v1.json"
        log "generating silene-synthetic-v1 (seed 20261214)"
        "$PYTHON" "$ROOT/scripts/qualification/make_dataset.py" --seed 20261214 --out "$dataset"
    fi
    rm -rf "$DIR/share"
    "$PYTHON" "$HERE/project.py" --dataset "$dataset" --flavour "$FLAVOUR" --out "$DIR/share"
    cp "$HERE/container/setup.sh" "$HERE/container/delete_biblios.pl" "$HERE/container/ids.sql" \
        "$HERE/container/mutate.pl" "$DIR/share/"

    # 4. KTD's templates with Zebra's public server, its .env, the start.
    rm -rf "$DIR/templates"
    cp -R "$DIR/ktd/files/templates" "$DIR/templates"
    cp "$DIR/ktd/env/defaults.env" "$DIR/templates/defaults.env"
    {
        echo ""
        echo "## Silene qualification (lot L5-b): Zebra's public Z39.50/SRU server."
        echo "ENABLE_SRU=\"yes\""
        echo "SRU_SERVER_PORT=\"$SRU_PORT\""
    } >> "$DIR/templates/koha-sites.conf"
    {
        grep -v -E '^(KOHA_IMAGE|KOHA_MARC_FLAVOUR|SYNC_REPO|LOCAL_USER_ID|SKIP_L10N|SKIP_CYPRESS_CHOWN)=' \
            "$DIR/ktd/env/defaults.env"
        echo "KOHA_IMAGE=$KTD_IMAGE_TAG"
        echo "KOHA_MARC_FLAVOUR=$FLAVOUR"
        echo "SYNC_REPO=$DIR/koha"
        echo "LOCAL_USER_ID=$(id -u)"
        echo "SKIP_L10N=yes"
        echo "SKIP_CYPRESS_CHOWN=yes"
        echo "SILENE_KTD_DIR=$DIR/ktd"
        echo "SILENE_KOHA_TEMPLATES=$DIR/templates"
        echo "SILENE_MISC4DEV_DIR=$DIR/misc4dev"
        echo "SILENE_KOHA_SHARE=$DIR/share"
        cat "$DIR/images.env"
    } > "$DIR/ktd/.env"

    log "starting KTD (project $PROJECT)"
    docker compose -p "$PROJECT" \
        -f "$DIR/ktd/docker-compose-light.yml" -f "$HERE/compose.override.yml" up -d

    # 5. KTD's own set-up (run.sh, do_all_you_can_do.pl), then ours.
    cid="$(koha_container)"
    if [ -z "$cid" ]; then
        log "the koha container did not start"
        return 1
    fi
    started="$(date +%s)"
    last_report=0
    until docker exec "$cid" test -e /ktd_ready 2>/dev/null; do
        if [ "$(docker inspect -f '{{.State.Running}}' "$cid" 2>/dev/null)" != "true" ]; then
            log "the koha container stopped before KTD was ready"
            docker logs --tail 80 "$cid" >&2 || true
            return 1
        fi
        now="$(date +%s)"
        if [ $((now - started)) -ge "${SILENE_QUAL_KOHA_TIMEOUT:-1800}" ]; then
            log "KTD not ready after $((now - started))s"
            docker logs --tail 80 "$cid" >&2 || true
            return 1
        fi
        if [ $((now - last_report)) -ge 60 ]; then
            log "waiting for KTD ($((now - started))s): $(docker logs --tail 1 "$cid" 2>&1 | cut -c1-160)"
            last_report="$now"
        fi
        sleep 10
    done
    log "KTD ready after $(($(date +%s) - started))s"
    docker exec "$cid" bash /silene/setup.sh

    # 6. Dataset ids -> biblionumbers, readiness, instance.env.
    docker exec -i "$cid" koha-mysql "$KOHA_INSTANCE" --batch --raw --skip-column-names \
        < "$DIR/share/ids.sql" > "$DIR/ids.tsv"
    "$PYTHON" "$HERE/export_ids.py" --projection "$DIR/share/projection.json" \
        --tsv "$DIR/ids.tsv" --out "$DIR/koha-ids.json"

    local opac_url="http://127.0.0.1:$OPAC_PORT"
    local oai_url="$opac_url/cgi-bin/koha/oai.pl"
    local sru_url="http://127.0.0.1:$SRU_PORT/biblios"
    wait_for "OAI-PMH" "$oai_url?verb=Identify" "<Identify>"
    wait_for "the OPAC" "$opac_url/cgi-bin/koha/opac-main.pl" "$KOHA_ASSET_SUFFIX"
    wait_for "SRU" "$sru_url?version=1.1&operation=explain" "explainResponse"

    # What the generic OAI-PMH suite (lot L5-c) needs to know of this
    # repository, and how it changes a record here.
    "$PYTHON" "$HERE/oai_repository.py" --dataset "$dataset" \
        --projection "$DIR/share/projection.json" --ids "$DIR/koha-ids.json" \
        --oai-url "$oai_url" --mutate "$HERE/koha.sh" --out "$DIR/oai-repository.json"

    cat > "$DIR/instance.env" <<EOF
SILENE_QUAL_KOHA_OPAC_URL=$opac_url
SILENE_QUAL_KOHA_OAI_URL=$oai_url
SILENE_QUAL_KOHA_SRU_URL=$sru_url
SILENE_QUAL_KOHA_VERSION=$KOHA_VERSION
SILENE_QUAL_KOHA_ASSET_SUFFIX=$KOHA_ASSET_SUFFIX
SILENE_QUAL_KOHA_FLAVOUR=$FLAVOUR
SILENE_QUAL_KOHA_MARCFLAVOUR=$MARCFLAVOUR
SILENE_QUAL_KOHA_CONTAINER=$cid
SILENE_QUAL_KOHA_INSTANCE=$KOHA_INSTANCE
SILENE_QUAL_KOHA_DIR=$DIR
SILENE_QUAL_KOHA_PROJECTION=$DIR/share/projection.json
SILENE_QUAL_KOHA_IDS=$DIR/koha-ids.json
SILENE_QUAL_DATASET=$dataset
SILENE_QUAL_OAI_REPOSITORY=$DIR/oai-repository.json
EOF
    log "ready: $oai_url (instance.env in $DIR)"
    echo "$oai_url"
}

# The harness's own changes to the instance's records (container/mutate.pl).
cmd_mutate() {
    local cid ids
    case "$ACTION" in
        modify | hide | show | delete | hide-items | show-items) ;;
        *) usage ;;
    esac
    cid="$(koha_container)"
    if [ -z "$cid" ]; then
        log "no running Koha instance in project $PROJECT"
        return 1
    fi
    ids="$(cat)"
    printf '%s\n' "$ids" |
        docker exec -i "$cid" koha-shell "$KOHA_INSTANCE" -c "perl /silene/mutate.pl $ACTION"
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
