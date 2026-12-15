from __future__ import annotations

import argparse
import contextlib
import json
import sys
import threading
import time
import webbrowser

import uvicorn

from app.cli_config import add_config_parser
from app.config.manager import ConfigManager
from app.config.seed import refuse_renamed_variable
from app.env import env_is_set
from app.errors import AppError
from app.runtime_paths import (
    describe_bootstrap_key_source,
    get_bootstrap_admin_key,
    get_home_dir,
    get_state_db_path,
)
from app.storage.sqlite_store import SQLiteStore
from app.user_errors import format_for_terminal


def _initialize(force: bool) -> str:
    """Revision 1 if there is none (decision I-31): what happened, in words."""
    from app.publication import history

    outcome = history.initialize(force=force)
    manager = history.container.config_manager
    if outcome == "exists":
        return (
            f"Configuration already initialised (revision {manager.revision}). "
            "Use --force to write a new revision with the defaults."
        )
    if outcome == "imported":
        return f"Imported {manager.path} as revision {manager.revision}."
    return f"Wrote configuration revision {manager.revision}: {manager.path}"


def cmd_init(args: argparse.Namespace) -> int:
    try:
        print(_initialize(args.force))
    except AppError as exc:
        print(f"Silene init failed: {exc.message}\n(code: {exc.code})", file=sys.stderr)
        return 2
    from app.dependencies import container

    cfg = container.config_manager.config
    db_path = get_state_db_path(cfg.storage.sqlite_path)
    store = SQLiteStore(db_path)
    store.initialize()

    bootstrap_key = get_bootstrap_admin_key(cfg.auth.bootstrap_admin_key)
    store.ensure_admin_key(bootstrap_key)

    print(f"Initialized state DB: {db_path}")
    print("Bootstrap complete. Next: silene start   (or: silene run)")
    return 0


def cmd_print_paths(_: argparse.Namespace) -> int:
    manager = ConfigManager(require_existing=False)
    cfg = manager.config
    output = {
        "home_dir": str(get_home_dir()),
        "config_path": str(manager.path),
        "config_exists": manager.revision is not None,
        "config_revision": manager.revision,
        "config_pending_import": manager.pending.origin if manager.pending else None,
        "state_db_path": str(get_state_db_path(cfg.storage.sqlite_path)),
        "bootstrap_admin_key_source": "env:SILENE_BOOTSTRAP_ADMIN_KEY"
        if env_is_set("BOOTSTRAP_ADMIN_KEY")
        else "config.auth.bootstrap_admin_key",
    }
    print(json.dumps(output, indent=2))
    return 0


def cmd_check_config(_: argparse.Namespace) -> int:
    try:
        manager = ConfigManager(require_existing=True)
        if manager.revision is None and manager.pending is not None:
            print(
                f"Configuration is valid: {manager.path} (imported as revision 1 at the "
                "first start)"
            )
        else:
            print(f"Configuration is valid: revision {manager.revision} ({manager.path})")
        return 0
    except Exception as exc:
        print(
            f"Configuration check failed.\n{format_for_terminal(exc)}\n"
            "Hint: run `silene init` to generate a baseline config.",
            file=sys.stderr,
        )
        return 2


def _engine_identity(adapter: object, backend_type: str) -> dict[str, object]:
    """Who answers and in which version (the adapter's own detection).

    An engine root refused for lack of the ``monitor`` privilege
    (Elasticsearch, OpenSearch) is not a failure: the version is shown as
    unread (decision I-2). Anything else that refuses the product, such
    as a Solr outside 9.x and 10.x, fails the check.
    """
    from app.connectors.errors import ConnectorError

    try:
        info = adapter.detect()  # type: ignore[attr-defined]
    except ConnectorError as exc:
        if exc.kind == "access_denied" and exc.details.get("status_code") == 403:
            return {"product": backend_type, "version": None, "note": "version not readable"}
        raise
    version = info.get("version") if isinstance(info, dict) else None
    number = version.get("number") if isinstance(version, dict) else None
    product = (info.get("distribution") or info.get("product")) if isinstance(info, dict) else None
    return {"product": product or backend_type, "version": number}


