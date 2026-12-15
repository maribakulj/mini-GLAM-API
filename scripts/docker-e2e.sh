#!/usr/bin/env bash
# End-to-end Docker journey (phase 2, R2.19; TST-19 in lots L7-c, L7-e).
#
#   build → start → configure → publish → search → restart → migrate
#
# 0. With PREVIOUS_IMAGE set: pulls it (three attempts, then a failure that
#    names the likely causes) and, with PREVIOUS_IDENTITY, verifies its
#    cosign signature by digest before anything else (decision I-23).
# 1. Starts (or reuses) an Elasticsearch and seeds a small heritage index.
# 2. With PREVIOUS_IMAGE or PREVIOUS_REF set: starts that version on a fresh
#    state volume, creates a public API key and saves a configuration
#    naming the test index, then stops it.
# 3. Starts the current image on the SAME volume with its own command,
#    `silene run` (decision I-12): when the previous version left an older
#    state schema, the data must be backed up before the migration, so the
#    script checks the automatic backup (I-10 manifest, checksums, the
#    schema it holds) and the "Data migrated" line; with no schema change,
#    that nothing was backed up. The previous version's configuration
#    must be the active configuration revision (decision I-31: its
#    config/silene.yaml imported as revision 1, then set aside).
# 4. Configures and publishes through the Admin API, searches and fetches
#    a record with the public key (created by the previous version when
#    there is one), checks that key is not an admin key.
# 5. Restarts the container and checks configuration (the same active
#    revision), key and search survive.
# 6. Backs up in the container (`silene backup create`) and restores the
#    archive into a fresh volume (`silene backup restore`, decisions I-10,
#    I-33): the configuration, the key and the OAI identity come back,
#    the publication suspended until resumed. Then, under `--restart
#    unless-stopped` and SILENE_SUPERVISOR=container, a restore prepared
#    from the admin API is applied by "restart now" (exit 75, started
#    again by Docker).
#
# Every container uses the host network. Variables:
#   BACKEND_URL     Elasticsearch to use (default http://127.0.0.1:9200);
#                   started from ES_IMAGE when nothing answers there.
#   ES_IMAGE        default docker.elastic.co/elasticsearch/elasticsearch:8.15.3
#   IMAGE           the current image, already built (release.yml loads the
#                   release candidate); empty builds the working tree.
#   PREVIOUS_IMAGE  image of the previous release (pulled when absent, in
#                   three spaced attempts, then a failure); takes
#                   precedence over PREVIOUS_REF. release.yml (TST-19)
#                   sets it, never PREVIOUS_REF.
#   PREVIOUS_IDENTITY  with PREVIOUS_IMAGE: the certificate identity of its
#                   keyless signature (release.yml@refs/tags/<previous
#                   tag>); the image is verified with `cosign verify` by
#                   its registry digest, then run by that digest. Needs
#                   cosign.
#   PREVIOUS_REF    git ref of the previous version, built from source
#                   (ci.yml: the upgrade from main, not TST-19); empty (and
#                   no PREVIOUS_IMAGE) skips the migration.
#   API_PORT        default 8000.
#   E2E_BUILD_CA    PEM file trusted during image builds (TLS-intercepting
#                   proxies); the shipped Dockerfile is not modified.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND_URL="${BACKEND_URL:-http://127.0.0.1:9200}"
ES_IMAGE="${ES_IMAGE:-docker.elastic.co/elasticsearch/elasticsearch:8.15.3}"
PREVIOUS_REF="${PREVIOUS_REF:-}"
PREVIOUS_IMAGE="${PREVIOUS_IMAGE:-}"
PREVIOUS_IDENTITY="${PREVIOUS_IDENTITY:-}"
OIDC_ISSUER="https://token.actions.githubusercontent.com"
IMAGE="${IMAGE:-}"
API_PORT="${API_PORT:-8000}"
API="http://127.0.0.1:${API_PORT}"
ADMIN_KEY="e2e-admin-key-0123456789abcdefghij"
INDEX="silene-e2e-records"
RUN_ID="silene-e2e-$$"
VOLUME="${RUN_ID}-home"
VOLUME_B="${RUN_ID}-home-b"
WORK="$(mktemp -d)"
STARTED_ES=""

