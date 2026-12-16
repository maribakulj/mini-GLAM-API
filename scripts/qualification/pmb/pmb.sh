#!/usr/bin/env bash
# The PMB qualification harness (lot L5-j0; decisions D-5, I-47, I-48):
# PMB 8.1 from the publisher's own archive, run by PHP's built-in server on
# the host, its database on a MariaDB the caller provides (the mariadb:11.4
# service in CI), installed and configured through PMB's own forms, and
# populated with the PMB projection of silene-synthetic-v1 in UNIMARC.
# Never a third-party image (I-47).
#
# Usage: scripts/qualification/pmb/pmb.sh COMMAND [ACTION]
#   install  install an instance and populate it (install.sh)
#   mutate   change records of the running instance (the generic suite):
#            ACTION is modify (title + " (révisé)"), hide (the reserved
#            status, hidden at the OPAC), show (the default status again)
#            or delete (the catalogue's own deletion); the dataset ids come
#            on stdin, one per line. The repository then refreshes the
#            set (an Identify request once its cache has expired), which is
#            how PMB lists what left it as deleted. The
#            descriptor (oai-repository.json) is kept current. Only the
#            harness changes PMB: Silene never writes to it
#   logs     collect the instance's logs into DIR/logs
#   stop     stop PHP's server (stop.sh); the database is left in place
#
# One instance per host: PHP's server listens on 127.0.0.1:63201. Needs
# PHP 8.3 (curl, dom, gd, iconv, intl, mbstring, mysqli, xml, xsl, zip),
# the mysql client, curl, unzip, sha256sum and python3.
#
# install, from scratch:
#   1. downloads PMB's archive from the publisher's forge (PMB Services,
#      forge.sigb.net: public, no account, CeCILL 2.1 licence) and checks
#      its SHA-256, pinned below as the forge publishes it; checks the
#      version includes/config.inc.php declares; unpacks it into DIR/www;
#   2. creates the database and its user (MariaDB administrator access);
#   3. starts PHP's built-in server on DIR/www, detached;
#   4. installs PMB by the installer's own form (tables/install_rep.php,
#      an existing database, the essential data, no thesaurus);
#   5. projects the dataset (project.py) and sets PMB up through its
#      administration's forms (populate.py setup): the database update,
#      the reserved status, the two UNIMARC imports, the set of public
#      records and the outgoing OAI connector's source;
#   6. checks what PMB holds (records by status, every canary in the
#      database) and writes the descriptor of the OAI repository for the
#      generic suite (oai_repository.py, oai-repository.json) and
#      instance.env.
#
# A failure of PMB itself is the attempt's failure (I-47: one attempt, no
# second try). A download the forge refuses or cuts is an infrastructure
# failure, which does not count (I-48): exit status 75, and the JSON report
# named by SILENE_QUAL_REPORT says "not_run" with the reason.
#
# Environment:
#   SILENE_QUAL_WORKDIR          parent directory (default /tmp/silene-qualification)
#   SILENE_QUAL_PMB_DIR          instance directory (default $WORKDIR/pmb)
#   SILENE_QUAL_DATASET          silene-synthetic-v1.json (generated with seed
#                                20261214 into the instance directory if unset)
#   SILENE_QUAL_REPORT           JSON report written when the job is not run
#   SILENE_QUAL_DB_HOST          MariaDB host (default 127.0.0.1)
#   SILENE_QUAL_DB_PORT          MariaDB port (default 3306)
#   SILENE_QUAL_DB_ROOT_USER     MariaDB administrator (default root)
#   SILENE_QUAL_DB_ROOT_PASSWORD its password; empty means root over the
#                                local socket (sandbox), set in CI
#
# Every pin below changes by a pull request only, and the job then runs
# again: a new archive is a new qualification.
set -euo pipefail

