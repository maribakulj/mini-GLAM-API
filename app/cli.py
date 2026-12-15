from __future__ import annotations

import argparse
import contextlib
import json
import sys
import threading
import time
import webbrowser

import uvicorn

from app.config.manager import ConfigManager
from app.config.models import AppConfig
from app.env import env_is_set
from app.errors import AppError
from app.runtime_paths import (
    describe_bootstrap_key_source,
    get_bootstrap_admin_key,
    get_config_path,
    get_home_dir,
    get_state_db_path,
)
from app.storage.sqlite_store import SQLiteStore
from app.user_errors import format_for_terminal


def cmd_init(args: argparse.Namespace) -> int:
    config_path = get_config_path()
    manager = ConfigManager(config_path, require_existing=False)

    if config_path.exists() and not args.force:
        print(f"Config already exists at {config_path}. Use --force to overwrite.")
    else:
        cfg = AppConfig()
        cfg.storage.sqlite_path = str(get_state_db_path(cfg.storage.sqlite_path))
        manager.save(cfg)
        print(f"Wrote config: {config_path}")

    cfg = manager.load() if config_path.exists() else AppConfig()
    db_path = get_state_db_path(cfg.storage.sqlite_path)
    store = SQLiteStore(db_path)
    store.initialize()

    bootstrap_key = get_bootstrap_admin_key(cfg.auth.bootstrap_admin_key)
    store.ensure_admin_key(bootstrap_key)

    print(f"Initialized state DB: {db_path}")
    print("Bootstrap complete. Next: silene start   (or: silene run)")
    return 0


def cmd_print_paths(_: argparse.Namespace) -> int:
    cfg_path = get_config_path()
    cfg_exists = cfg_path.exists()
    cfg = AppConfig()
    if cfg_exists:
        cfg = ConfigManager(cfg_path, require_existing=True).config

    output = {
        "home_dir": str(get_home_dir()),
        "config_path": str(cfg_path),
        "config_exists": cfg_exists,
        "state_db_path": str(get_state_db_path(cfg.storage.sqlite_path)),
        "bootstrap_admin_key_source": "env:SILENE_BOOTSTRAP_ADMIN_KEY"
        if env_is_set("BOOTSTRAP_ADMIN_KEY")
        else "config.auth.bootstrap_admin_key",
    }
    print(json.dumps(output, indent=2))
    return 0


def cmd_check_config(_: argparse.Namespace) -> int:
    cfg_path = get_config_path()
    try:
        manager = ConfigManager(cfg_path, require_existing=True)
        print(f"Configuration is valid: {manager.path}")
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
    cfg_path = get_config_path()
    cfg = AppConfig()
    if cfg_path.exists():
        cfg = ConfigManager(cfg_path, require_existing=True).config
    db_path = get_state_db_path(cfg.storage.sqlite_path)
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
    from app.runtime_paths import get_mirror_db_path
    from app.store.environment import selfcheck

    cfg_path = get_config_path()
    cfg = AppConfig()
    if cfg_path.exists():
        cfg = ConfigManager(cfg_path, require_existing=True).config
    report = selfcheck(
        get_home_dir(), get_mirror_db_path(), get_state_db_path(cfg.storage.sqlite_path)
    )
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
    # 1. Make sure config + state DB exist (migrated behind a backup, I-12).
    config_path = get_config_path()
    if config_path.exists():
        prepare_storage()
    manager = ConfigManager(config_path, require_existing=False)
    if not config_path.exists():
        cfg = AppConfig()
        cfg.storage.sqlite_path = str(get_state_db_path(cfg.storage.sqlite_path))
        manager.save(cfg)

    cfg = manager.load() if config_path.exists() else AppConfig()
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
    if exc.code in {"update_restore_failed", "update_restore_marker_failed"}:
        return EXIT_UPDATE_RESTORE_FAILED
    return EXIT_UPDATE_REFUSED


def cmd_update_migrate(args: argparse.Namespace) -> int:
    """Backup, then migrations; restore on failure (I-12). Service stopped."""
    from app.update.backup import Layout
    from app.update.migrate import migrate_with_backup

    try:
        outcome = migrate_with_backup(Layout.current(), label=args.label)
    except AppError as exc:
        return _update_error(exc, args.json)
    print(json.dumps(outcome.as_dict()) if args.json else json.dumps(outcome.as_dict(), indent=2))
    return 0


def cmd_update_restore(args: argparse.Namespace) -> int:
    """Put back the databases (and a changed config) of a backup.

    A manual restore leaves the publication suspended at the next start
    (decision I-19): a marker is written, under the instance lock, once
    the files are back. ``--rollback`` (the automatic rollback of
    ``update apply``, for the backup the same update took) writes none.
    """
    from dataclasses import asdict
    from pathlib import Path

    from app.store.environment import LOCK_FILE, InstanceLock, StoreUnavailable
    from app.update import restore_marker
    from app.update.backup import Layout, restore

    layout = Layout.current()
    lock = InstanceLock(layout.home / LOCK_FILE)
    try:
        lock.acquire()
        report = restore(Path(args.backup), layout)
        if not args.rollback:
            try:
                restore_marker.write(
                    layout.home, archive=Path(report.backup), backup_created_at=report.created_at
                )
            except OSError as marker_error:
                raise AppError(
                    "update_restore_marker_failed",
                    f"The backup was restored, but {restore_marker.marker_path(layout.home)} "
                    f"could not be written ({type(marker_error).__name__}): suspend the "
                    "publication from the console before the service serves again.",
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
        lock.release()
    payload = {
        "status": "restored",
        **asdict(report),
        "publication": "unchanged" if args.rollback else "suspended_at_next_start",
    }
    print(json.dumps(payload) if args.json else json.dumps(payload, indent=2))
    return 0


def cmd_update_apply(args: argparse.Namespace) -> int:
    """Upgrade a server-archive install: run by ``install.sh --upgrade`` as root."""
    from pathlib import Path

    from app.update.install import (
        EXIT_REFUSED,
        EXIT_ROLLBACK_FAILED,
        Installation,
        SystemRunner,
        upgrade,
    )

    runner = SystemRunner(
        unit=args.service, home=Path(args.home), user=args.user or None, group=args.group or None
    )
    try:
        report = upgrade(
            Installation(Path(args.install_root)),
            args.new,
            runner,
            health_url=args.health_url,
            health_timeout=args.health_timeout,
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
UPDATE_CONTRACT_VERSION = 1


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
    apply.set_defaults(func=cmd_update_apply)


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