log() { printf '\n== %s\n' "$*"; }
fail() { printf 'FAIL: %s\n' "$*" >&2; exit 1; }

cleanup() {
  status=$?
  if [ "$status" -ne 0 ]; then
    for c in "${RUN_ID}-api" "${RUN_ID}-prev"; do
      docker logs "$c" 2>&1 | tail -60 || true
    done
  fi
  docker rm -f "${RUN_ID}-api" "${RUN_ID}-prev" >/dev/null 2>&1 || true
  if [ -n "$STARTED_ES" ]; then
    docker rm -f "$STARTED_ES" >/dev/null 2>&1 || true
  fi
  docker volume rm -f "$VOLUME" "$VOLUME_B" >/dev/null 2>&1 || true
  if [ -d "$WORK/previous" ]; then
    git -C "$ROOT" worktree remove --force "$WORK/previous" >/dev/null 2>&1 || true
  fi
  rm -rf "$WORK"
  exit "$status"
}
trap cleanup EXIT

wait_for() {  # url, seconds
  for _ in $(seq 1 "$2"); do
    curl -fs -o /dev/null "$1" && return 0
    sleep 1
  done
  fail "$1 did not answer within $2 s"
}

build() {  # context dir, tag
  local context="$1" tag="$2" dockerfile="$1/Dockerfile" extra=()
  if [ -n "${E2E_BUILD_CA:-}" ]; then
    dockerfile="$WORK/Dockerfile.$(basename "$tag" | tr ':' '-')"
    awk '{print} /^FROM /{print "COPY --from=e2eca ca.pem /usr/local/share/ca-certificates/e2e.crt"; print "ENV PIP_CERT=/usr/local/share/ca-certificates/e2e.crt SSL_CERT_FILE=/usr/local/share/ca-certificates/e2e.crt"}' \
      "$context/Dockerfile" > "$dockerfile"
    mkdir -p "$WORK/ca" && cp "$E2E_BUILD_CA" "$WORK/ca/ca.pem"
    extra=(--build-context "e2eca=$WORK/ca" --network host)
    for var in HTTP_PROXY HTTPS_PROXY NO_PROXY http_proxy https_proxy no_proxy; do
      [ -n "${!var:-}" ] && extra+=(--build-arg "$var=${!var}")
    done
  fi
  docker build -q -f "$dockerfile" "${extra[@]}" -t "$tag" "$context" >/dev/null
}

start_api() {  # name, image, command...
  local name="$1" image="$2"
  shift 2
  docker run -d --name "$name" --network host \
    -v "$VOLUME:/var/lib/silene" \
    -e SILENE_BOOTSTRAP_ADMIN_KEY="$ADMIN_KEY" \
    -e SILENE_ENV=development \
    "$image" "$@" >/dev/null
  wait_for "$API/v1/livez" 60
}

in_volume() {  # image, python code: run it on the state volume, no network
  docker run --rm --network none -v "$VOLUME:/var/lib/silene" "$1" python -c "$2"
}

# Schema version of the state database on the volume (0: none yet).
STATE_SCHEMA_PY="
import sqlite3
from app.update.backup import Layout
path = Layout.current().state_db
if not path.exists():
    print(0)
else:
    c = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    print(c.execute('SELECT MAX(version) FROM schema_version').fetchone()[0] or 0)"
# Backups taken before a migration (the first start of a version older
# than the configuration revisions also takes a "pre-revisions" one, I-31).
PRE_UPDATE_GLOB="auto-*-pre-update-*.silene-backup"
COUNT_BACKUPS_PY="
from app.update.backup import Layout
print(len(list(Layout.current().backups_dir.glob('$PRE_UPDATE_GLOB'))))"