# PMB 8.1.1.8 (branch V8.1.1, "compatibilité PHP 8.3"), published on
# 2026-12-11 on https://forge.sigb.net/projects/pmb/files with this SHA-256.
PMB_VERSION="8.1.1.8"
PMB_RELEASE="8.1.1"
PMB_PATCH="8"
PMB_ARCHIVE_URL="https://forge.sigb.net/attachments/download/5640/pmb8.1.1.8.zip"
PMB_ARCHIVE_SHA256="1ac4ce35c9b77cf437bf42a6c342d4c7494683d8d60e4c648533a33bedf017e7"

SITE_PORT="63201"
SITE_URL="http://127.0.0.1:$SITE_PORT/pmb/"
# A throwaway instance: none of these is a secret.
DB_NAME="pmb_qualification"
DB_USER="silene_pmb"
DB_PASSWORD="silene-qual-pmb"
SECRET_PASS="silene-qual-pmb-secret"

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(git -C "$HERE" rev-parse --show-toplevel 2>/dev/null || (cd "$HERE/../../.." && pwd))"
PYTHON="${PYTHON:-python3}"
PHP="${PHP:-php}"

usage() {
    printf 'usage: %s install|logs|stop\n' "$0" >&2
    printf '       %s mutate modify|hide|show|delete < ids\n' "$0" >&2
    exit 2
}

COMMAND="${1:-}"
ACTION="${2:-}"
WORKDIR="${SILENE_QUAL_WORKDIR:-/tmp/silene-qualification}"
DIR="${SILENE_QUAL_PMB_DIR:-$WORKDIR/pmb}"
DB_HOST="${SILENE_QUAL_DB_HOST:-127.0.0.1}"
DB_PORT="${SILENE_QUAL_DB_PORT:-3306}"
DB_ROOT_USER="${SILENE_QUAL_DB_ROOT_USER:-root}"
DB_ROOT_PASSWORD="${SILENE_QUAL_DB_ROOT_PASSWORD:-}"
DOCROOT="$DIR/www"
PMB_ROOT="$DOCROOT/pmb"

log() { printf '[pmb] %s\n' "$*" >&2; }

# SQL on stdin.
db_admin() {
    if [ -n "$DB_ROOT_PASSWORD" ]; then
        MYSQL_PWD="$DB_ROOT_PASSWORD" mysql --protocol=TCP -h "$DB_HOST" -P "$DB_PORT" -u "$DB_ROOT_USER"
    else
        mysql -u root
    fi
}

db_pmb() {
    MYSQL_PWD="$DB_PASSWORD" mysql --protocol=TCP -h "$DB_HOST" -P "$DB_PORT" -u "$DB_USER" \
        --default-character-set=utf8mb4 "$DB_NAME" "$@"
}

# Not run: an infrastructure failure, not the attempt's (I-48).
# The evidence, one line each, in the file $2 if given.
not_run() {
    local reason="$1" evidence="${2:-/dev/null}"
    log "not run: $reason"
    if [ -n "${SILENE_QUAL_REPORT:-}" ]; then
        "$PYTHON" - "$SILENE_QUAL_REPORT" "$reason" "$PMB_VERSION" "$evidence" <<'PY'
import json, sys
path, reason, version, evidence_file = sys.argv[1:5]
with open(evidence_file, encoding="utf-8") as fh:
    evidence = [line.rstrip("\n") for line in fh if line.strip()]
report = {"status": "not_run", "reason": reason, "software": "PMB",
          "version_attempted": version, "qualifies": False, "evidence": evidence}
with open(path, "w", encoding="utf-8") as fh:
    json.dump(report, fh, indent=2)
PY
    fi
    exit 75
}

# Whether this machine reaches the forge at all, and the network beyond it:
# what tells an unreachable forge from a broken runner.
reachability() {
    local host url code error
    host="${PMB_ARCHIVE_URL#https://}"
    host="${host%%/*}"
    printf 'address of %s: %s\n' "$host" "$(getent ahostsv4 "$host" | awk 'NR == 1 {print $1}')"
    for url in "https://$host/" "http://$host/" "https://github.com/"; do
        code="$(curl -sS -o /dev/null -w '%{http_code}' --connect-timeout 20 --max-time 60 "$url" 2>"$DIR/curl.err")" || true
        error="$(head -n 1 "$DIR/curl.err")"
        printf '%s: HTTP %s%s\n' "$url" "$code" "${error:+ ($error)}"
    done
    rm -f "$DIR/curl.err"
}