def cmd_check_backend(_: argparse.Namespace) -> int:
    try:
        from app.dependencies import container

        adapter = container.adapter
        engine = _engine_identity(adapter, container.config_manager.config.backend.type)
        health = adapter.health()
        print(json.dumps({"status": "ok", "backend": health, "engine": engine}, indent=2))
        return 0
    except Exception as exc:
        print(
            f"Backend check failed.\n{format_for_terminal(exc)}",
            file=sys.stderr,
        )
        return 3


def cmd_migrate(_: argparse.Namespace) -> int:
    from app.update.backup import Layout

    db_path = Layout.current().state_db
    store = SQLiteStore(db_path)
    with store._connect() as conn:
        from app.storage.migrations import current_version, migrate

        before = current_version(conn)
        applied = migrate(conn)
        after = current_version(conn)
    output = {
        "db_path": str(db_path),
        "before": before,
        "after": after,
        "applied": [{"version": m.version, "name": m.name} for m in applied],
    }
    print(json.dumps(output, indent=2))
    return 0


def cmd_selfcheck(args: argparse.Namespace) -> int:
    """SQLite, FTS5, paths and the instance lock (decision D-1, INS-01)."""
    from app.store.environment import selfcheck
    from app.update.backup import Layout

    layout = Layout.current()
    report = selfcheck(layout.home, layout.mirror_db, layout.state_db)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for key, value in report.items():
            print(f"{key}: {value}")
    return 0 if report["ok"] else 1


def prepare_storage() -> None:
    """At start: back up, then migrate, before serving (decision I-12).

    A failure restores the backup and stops the start with the reason:
    never a half-migrated database served.
    """
    from app.update.backup import Layout
    from app.update.migrate import migrate_with_backup

    try:
        outcome = migrate_with_backup(Layout.current())
    except AppError as exc:
        print(f"Silene cannot start: {exc.message}\n(code: {exc.code})", file=sys.stderr)
        raise SystemExit(1) from None
    if outcome.status == "migrated":
        print(
            f"Data migrated ({', '.join(outcome.migrated)}); backup taken first: {outcome.backup}"
        )


def cmd_run(args: argparse.Namespace) -> int:
    prepare_storage()
    # proxy_headers=False: only ``network.trusted_proxies`` decides whose
    # X-Forwarded-* is believed (spec V1 §4.2); uvicorn would otherwise
    # trust 127.0.0.1 on its own.
    uvicorn.run(
        "app.main:app", host=args.host, port=args.port, reload=args.reload, proxy_headers=False
    )
    return 0


def _schedule_browser_open(url: str, delay_seconds: float) -> None:
    """Open ``url`` in the default browser once uvicorn has had time to bind.

    Fire-and-forget: we don't care if the call fails (headless server,
    no desktop, ssh session). The magic link is also printed to stdout
    so the operator always has a fallback.
    """

    def _open() -> None:
        time.sleep(delay_seconds)
        # Ignore any failure: headless env, no desktop, blocked by
        # firewall. The magic link was already printed to the terminal.
        with contextlib.suppress(Exception):
            webbrowser.open(url)

    thread = threading.Thread(target=_open, daemon=True)
    thread.start()