admin() {  # method, path, [json body]
  if [ $# -ge 3 ]; then
    curl -sS --fail-with-body -X "$1" -H "x-api-key: $ADMIN_KEY" -H 'content-type: application/json' \
      --data "$3" "$API$2"
  else
    curl -sS --fail-with-body -X "$1" -H "x-api-key: $ADMIN_KEY" "$API$2"
  fi
}

json() {  # python expression on `d` (parsed stdin)
  python3 -c "import json,sys; d=json.load(sys.stdin); print($1)"
}

# --- 0. previous image: pulled and verified before anything starts -------
# I-23: what operators installed, or nothing: a missing image is an error.
pull_previous() {
  local attempt
  for attempt in 1 2 3; do
    if docker pull -q "$PREVIOUS_IMAGE" >/dev/null; then
      return 0
    fi
    if [ "$attempt" -lt 3 ]; then
      log "pull of $PREVIOUS_IMAGE failed (attempt $attempt of 3), retrying in $((attempt * 15)) s"
      sleep "$((attempt * 15))"
    fi
  done
  fail "previous image $PREVIOUS_IMAGE cannot be pulled after 3 attempts: the registry is unavailable, the package is private (make it public), or the image was deleted"
}

if [ -n "$PREVIOUS_IMAGE" ]; then
  log "previous image $PREVIOUS_IMAGE"
  if ! docker image inspect "$PREVIOUS_IMAGE" >/dev/null 2>&1; then
    pull_previous
  fi
  if [ -n "$PREVIOUS_IDENTITY" ]; then
    command -v cosign >/dev/null || fail "cosign is required to verify $PREVIOUS_IMAGE"
    repo="${PREVIOUS_IMAGE%:*}"
    digest="$(docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$PREVIOUS_IMAGE" \
      | grep -F "$repo@sha256:" | head -n 1 || true)"
    [ -n "$digest" ] || fail "$PREVIOUS_IMAGE has no registry digest: pull it from its registry"
    log "verify the signature of $digest ($PREVIOUS_IDENTITY)"
    cosign verify "$digest" --certificate-identity "$PREVIOUS_IDENTITY" \
      --certificate-oidc-issuer "$OIDC_ISSUER" --certificate-github-workflow-trigger push >/dev/null \
      || fail "the signature of $digest does not verify for $PREVIOUS_IDENTITY"
    PREVIOUS_IMAGE="$digest"  # run exactly what was verified
  fi
fi

# --- 1. backend and heritage corpus --------------------------------------
log "backend"
if ! curl -fs -o /dev/null "$BACKEND_URL"; then
  STARTED_ES="${RUN_ID}-es"
  docker run -d --name "$STARTED_ES" --network host \
    -e discovery.type=single-node -e xpack.security.enabled=false \
    -e "ES_JAVA_OPTS=-Xms512m -Xmx512m" "$ES_IMAGE" >/dev/null
  wait_for "$BACKEND_URL/_cluster/health?wait_for_status=yellow" 180
fi
curl -fsS -X DELETE "$BACKEND_URL/$INDEX" -o /dev/null 2>/dev/null || true
curl -fsS -X PUT "$BACKEND_URL/$INDEX" -H 'content-type: application/json' -d '{
  "mappings": {"properties": {
    "id": {"type": "keyword"}, "type": {"type": "keyword"},
    "title": {"type": "text", "fields": {"keyword": {"type": "keyword"}}},
    "description": {"type": "text"}, "creator_csv": {"type": "text"}}}}' -o /dev/null
python3 - "$BACKEND_URL" "$INDEX" <<'PY'
import json, sys, urllib.request
url, index = sys.argv[1], sys.argv[2]
docs = [
    {"id": "ark:/12148/btv1b8490076p", "type": "map", "title": "Carte de Cassini, feuille 1",
     "description": "Gravure aquarellée", "creator_csv": "Cassini"},
    {"id": "FRAD075_3Fi_12", "type": "photograph", "title": "Pont Neuf, crue de 1910",
     "description": "Tirage argentique", "creator_csv": "Anonyme"},
    {"id": "inv. 1987.4.12", "type": "object", "title": "Carte postale : Bécon-les-Bruyères",
     "description": "Éditeur inconnu", "creator_csv": "Éditions Lévy"},
]
lines = []
for doc in docs:
    lines += [json.dumps({"index": {"_index": index, "_id": doc["id"]}}), json.dumps(doc)]