# ---------------------------------------------------------------------------
# install
# ---------------------------------------------------------------------------

fetch_archive() {
    local zip="$DIR/pmb$PMB_VERSION.zip"
    # A copy already there (the CI cache keyed on the SHA-256, I-50, or an
    # earlier run) is used only if its bytes are the pinned ones; any other
    # copy is discarded and the forge is asked again.
    if [ -f "$zip" ]; then
        if printf '%s  %s\n' "$PMB_ARCHIVE_SHA256" "$zip" | sha256sum --check --status; then
            log "archive already present (CI cache or an earlier run), SHA-256 matches"
        else
            log "discarding $zip: sha256 $(sha256sum "$zip" | cut -d' ' -f1), not the pinned one"
            rm -f "$zip"
        fi
    fi
    if [ ! -f "$zip" ]; then
        log "downloading $PMB_ARCHIVE_URL"
        local attempt error evidence=""
        for attempt in 1 2 3; do
            if error="$(curl -fsSL --connect-timeout 30 --max-time 900 -o "$zip.part" "$PMB_ARCHIVE_URL" 2>&1)"; then
                break
            fi
            log "download attempt $attempt failed: $error"
            evidence="${evidence}attempt $attempt: $error"$'\n'
            if [ "$attempt" = 3 ]; then
                { printf '%s' "$evidence"; reachability; } >"$DIR/download-failed.txt"
                not_run "the publisher's forge did not serve $PMB_ARCHIVE_URL" "$DIR/download-failed.txt"
            fi
            sleep $((attempt * 30))
        done
        mv "$zip.part" "$zip"
    fi
    if ! printf '%s  %s\n' "$PMB_ARCHIVE_SHA256" "$zip" | sha256sum --check --status; then
        log "SHA-256 mismatch for $zip (expected $PMB_ARCHIVE_SHA256, got $(sha256sum "$zip" | cut -d' ' -f1))"
        return 1
    fi
    log "archive verified: sha256 $PMB_ARCHIVE_SHA256"
    # Unpacked afresh each time: PMB's installer renames itself and writes
    # its connection files into the tree.
    rm -rf "$DOCROOT" "$DIR/unpack"
    mkdir -p "$DIR/unpack" "$DOCROOT"
    unzip -q "$zip" -d "$DIR/unpack"
    mv "$DIR/unpack/pmb" "$PMB_ROOT"
    rmdir "$DIR/unpack"
    local declared
    # shellcheck disable=SC2016 # PHP's own "$" in the pattern
    declared="$(sed -n 's/^\$pmb_version_brut = "\([^"]*\)";.*/\1/p' "$PMB_ROOT/includes/config.inc.php")"
    # shellcheck disable=SC2016 # PHP's own "$" in the pattern
    declared="$declared.$(sed -n 's/^\$pmb_version_patch = "\([^"]*\)";.*/\1/p' "$PMB_ROOT/includes/config.inc.php")"
    if [ "$declared" != "$PMB_RELEASE.$PMB_PATCH" ]; then
        log "the archive declares PMB $declared, not $PMB_RELEASE.$PMB_PATCH"
        return 1
    fi
    log "unpacked PMB $declared into $PMB_ROOT"
}

create_database() {
    db_admin <<SQL
DROP DATABASE IF EXISTS \`$DB_NAME\`;
CREATE DATABASE \`$DB_NAME\` CHARACTER SET utf8 COLLATE utf8_unicode_ci;
CREATE USER IF NOT EXISTS '$DB_USER'@'%' IDENTIFIED BY '$DB_PASSWORD';
CREATE USER IF NOT EXISTS '$DB_USER'@'localhost' IDENTIFIED BY '$DB_PASSWORD';
GRANT ALL PRIVILEGES ON \`$DB_NAME\`.* TO '$DB_USER'@'%';
GRANT ALL PRIVILEGES ON \`$DB_NAME\`.* TO '$DB_USER'@'localhost';
FLUSH PRIVILEGES;
SQL
    log "database $DB_NAME ready on $DB_HOST:$DB_PORT"
}

server_up() { curl -s -o /dev/null --max-time 5 "$SITE_URL"; }

start_server() {
    if [ -f "$DIR/php-server.pid" ] && kill -0 "$(cat "$DIR/php-server.pid")" 2>/dev/null && server_up; then
        log "PHP server already running on $SITE_URL"
        return 0
    fi
    # PMB's OAI address is ws/connector_out.php?source_id=N: a query string
    # in a base URL, which OAI-PMH 2.0 does not provide for (§3.1.1) and
    # Silene refuses. The router answers at ws/oai/N as well, as an
    # administrator's rewrite rule would (Apache: RewriteRule
    # ^ws/oai/([0-9]+)$ ws/connector_out.php?source_id=$1 [QSA]); every
    # other request is PHP's built-in server's own.
    cat >"$DIR/router.php" <<'PHP'
<?php
$path = rawurldecode(parse_url($_SERVER['REQUEST_URI'], PHP_URL_PATH) ?: '/');
if (preg_match('#^/pmb/ws/oai/([0-9]+)$#', $path, $m)) {
    $query = $_SERVER['QUERY_STRING'] ?? '';
    $_SERVER['QUERY_STRING'] = 'source_id=' . $m[1] . ($query !== '' ? '&' . $query : '');
    $_GET = ['source_id' => $m[1]] + $_GET;
    $_REQUEST = ['source_id' => $m[1]] + $_REQUEST;
    $script = $_SERVER['DOCUMENT_ROOT'] . '/pmb/ws/connector_out.php';
    $_SERVER['SCRIPT_NAME'] = '/pmb/ws/connector_out.php';
    $_SERVER['PHP_SELF'] = '/pmb/ws/connector_out.php';
    $_SERVER['SCRIPT_FILENAME'] = $script;
    chdir(dirname($script));
    require $script;
    return true;
}
return false;
PHP
    log "starting PHP $("$PHP" -r 'echo PHP_VERSION;') built-in server on $SITE_URL"
    # The settings PMB's installer recommends (tables/install.php,
    # requirements), the time zone in UTC like the database's.
    setsid nohup "$PHP" -d memory_limit=1G -d max_execution_time=0 -d max_input_vars=50000 \
        -d post_max_size=64M -d upload_max_filesize=64M -d date.timezone=UTC \
        -d display_errors=0 -d log_errors=1 \
        -S "127.0.0.1:$SITE_PORT" -t "$DOCROOT" "$DIR/router.php" >"$DIR/php-server.log" 2>&1 </dev/null &
    echo $! >"$DIR/php-server.pid"
    local _
    for _ in $(seq 1 30); do
        server_up && return 0
        sleep 1
    done
    log "PHP server did not answer; see $DIR/php-server.log"
    return 1
}

install_pmb() {
    log "installing PMB through tables/install_rep.php"
    local status
    status="$(curl -sS -o "$DIR/install-report.html" -w '%{http_code}' \
        --data-urlencode "Submit=OK" \
        --data-urlencode "install_lang=fr_FR" \
        --data-urlencode "dbhost=$DB_HOST:$DB_PORT" \
        --data-urlencode "usermysql=$DB_USER" \
        --data-urlencode "passwdmysql=$DB_PASSWORD" \
        --data-urlencode "dbnamedbhost=$DB_NAME" \
        --data-urlencode "secretpass=$SECRET_PASS" \
        --data-urlencode "charset=utf-8" \
        --data-urlencode "essential=1" \
        --data-urlencode "thesaurus=aucun" \
        --data-urlencode "indexint=aucun" \
        "${SITE_URL}tables/install_rep.php")"
    local tables
    tables="$(db_pmb -N -e "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='$DB_NAME'")"
    if [ "$status" != 200 ] || [ "$tables" -lt 100 ] \
        || [ -z "$(db_pmb -N -e "SELECT valeur_param FROM parametres WHERE type_param='pmb' AND sstype_param='bdd_version'")" ]; then
        log "installation failed (HTTP $status, $tables tables); see $DIR/install-report.html"
        return 1
    fi
    log "installed (HTTP $status, $tables tables)"
}

check_instance() {
    # Records by status, and every placed canary in PMB's database.
    "$PYTHON" - "$DIR/projection.json" "$DIR/pmb-setup.json" "$DIR/notices.tsv" "$DIR/canaries.tsv" <<'PY'
import json, sys
projection, setup = (json.load(open(p, encoding="utf-8")) for p in sys.argv[1:3])
rows = [l.split("\t") for l in open(sys.argv[3], encoding="utf-8").read().splitlines() if l]
statuses = {}
for row in rows:
    statuses[int(row[1])] = statuses.get(int(row[1]), 0) + 1
found = set(open(sys.argv[4], encoding="utf-8").read().split())
missing = [c for c in projection["canaries"] if c["token"] not in found]
print(f"[pmb] records by status: {statuses}; canaries placed: "
      f"{len(projection['canaries']) - len(missing)}/{len(projection['canaries'])}", file=sys.stderr)
if missing:
    print(f"[pmb] canaries missing from PMB's database: {missing[:3]}", file=sys.stderr)
    sys.exit(1)
PY
}

cmd_install() {
    mkdir -p "$DIR"
    case "$DIR" in
        "$ROOT"*)
            log "refusing to install inside the repository: $DIR"
            return 2
            ;;
    esac
    : > "$DIR/setup.log"
    local started=$SECONDS

    # 1-4. The archive, the database, the server, PMB's installer.
    fetch_archive
    create_database
    start_server
    install_pmb

    # 5. The projection, and PMB's administration forms.
    local dataset="${SILENE_QUAL_DATASET:-$DIR/silene-synthetic-v1.json}"
    if [ ! -f "$dataset" ]; then
        log "generating silene-synthetic-v1 (seed 20261214)"
        "$PYTHON" "$ROOT/scripts/qualification/make_dataset.py" --seed 20261214 --out "$dataset"
    fi
    "$PYTHON" "$HERE/project.py" --dataset "$dataset" --out "$DIR"
    "$PYTHON" "$HERE/populate.py" setup --base-url "$SITE_URL" --database "$DB_NAME" \
        --projection "$DIR/projection.json" --import-dir "$PMB_ROOT/admin/import" --out "$DIR" \
        2>&1 | tee -a "$DIR/setup.log" >&2
    if [ "${PIPESTATUS[0]}" != 0 ]; then
        return 1
    fi

    # 6. What PMB holds, the descriptor and instance.env.
    db_pmb -B -N -e "SELECT notice_id, statut, n_resume FROM notices ORDER BY notice_id" > "$DIR/notices.tsv"
    db_pmb -B -N -e "SELECT CONCAT_WS(' ', tit1, n_resume, index_l) FROM notices
        UNION ALL SELECT libelle_categorie FROM categories" \
        | grep -o 'SILENECANARY[0-9a-f]*' | sort -u > "$DIR/canaries.tsv" || true
    check_instance
    "$PYTHON" "$HERE/oai_repository.py" --dataset "$dataset" --projection "$DIR/projection.json" \
        --setup "$DIR/pmb-setup.json" --notices "$DIR/notices.tsv" \
        --mutate "$HERE/pmb.sh" --out "$DIR/oai-repository.json"
    local oai_url
    oai_url="$("$PYTHON" -c 'import json,sys; print(json.load(open(sys.argv[1]))["oai_url"])' "$DIR/pmb-setup.json")"
    local identify
    identify="$(curl -fsS "$oai_url?verb=Identify")"
    if ! printf '%s' "$identify" | grep -q '<protocolVersion>2.0</protocolVersion>'; then
        log "the OAI repository does not answer Identify: $identify"
        return 1
    fi

    cat > "$DIR/instance.env" <<EOF
SILENE_QUAL_PMB_URL=$SITE_URL
SILENE_QUAL_PMB_OAI_URL=$oai_url
SILENE_QUAL_PMB_VERSION=$PMB_VERSION
SILENE_QUAL_PMB_DIR=$DIR
SILENE_QUAL_PMB_PROJECTION=$DIR/projection.json
SILENE_QUAL_DATASET=$dataset
SILENE_QUAL_OAI_REPOSITORY=$DIR/oai-repository.json
EOF
    log "ready in $((SECONDS - started)) s: $SITE_URL, OAI $oai_url (instance.env in $DIR)"
    echo "$oai_url"
}

# ---------------------------------------------------------------------------
# mutate, logs, stop
# ---------------------------------------------------------------------------

# The harness's own changes to the instance's records.
cmd_mutate() {
    local ids notices list reserved
    case "$ACTION" in
        modify | hide | show | delete) ;;
        *) usage ;;
    esac
    if [ ! -f "$DIR/oai-repository.json" ]; then
        log "no PMB instance described in $DIR"
        return 1
    fi
    ids="$(cat)"
    notices="$(printf '%s\n' "$ids" | "$PYTHON" "$HERE/oai_repository.py" ids --descriptor "$DIR/oai-repository.json")"
    list="$(printf '%s\n' "$notices" | paste -sd, -)"
    reserved="$("$PYTHON" -c 'import json,sys; print(int(json.load(open(sys.argv[1]))["status_reserved"]))' "$DIR/pmb-setup.json")"
    # What the record form saves for these changes: the title or the
    # status, and the date of last change, which is the OAI datestamp.
    case "$ACTION" in
        modify) db_pmb -e "UPDATE notices SET tit1 = CONCAT(tit1, ' (révisé)'), update_date = NOW() WHERE notice_id IN ($list)" ;;
        hide) db_pmb -e "UPDATE notices SET statut = $reserved, update_date = NOW() WHERE notice_id IN ($list)" ;;
        show) db_pmb -e "UPDATE notices SET statut = 1, update_date = NOW() WHERE notice_id IN ($list)" ;;
        delete)
            # shellcheck disable=SC2086 # one argument per notice id
            "$PYTHON" "$HERE/populate.py" delete --base-url "$SITE_URL" --database "$DB_NAME" \
                --notice-id $notices
            if [ "$(db_pmb -N -e "SELECT COUNT(*) FROM notices WHERE notice_id IN ($list)")" != "0" ]; then
                log "PMB did not delete records $list"
                return 1
            fi
            ;;
    esac
    "$PYTHON" "$HERE/populate.py" refresh --out "$DIR"
    printf '%s\n' "$ids" | "$PYTHON" "$HERE/oai_repository.py" apply \
        --descriptor "$DIR/oai-repository.json" --action "$ACTION"
}

cmd_logs() {
    mkdir -p "$DIR/logs"
    local f
    for f in php-server.log setup.log install-report.html; do
        [ -f "$DIR/$f" ] && cp "$DIR/$f" "$DIR/logs/"
    done
    [ -f "$PMB_ROOT/temp/journal.log" ] && cp "$PMB_ROOT/temp/journal.log" "$DIR/logs/"
    return 0
}

cmd_stop() {
    if [ -f "$DIR/php-server.pid" ] && kill -0 "$(cat "$DIR/php-server.pid")" 2>/dev/null; then
        kill "$(cat "$DIR/php-server.pid")"
        log "stopped PHP's server"
    else
        log "no running PHP server in $DIR"
    fi
    rm -f "$DIR/php-server.pid"
}

case "$COMMAND" in
    install) cmd_install ;;
    mutate) cmd_mutate ;;
    logs) cmd_logs ;;
    stop) cmd_stop ;;
    *) usage ;;
esac