def cmd_start(args: argparse.Namespace) -> int:
    """First-run-friendly server start: init + OTP magic link + uvicorn.

    Idempotent: running it a second time does not regenerate the
    bootstrap key or overwrite the config file. Prints the magic link
    on a terminal only: captured stdout (systemd, Docker) is a log.
    """
    # 1. Migrate behind a backup (I-12), then make sure revision 1 and the
    #    state DB exist (decision I-31).
    prepare_storage()
    try:
        _initialize(force=False)
    except AppError as exc:
        print(f"Silene cannot start: {exc.message}\n(code: {exc.code})", file=sys.stderr)
        return 1
    from app.dependencies import container

    cfg = container.config_manager.config
    db_path = get_state_db_path(cfg.storage.sqlite_path)
    store = SQLiteStore(db_path)
    store.initialize()

    bootstrap_key = get_bootstrap_admin_key(cfg.auth.bootstrap_admin_key)
    store.ensure_admin_key(bootstrap_key)

    # 2. Mint a one-time magic link.
    otp = store.create_setup_otp("admin", ttl_seconds=300)
    magic_url = f"http://{args.host}:{args.port}/admin/setup-otp/{otp}"

    # 3. Show the operator exactly what they need.
    print("\nSilene — first-run launcher")
    print("----------------------------")
    # The key itself is never printed: terminals are logged and shared
    # (L0-bis). Say where it is instead.
    print(
        "Admin key (for CLI/API access): read it from "
        f"{describe_bootstrap_key_source(cfg.auth.bootstrap_admin_key)}\n"
    )
    # The link is an admin credential until used: only a real terminal
    # gets it, never a log captured by systemd, Docker or nohup (L0-bis).
    if sys.stdout.isatty():
        print("One-time setup link (opens the wizard, expires in 5 minutes):")
        print(f"  {magic_url}\n")
    else:
        print(
            "One-time setup link not shown: stdout is not a terminal. Sign in at "
            f"http://{args.host}:{args.port}/admin/login with the admin key.\n"
        )
    if not args.no_browser:
        print("Opening your default browser automatically…")
        _schedule_browser_open(magic_url, delay_seconds=1.5)
    print(
        f"Starting the API server on http://{args.host}:{args.port}   (Ctrl+C to stop)\n",
        flush=True,
    )

    # 4. Drop into uvicorn.
    uvicorn.run("app.main:app", host=args.host, port=args.port, reload=False, proxy_headers=False)
    return 0


# -- silene update (decision I-12) ---------------------------------------------

EXIT_UPDATE_FAILED = 1  # migration failed, data restored
EXIT_UPDATE_RESTORE_FAILED = 3
EXIT_UPDATE_REFUSED = 4  # nothing changed


def _update_error(exc: AppError, as_json: bool) -> int:
    if as_json:
        print(
            json.dumps(
                {
                    "status": "failed",
                    "code": exc.code,
                    "message": exc.message,
                    "details": exc.details,
                }
            )
        )
    else:
        print(f"{exc.message}\n(code: {exc.code})", file=sys.stderr)
    if exc.code == "update_migration_failed":
        return EXIT_UPDATE_FAILED
    if exc.code == "update_restore_failed":
        return EXIT_UPDATE_RESTORE_FAILED
    return EXIT_UPDATE_REFUSED


def cmd_update_migrate(args: argparse.Namespace) -> int:
    """Backup, then migrations; restore on failure (I-12). Service stopped.

    With ``--json``, a first line announces the backup once it exists and
    before any migration (``{"status": "backup_taken", "backup": ...}``):
    ``update apply`` restores it if this process dies without a last word.
    """
    from pathlib import Path

    from app.update.backup import Layout
    from app.update.install import BACKUP_TAKEN
    from app.update.migrate import migrate_with_backup

    def announce(archive: Path) -> None:
        if args.json:
            print(json.dumps({"status": BACKUP_TAKEN, "backup": str(archive)}), flush=True)

    try:
        outcome = migrate_with_backup(Layout.current(), label=args.label, on_backup=announce)
    except AppError as exc:
        return _update_error(exc, args.json)
    print(json.dumps(outcome.as_dict()) if args.json else json.dumps(outcome.as_dict(), indent=2))
    return 0