req = urllib.request.Request(f"{url}/_bulk?refresh=true", data=("\n".join(lines) + "\n").encode(),
                             headers={"content-type": "application/x-ndjson"}, method="POST")
body = json.load(urllib.request.urlopen(req))
assert not body["errors"], body
PY
docker volume create "$VOLUME" >/dev/null

# --- 2. previous version: create state + a public key -------------------
PUBLIC_KEY=""
PREVIOUS=""
if [ -n "$PREVIOUS_IMAGE" ]; then
  log "previous version (image $PREVIOUS_IMAGE)"
  PREVIOUS="$PREVIOUS_IMAGE"
elif [ -n "$PREVIOUS_REF" ]; then
  log "previous version ($PREVIOUS_REF)"
  git -C "$ROOT" worktree add --detach "$WORK/previous" "$PREVIOUS_REF" >/dev/null 2>&1 \
    || fail "cannot check out $PREVIOUS_REF"
  if [ ! -f "$WORK/previous/app/env.py" ]; then
    # A ref from before the rename to Silene: it had no installation to
    # carry over (EGG-API was never deployed), so there is nothing to migrate.
    log "skipped: $PREVIOUS_REF predates the Silene rename"
    PREVIOUS_REF=""
  else
    build "$WORK/previous" silene:e2e-previous
    PREVIOUS=silene:e2e-previous
  fi
fi
if [ -n "$PREVIOUS" ]; then
  # Started as every earlier version can be: the lifespan creates the state.
  start_api "${RUN_ID}-prev" "$PREVIOUS" uvicorn app.main:app --host 127.0.0.1 --port "$API_PORT"
  PUBLIC_KEY="$(admin POST /admin/v1/keys '{"key_id": "partner"}' | json 'd["key"]')"
  # A configuration of its own (still unpublished): the current version
  # must carry it over as its active revision.
  PREV_CONFIG="$(admin GET /admin/v1/config | python3 -c "
import json, sys
cfg = json.load(sys.stdin)
cfg['backend'].update(url='$BACKEND_URL', index='$INDEX')
cfg['auth'].pop('bootstrap_admin_key', None)
print(json.dumps(cfg))
")"
  admin PUT /admin/v1/config "$PREV_CONFIG" >/dev/null || fail "previous version: config rejected"
  docker rm -f "${RUN_ID}-prev" >/dev/null
fi

# --- 3. current version on the same volume ------------------------------
if [ -n "$IMAGE" ]; then
  log "current version (image $IMAGE)"
  docker image inspect "$IMAGE" >/dev/null 2>&1 || fail "image $IMAGE is not in the local engine"
  CURRENT="$IMAGE"
else
  log "build current version"
  build "$ROOT" silene:e2e
  CURRENT=silene:e2e
fi
# I-27: the image carries the license it declares.
license_text="$(docker run --rm --network none "$CURRENT" cat /usr/share/doc/silene/LICENSE)" \
  || fail "no /usr/share/doc/silene/LICENSE in $CURRENT"
case "$license_text" in
  *"Apache License"*"Version 2.0"*) ;;
  *) fail "/usr/share/doc/silene/LICENSE in $CURRENT is not the Apache License 2.0" ;;
esac
[ "$(docker run --rm --network none "$CURRENT" python -c "
import importlib.metadata as m; print(m.metadata('silene-api')['License-Expression'])")" = Apache-2.0 ] \
  || fail "the installed package does not declare License-Expression: Apache-2.0"
