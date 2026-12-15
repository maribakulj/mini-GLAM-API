"""``silene backup``: create, list, verify, restore, delete (OPS-04; I-10, I-33, I-34).

Thin: :mod:`app.maintenance.backups` and :mod:`app.update.restore` decide.

* ``create`` works while Silene serves (a hot, consistent copy);
* ``restore`` switches at once when Silene is stopped; while it serves,
  the restore is prepared and applied at its next start (I-33);
* ``delete`` is the only way, with the console and the API, a manual
  backup goes (I-34).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from app.errors import AppError

EXIT_REFUSED = 2  # nothing changed
EXIT_FAILED = 1  # the restore was abandoned; the previous state is kept


def _print(payload: dict[str, Any], as_json: bool) -> None:
    print(json.dumps(payload) if as_json else json.dumps(payload, indent=2))


def _refused(exc: AppError, as_json: bool) -> int:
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
    return EXIT_FAILED if exc.code == "restore_failed" else EXIT_REFUSED


def _archive(value: str) -> Path:
    """A backup's name in the backups directory, else a path to an archive."""
    from app.maintenance import backups
    from app.update import backup

    if backup.NAME_RE.fullmatch(value):
        try:
            return backups.resolve(value)
        except AppError:
            pass
    path = Path(value).expanduser()
    if not path.is_file():
        raise AppError("backup_not_found", f"No backup named or at {value}", {"backup": value}, 404)
    return path


def cmd_backup_create(args: argparse.Namespace) -> int:
    from app.maintenance import backups

    try:
        entry = backups.create_manual(label=args.label, include_mirror=not args.without_mirror)
    except AppError as exc:
        return _refused(exc, args.json)
    _print({"status": "created", **entry}, args.json)
    return 0


def cmd_backup_list(args: argparse.Namespace) -> int:
    from app.maintenance import backups

    try:
        payload: dict[str, Any] = {
            "directory": str(backups.backups_dir()),
            "backups": backups.list_backups(),
            "retention": backups.retention(),
        }
    except AppError as exc:
        return _refused(exc, args.json)
    if args.json:
        print(json.dumps(payload))
        return 0
    print(f"Backups in {payload['directory']}:")
    for entry in payload["backups"]:
        print(
            f"  {entry['name']}  {entry['kind']}  {entry['size_bytes']} bytes  "
            f"{entry.get('created_at') or '?'}"
        )
    for indicator in payload["retention"]["indicators"]:
        if indicator["level"] != "ok":
            print(f"{indicator['level']}: {indicator['id']} {indicator['value']}")
    return 0


def cmd_backup_verify(args: argparse.Namespace) -> int:
    from app.maintenance import backups
    from app.update import backup

    try:
        path = _archive(args.backup)
        manifest = backup.verify(path)
    except AppError as exc:
        return _refused(exc, args.json)
    entry = backups.describe(path)
    _print(
        {
            "status": "verified",
            **entry,
            "members": sorted(manifest["members"]),
        },
        args.json,
    )
    return 0


def cmd_backup_restore(args: argparse.Namespace) -> int:
    from app.runtime_paths import get_home_dir
    from app.update import restore

    home = get_home_dir()
    try:
        if args.cancel:
            record = restore.cancel(home)
            _print({"status": "cancelled" if record else "none", "pending": record}, args.json)
            return 0
        if not args.backup:
            raise AppError("invalid_parameter", "Name the backup to restore", status_code=400)
        archive = _archive(args.backup)
        if restore.is_serving(home):
            record = restore.prepare(archive, home)
            _print(
                {
                    "status": "prepared",
                    "applies": "next_start",
                    "pending": record,
                    "message": "Silene is running: the restore is applied when it starts "
                    "again (stop it, then start it; or cancel with --cancel)",
                },
                args.json,
            )
            return 0
        outcome = restore.restore_now(archive, home)
    except AppError as exc:
        return _refused(exc, args.json)
    _print({**outcome.as_dict(), "backup": archive.name}, args.json)
    return 0


def cmd_backup_delete(args: argparse.Namespace) -> int:
    from app.maintenance import backups

    try:
        entry = backups.delete_backup(args.backup)
    except AppError as exc:
        return _refused(exc, args.json)
    _print({"status": "deleted", **entry}, args.json)
    return 0


def add_backup_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    parser = sub.add_parser(
        "backup", help="Manual backups and restores (OPS-04; decisions I-10, I-33, I-34)"
    )
    steps = parser.add_subparsers(dest="backup_command", required=True)

    create = steps.add_parser(
        "create", help="Back up now (also while Silene serves); never deleted by Silene"
    )
    create.add_argument("--label", default=None, help="A word in the backup's name")
    create.add_argument(
        "--without-mirror",
        action="store_true",
        help="Leave the mirror store out (smaller; a synchronisation rebuilds it)",
    )
    create.add_argument("--json", action="store_true", help="One JSON line on stdout")
    create.set_defaults(func=cmd_backup_create)

    listing = steps.add_parser("list", help="List the backups, with the retention advice")
    listing.add_argument("--json", action="store_true", help="One JSON line on stdout")
    listing.set_defaults(func=cmd_backup_list)

    verify = steps.add_parser("verify", help="Check every member of a backup against its checksum")
    verify.add_argument("backup", help="A backup's name, or the path of a .silene-backup")
    verify.add_argument("--json", action="store_true", help="One JSON line on stdout")
    verify.set_defaults(func=cmd_backup_verify)

    restore = steps.add_parser(
        "restore",
        help="Restore a backup: at once if Silene is stopped, else at its next start; the "
        "publication is left suspended",
    )
    restore.add_argument(
        "backup", nargs="?", help="A backup's name, or the path of a .silene-backup"
    )
    restore.add_argument(
        "--cancel", action="store_true", help="Cancel the restore prepared for the next start"
    )
    restore.add_argument("--json", action="store_true", help="One JSON line on stdout")
    restore.set_defaults(func=cmd_backup_restore)

    delete = steps.add_parser("delete", help="Delete a backup (manual ones go only this way)")
    delete.add_argument("backup", help="The backup's name")
    delete.add_argument("--json", action="store_true", help="One JSON line on stdout")
    delete.set_defaults(func=cmd_backup_delete)