def cmd_update_restore(args: argparse.Namespace) -> int:
    """Put back the databases (and a changed config) of a backup.

    A manual restore leaves the publication suspended at the next start
    (decision I-19): under the instance lock, once the archive is checked,
    the marker is written *before* any file is touched (a suspension
    without a restore is harmless; a restore without one is not), then
    the files are put back. ``--rollback`` (the automatic rollback of
    ``update apply``, for the backup the same update took) writes none.
    """
    from dataclasses import asdict
    from pathlib import Path

    from app.store.environment import LOCK_FILE, InstanceLock, StoreUnavailable
    from app.update import backup, restore_marker
    from app.update.backup import Layout

    lock: InstanceLock | None = None
    try:
        layout = Layout.current()
        lock = InstanceLock(layout.home / LOCK_FILE)
        lock.acquire()
        archive = Path(args.backup)
        manifest = backup.verify(archive)
        if not args.rollback:
            created = manifest.get("created_at")
            try:
                restore_marker.write(
                    layout.home,
                    archive=archive,
                    backup_created_at=created if isinstance(created, str) else None,
                )
            except OSError as marker_error:
                raise AppError(
                    "update_restore_marker_failed",
                    f"{restore_marker.marker_path(layout.home)} could not be written "
                    f"({type(marker_error).__name__}), so nothing was restored: a manual "
                    "restore must leave the publication suspended (decision I-19). Fix the "
                    "cause (permissions, space) and run the restore again.",
                ) from None
        try:
            report = backup.restore(archive, layout)
        except OSError as placement_error:
            raise AppError(
                "update_restore_failed",
                f"Restoring {archive} failed while putting files back "
                f"({type(placement_error).__name__}: {placement_error.strerror or ''}): the "
                "data may be partly restored. Fix the cause, then run the restore again "
                "before starting any version.",
                {"backup": str(archive)},
                status_code=500,
            ) from None
    except StoreUnavailable:
        exc = AppError(
            "update_service_running",
            "Silene is running on this data directory: stop the service before restoring.",
        )
        return _update_error(exc, args.json)
    except AppError as exc:
        return _update_error(exc, args.json)
    finally:
        if lock is not None:
            lock.release()
    payload = {
        "status": "restored",
        **asdict(report),
        "publication": "unchanged" if args.rollback else "suspended_at_next_start",
    }
    print(json.dumps(payload) if args.json else json.dumps(payload, indent=2))
    return 0


def cmd_update_mark_restored(args: argparse.Namespace) -> int:
    """Leave the publication suspended at the next start (decision I-19).

    For a restore made outside ``update restore``: ``install.sh
    --rollback`` puts a raw pre-upgrade copy back, then writes the marker
    through this command, as the service user. Touches nothing else.
    """
    from pathlib import Path

    from app.runtime_paths import get_home_dir
    from app.update import restore_marker

    home = get_home_dir()
    try:
        path = restore_marker.write(
            home, archive=Path(args.archive), backup_created_at=args.created_at
        )
    except OSError as exc:
        return _update_error(
            AppError(
                "update_restore_marker_failed",
                f"{restore_marker.marker_path(home)} could not be written "
                f"({type(exc).__name__}): suspend the publication from the console "
                "before the service serves again.",
            ),
            args.json,
        )
    payload = {"status": "marked", "marker": str(path), "publication": "suspended_at_next_start"}
    print(json.dumps(payload) if args.json else json.dumps(payload, indent=2))
    return 0