log "license: Apache-2.0 (LICENSE in the image, package metadata)"
EXPECTED="$(in_volume "$CURRENT" "
from app.storage.migrations import MIGRATIONS; print(max(m.version for m in MIGRATIONS))")"
BEFORE_SCHEMA="$(in_volume "$CURRENT" "$STATE_SCHEMA_PY")"
BEFORE_BACKUPS="$(in_volume "$CURRENT" "$COUNT_BACKUPS_PY")"
log "start current version with silene run (state schema $BEFORE_SCHEMA, this version writes $EXPECTED)"
start_api "${RUN_ID}-api" "$CURRENT" silene run --host 127.0.0.1 --port "$API_PORT"

# I-12: a schema change is backed up first; no change writes no backup.
if [ "$BEFORE_SCHEMA" -gt 0 ] && [ "$BEFORE_SCHEMA" -lt "$EXPECTED" ]; then
  log "backup before migration ($BEFORE_SCHEMA -> $EXPECTED)"
  docker logs "${RUN_ID}-api" 2>&1 | grep "Data migrated" >/dev/null || fail "no 'Data migrated' line at start"
  docker exec "${RUN_ID}-api" python -c "
import sys
from app.update.backup import STATE_MEMBER, Layout, verify
backups = sorted(Layout.current().backups_dir.glob('$PRE_UPDATE_GLOB'))
if len(backups) != $BEFORE_BACKUPS + 1:
    sys.exit(f'expected one new automatic backup, found {len(backups)} (before: $BEFORE_BACKUPS)')
manifest = verify(backups[-1])  # every member against its SHA-256
assert manifest['contains_secrets'] is False, manifest
assert manifest.get('reason') == 'pre-update', manifest
assert manifest['schema_versions'].get(STATE_MEMBER) == $BEFORE_SCHEMA, manifest['schema_versions']
print(backups[-1].name, manifest['schema_versions'])" || fail "no valid backup before the migration"
else
  [ "$(in_volume "$CURRENT" "$COUNT_BACKUPS_PY")" = "$BEFORE_BACKUPS" ] \
    || fail "a backup was written although no schema changed"
  log "no schema to migrate: no backup written, as expected"
fi

# I-31: the previous version's configuration is the active revision.
if [ -n "$PREVIOUS" ]; then
  log "previous configuration carried over as a revision"
  docker exec "${RUN_ID}-api" python -c "
from app.config.revisions import IMPORTED_SUFFIX, RevisionStore
from app.runtime_paths import get_home_dir
store = RevisionStore(get_home_dir())
active = store.active_number()
assert active is not None, 'no configuration revision'
data = store.load_data(active)
assert data['backend']['index'] == '$INDEX', data['backend']
first = store.info(store.numbers()[0])
if first.origin == 'legacy':  # an installation older than the revisions
    legacy = store.legacy_path
    assert not legacy.exists(), legacy
    assert legacy.with_name(legacy.name + IMPORTED_SUFFIX).exists()
    # Backed up before revision 1 (I-12, I-31).
    from app.update.backup import Layout, verify
    taken = sorted(Layout.current().backups_dir.glob('auto-*-pre-revisions.silene-backup'))
    assert len(taken) == 1, taken
    assert verify(taken[0]).get('reason') == 'pre-revisions'
print('active revision', active, 'first', first.origin)" || fail "previous configuration not carried over"
fi

# --- 4. configure, publish, search --------------------------------------
log "unpublished until published"
status="$(curl -s -o /dev/null -w '%{http_code}' "$API/v1/search?q=carte")"
[ "$status" = "503" ] || fail "a fresh install should answer 503 unpublished, got $status"

log "configure and publish"
if [ -z "$PUBLIC_KEY" ]; then
  PUBLIC_KEY="$(admin POST /admin/v1/keys '{"key_id": "partner"}' | json 'd["key"]')"
fi
CONFIG="$(admin GET /admin/v1/config | python3 -c "
import json, sys
cfg = json.load(sys.stdin)
cfg['backend'].update(url='$BACKEND_URL', index='$INDEX')
cfg['auth'].pop('bootstrap_admin_key', None)  # masked; the env var provides it
pub = cfg['publication']
pub['status'] = 'partners'  # partner keys only: anonymous callers get a 401
pub['scope']['visibility'] = {
    'strategy': 'verified_public_surface',
    'evidence': 'end-to-end test index holding public records only',
}
# Default uses: title sorted (title_asc), type faceted.
assert pub['fields']['title']['sort'] and pub['fields']['type']['facet'], pub['fields']
cfg['query_fields']['fields'] = {'title': 'title.keyword'}
print(json.dumps(cfg))
")"
admin PUT /admin/v1/config "$CONFIG" || fail "config rejected"

check_public() {
  local search record status
  search="$(curl -fsS -H "x-api-key: $PUBLIC_KEY" "$API/v1/search?q=carte&sort=title_asc&facet=type")"
  [ "$(echo "$search" | json 'd["total"]')" = "2" ] || fail "search total: $search"
  echo "$search" | json '[r["id"] for r in d["results"]]'
  record="$(curl -fsS -H "x-api-key: $PUBLIC_KEY" "$API/v1/records/ark:%2F12148%2Fbtv1b8490076p")"
  [ "$(echo "$record" | json 'd["id"]')" = "ark:/12148/btv1b8490076p" ] || fail "record: $record"
  status="$(curl -s -o /dev/null -w '%{http_code}' "$API/v1/search?q=carte")"
  [ "$status" = "401" ] || fail "anonymous search should be 401, got $status"
  status="$(curl -s -o /dev/null -w '%{http_code}' -H "x-api-key: $PUBLIC_KEY" "$API/admin/v1/config")"
  [ "$status" = "403" ] || [ "$status" = "401" ] || fail "public key reached admin: $status"
}
log "search"
check_public

# --- 5. restart ---------------------------------------------------------
log "restart"
ACTIVE_REVISION="$(admin GET /admin/v1/config/revisions | json 'd["active"]')"
[ "$ACTIVE_REVISION" != "None" ] || fail "no configuration revision after publishing"
docker restart "${RUN_ID}-api" >/dev/null
wait_for "$API/v1/livez" 60
[ "$(admin GET /admin/v1/config | json 'd["backend"]["index"]')" = "$INDEX" ] || fail "config lost"
[ "$(admin GET /admin/v1/config/revisions | json 'd["active"]')" = "$ACTIVE_REVISION" ] \
  || fail "the active configuration revision changed across a restart"
log "active configuration revision $ACTIVE_REVISION kept"
check_public

SCHEMA="$(docker exec "${RUN_ID}-api" python -c "
import sqlite3
from app.config.manager import ConfigManager
from app.runtime_paths import get_state_db_path
path = get_state_db_path(ConfigManager(require_existing=True).load().storage.sqlite_path)
print(path, file=__import__('sys').stderr)
c = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
print(c.execute('SELECT MAX(version) FROM schema_version').fetchone()[0])")"
[ "$SCHEMA" = "$EXPECTED" ] || fail "state schema at $SCHEMA, expected $EXPECTED"
log "OK (state schema version $SCHEMA${PREVIOUS:+, upgraded from $PREVIOUS (schema $BEFORE_SCHEMA)})"

# --- 6. backup, then restore into a fresh volume (L6-c) -----------------
log "backup in the container"
CREATED="$(docker exec "${RUN_ID}-api" silene backup create --label e2e --json)" \
  || fail "silene backup create failed: $CREATED"
BACKUP_NAME="$(echo "$CREATED" | json 'd["name"]')"
mkdir -m 0755 "$WORK/backup"
docker cp "${RUN_ID}-api:/var/lib/silene/backups/$BACKUP_NAME" "$WORK/backup/$BACKUP_NAME" >/dev/null
chmod 0644 "$WORK/backup/$BACKUP_NAME"
OAI_A="$(admin GET /admin/v1/config | json 'json.dumps(d["oai"], sort_keys=True)')"
REVISION_A="$(admin GET /admin/v1/config/revisions | json 'd["active"]')"
docker rm -f "${RUN_ID}-api" >/dev/null