def cmd_update_apply(args: argparse.Namespace) -> int:
    """Upgrade a server-archive install: run by ``install.sh --upgrade`` as root."""
    from pathlib import Path

    from app.config.revisions import current_config_file
    from app.update.install import (
        EXIT_REFUSED,
        EXIT_ROLLBACK_FAILED,
        Installation,
        SystemRunner,
        health_host_header,
        upgrade,
    )

    home = Path(args.home)
    runner = SystemRunner(
        unit=args.service,
        home=home,
        user=args.user or None,
        group=args.group or None,
        unit_path=Path(args.unit_path),
        # The service's configuration: its active revision under
        # SILENE_HOME (decision I-31), as ``update migrate`` reads it.
        health_host=health_host_header(current_config_file(home)),
    )
    try:
        report = upgrade(
            Installation(Path(args.install_root)),
            args.new,
            runner,
            health_url=args.health_url,
            health_timeout=args.health_timeout,
            unit_file=Path(args.unit_file) if args.unit_file else None,
        )
    except AppError as exc:
        _update_error(exc, True)
        return EXIT_REFUSED
    except Exception as exc:  # systemctl failing...: the service may be stopped
        print(
            json.dumps(
                {
                    "status": "failed",
                    "code": "update_unexpected",
                    "message": f"{type(exc).__name__}: check the service by hand",
                }
            )
        )
        return EXIT_ROLLBACK_FAILED
    print(json.dumps(report.as_dict()))
    return report.exit_code


# What ``install.sh`` probes before handing an upgrade over (L7-a/L7-b):
# bump ``version`` whenever an argument or an exit code of ``update
# apply`` changes meaning, so an installer never drives a CLI whose
# contract it does not know.
UPDATE_CONTRACT = "silene-update"
# 2 (review of L7): --unit-file/--unit-path, and an unknown outcome of
# ``update migrate`` exits 3 instead of 1.
UPDATE_CONTRACT_VERSION = 2


def update_capabilities() -> dict[str, object]:
    from app import __version__
    from app.update.install import (
        EXIT_MIGRATION_FAILED,
        EXIT_REFUSED,
        EXIT_ROLLBACK_FAILED,
        EXIT_ROLLED_BACK,
        EXIT_UPDATED,
    )

    return {
        "contract": UPDATE_CONTRACT,
        "version": UPDATE_CONTRACT_VERSION,
        "silene_version": __version__,
        "commands": {
            "apply": {
                "arguments": [
                    "--install-root",
                    "--new",
                    "--home",
                    "--service",
                    "--user",
                    "--group",
                    "--health-url",
                    "--health-timeout",
                    "--unit-file",
                    "--unit-path",
                ],
                "exit_codes": {
                    "updated": EXIT_UPDATED,
                    "migration_failed": EXIT_MIGRATION_FAILED,
                    "rolled_back": EXIT_ROLLED_BACK,
                    "rollback_failed": EXIT_ROLLBACK_FAILED,
                    "refused": EXIT_REFUSED,
                },
            },
            "migrate": {"arguments": ["--label", "--json"]},
            "restore": {
                "arguments": ["--backup", "--json", "--rollback"],
                # A restore without --rollback suspends the publication at
                # the next start (decision I-19).
                "suspends_publication": True,
            },
            "mark-restored": {"arguments": ["--archive", "--created-at", "--json"]},
        },
    }