log "restore $BACKUP_NAME into a fresh volume"
docker volume create "$VOLUME_B" >/dev/null
RESTORED="$(docker run --rm --network none -v "$VOLUME_B:/var/lib/silene" \
  -v "$WORK/backup:/restore:ro" "$CURRENT" silene backup restore "/restore/$BACKUP_NAME" --json)" \
  || fail "silene backup restore failed: $RESTORED"
[ "$(echo "$RESTORED" | json 'd["status"]')" = restored ] || fail "restore: $RESTORED"
docker run -d --name "${RUN_ID}-api" --network host --restart unless-stopped \
  -v "$VOLUME_B:/var/lib/silene" \
  -e SILENE_BOOTSTRAP_ADMIN_KEY="$ADMIN_KEY" -e SILENE_ENV=development \
  -e SILENE_SUPERVISOR=container \
  "$CURRENT" silene run --host 127.0.0.1 --port "$API_PORT" >/dev/null
wait_for "$API/v1/livez" 60

PUBLICATION="$(admin GET /admin/v1/publication)"
[ "$(echo "$PUBLICATION" | json 'd["status"]')" = suspended ] || fail "not suspended: $PUBLICATION"
[ "$(echo "$PUBLICATION" | json 'd["suspension_reason"]')" = "restored_from_backup: $BACKUP_NAME" ] \
  || fail "suspension reason: $PUBLICATION"
status="$(curl -s -o /dev/null -w '%{http_code}' -H "x-api-key: $PUBLIC_KEY" "$API/v1/search?q=carte")"
[ "$status" = "503" ] || fail "a restored publication must be suspended, got $status"
[ "$(admin GET /admin/v1/config | json 'd["backend"]["index"]')" = "$INDEX" ] || fail "config not restored"
[ "$(admin GET /admin/v1/config | json 'json.dumps(d["oai"], sort_keys=True)')" = "$OAI_A" ] \
  || fail "the OAI identity changed with the restore"
REVISION_B="$(admin GET /admin/v1/config/revisions | json 'd["active"]')"
[ "$REVISION_B" -gt "$REVISION_A" ] || fail "revision $REVISION_B is not past $REVISION_A"
admin POST /admin/v1/publication/resume >/dev/null || fail "resume refused after the restore"
log "restored: suspended, then resumed; key and identifiers kept"
check_public

log "restore prepared from the admin API, applied by restart now (exit 75)"
CREATED="$(docker exec "${RUN_ID}-api" silene backup create --label before-late --json)"
LATE_BACKUP="$(echo "$CREATED" | json 'd["name"]')"
admin POST /admin/v1/keys '{"key_id": "late"}' >/dev/null
PREPARED="$(admin POST /admin/v1/restore "{\"backup\": \"$LATE_BACKUP\"}")"
[ "$(echo "$PREPARED" | json 'd["restart"]["available"]')" = True ] \
  || fail "restart now is not offered under SILENE_SUPERVISOR=container: $PREPARED"
admin POST /admin/v1/restart >/dev/null
for _ in $(seq 1 60); do
  [ "$(docker inspect -f '{{.RestartCount}}' "${RUN_ID}-api")" -ge 1 ] && break
  sleep 1
done
[ "$(docker inspect -f '{{.RestartCount}}' "${RUN_ID}-api")" -ge 1 ] || fail "Docker did not restart Silene"
wait_for "$API/v1/livez" 60
[ "$(admin GET /admin/v1/restore | json 'd["last"]["archive"]')" = "$LATE_BACKUP" ] \
  || fail "the prepared restore was not applied at the restart"
status="$(curl -s -o /dev/null -w '%{http_code}' -H "x-api-key: $ADMIN_KEY" "$API/admin/v1/keys/late")"
[ "$status" = "404" ] || fail "a key created after the backup survived its restore ($status)"
[ "$(admin GET /admin/v1/publication | json 'd["status"]')" = suspended ] \
  || fail "the publication is not suspended after the second restore"
log "OK (backup $BACKUP_NAME restored into a fresh volume; restart now applied $LATE_BACKUP)"