def cmd_update_capabilities(args: argparse.Namespace) -> int:
    """Print the update contract this version speaks; touches no data."""
    caps = update_capabilities()
    print(json.dumps(caps) if args.json else json.dumps(caps, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="silene", description="Silene operator CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init", help="Create default config/state files and initialize storage")
    init.add_argument("--force", action="store_true", help="Overwrite existing config file")
    init.set_defaults(func=cmd_init)

    run = sub.add_parser("run", help="Run the API server")
    run.add_argument("--host", default="127.0.0.1")
    run.add_argument("--port", type=int, default=8000)
    run.add_argument("--reload", action="store_true")
    run.set_defaults(func=cmd_run)

    start = sub.add_parser(
        "start",
        help="First-run-friendly launcher: init + magic link + browser + server",
    )
    start.add_argument("--host", default="127.0.0.1")
    start.add_argument("--port", type=int, default=8000)
    start.add_argument(
        "--no-browser",
        action="store_true",
        help="Skip the automatic webbrowser.open() call (useful on headless hosts)",
    )
    start.set_defaults(func=cmd_start)

    check_config = sub.add_parser("check-config", help="Validate current configuration file")
    check_config.set_defaults(func=cmd_check_config)

    check_backend = sub.add_parser(
        "check-backend", help="Check backend connectivity using current config"
    )
    check_backend.set_defaults(func=cmd_check_backend)

    show = sub.add_parser("print-paths", help="Print effective config/state paths")
    show.set_defaults(func=cmd_print_paths)

    selfcheck = sub.add_parser(
        "selfcheck", help="Check SQLite, FTS5, paths and the instance lock (exit 1 on failure)"
    )
    selfcheck.add_argument("--json", action="store_true", help="Print the report as JSON")
    selfcheck.set_defaults(func=cmd_selfcheck)

    migrate = sub.add_parser("migrate", help="Apply pending schema migrations")
    migrate.set_defaults(func=cmd_migrate)

    _add_update_parser(sub)
    add_config_parser(sub)
    return parser


def _add_update_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    update = sub.add_parser(
        "update", help="Assisted update: backup, migrate, roll back (decision I-12)"
    )
    steps = update.add_subparsers(dest="update_command", required=True)

    migrate = steps.add_parser(
        "migrate", help="Back up, then migrate the data; restore on failure (service stopped)"
    )
    migrate.add_argument("--label", default=None, help="Label in the backup's name")
    migrate.add_argument("--json", action="store_true", help="One JSON line on stdout")
    migrate.set_defaults(func=cmd_update_migrate)

    restore = steps.add_parser("restore", help="Restore a .silene-backup (service stopped)")
    restore.add_argument("--backup", required=True, help="Path of the .silene-backup")
    restore.add_argument("--json", action="store_true", help="One JSON line on stdout")
    restore.add_argument(
        "--rollback",
        action="store_true",
        help="Automatic rollback of an update to the backup it just took: the "
        "publication is not suspended (used by 'update apply'; decision I-19)",
    )
    restore.set_defaults(func=cmd_update_restore)

    mark = steps.add_parser(
        "mark-restored",
        help="Leave the publication suspended at the next start, for a restore made by "
        "other means (install.sh --rollback; decision I-19)",
    )
    mark.add_argument("--archive", required=True, help="Name of what was restored")
    mark.add_argument("--created-at", default=None, help="When that copy was taken (ISO 8601)")
    mark.add_argument("--json", action="store_true", help="One JSON line on stdout")
    mark.set_defaults(func=cmd_update_mark_restored)

    capabilities = steps.add_parser(
        "capabilities",
        help="Print the update contract of this version (read by install.sh; no data read)",
    )
    capabilities.add_argument("--json", action="store_true", help="One JSON line on stdout")
    capabilities.set_defaults(func=cmd_update_capabilities)

    apply = steps.add_parser(
        "apply",
        help="Upgrade a server-archive install (run as root by install.sh --upgrade)",
    )
    apply.add_argument("--install-root", default="/opt/silene")
    apply.add_argument("--new", required=True, help="Version directory under --install-root")
    apply.add_argument("--home", default="/var/lib/silene", help="SILENE_HOME of the service")
    apply.add_argument("--service", default="silene.service", help="systemd unit")
    apply.add_argument("--user", default="silene", help="Service user ('' to keep the caller)")
    apply.add_argument("--group", default="silene", help="Service group ('' to keep the caller)")
    apply.add_argument("--health-url", default="http://127.0.0.1:8000/v1/livez")
    apply.add_argument("--health-timeout", type=float, default=60.0)
    apply.add_argument(
        "--unit-file",
        default=None,
        help="The new version's systemd unit: installed once the migration succeeded, "
        "the previous one put back on a rollback",
    )
    apply.add_argument(
        "--unit-path",
        default="/etc/systemd/system/silene.service",
        help="Where systemd reads the unit",
    )
    apply.set_defaults(func=cmd_update_apply)


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        refuse_renamed_variable()
    except AppError as exc:
        print(f"Silene cannot start: {exc.message}\n(code: {exc.code})", file=sys.stderr)
        return 2
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
