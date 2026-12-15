"""``silene config``: the configuration history (OPS-01; decisions I-31, I-32).

* ``status``: active revision, seed declared and whether it changed since
  its last import, legacy file left aside;
* ``revisions``: the revisions kept, newest first;
* ``rollback N``: revision n+1 with the content of revision N;
* ``import [FILE]``: revision n+1 with the content of the seed, or of a
  file named here (the API and the console import the seed only).

``rollback`` and ``import`` write, so they run with the service stopped
(refused while a server holds ``config/.serving.lock``); the running
service is changed through the admin API or the History page instead. A
widening needs ``--confirm-widening <active>:<target>``, as the refusal
names it.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from app.errors import AppError

EXIT_REFUSED = 4
EXIT_WIDENS = 3  # the change exposes more: confirm the pair it names


def _print(payload: dict[str, Any], as_json: bool) -> None:
    print(json.dumps(payload) if as_json else json.dumps(payload, indent=2))


def _error(exc: AppError, as_json: bool) -> int:
    payload: dict[str, object] = {"status": "refused", "code": exc.code, "message": exc.message}
    if exc.details:
        payload["details"] = exc.details
    if as_json:
        print(json.dumps(payload))
    else:
        print(f"{exc.message}\n(code: {exc.code})", file=sys.stderr)
        confirm = exc.details.get("confirm")
        listed = exc.details.get("axes")
        if exc.code.endswith("_widens") and confirm and isinstance(listed, list):
            axes = ", ".join(str(a.get("axis")) for a in listed if isinstance(a, dict))
            print(
                f"Wider on: {axes}. To apply it anyway: --confirm-widening {confirm}",
                file=sys.stderr,
            )
    return EXIT_WIDENS if exc.code.endswith("_widens") else EXIT_REFUSED


def _status_payload() -> dict[str, Any]:
    from app.config.revisions import RevisionStore
    from app.config.seed import seed_state
    from app.runtime_paths import get_home_dir

    store = RevisionStore(get_home_dir())
    pointer = store.pointer()
    active = store.active_number()
    legacy = store.legacy_path.exists()
    return {
        "active": active,
        "config_path": str(store.config_path(active)) if active is not None else None,
        "seed": seed_state(pointer.seed_sha256 if pointer is not None else None).as_dict(),
        # Before revision 1: the legacy file is imported at the first start;
        # after it, a legacy file is not read.
        "legacy_file": str(store.legacy_path) if legacy else None,
        "legacy_file_ignored": legacy and active is not None,
        "revisions_kept": len(store.history()),
    }


def cmd_config_status(args: argparse.Namespace) -> int:
    try:
        payload = _status_payload()
    except AppError as exc:
        return _error(exc, args.json)
    _print(payload, args.json)
    return 0


def cmd_config_revisions(args: argparse.Namespace) -> int:
    from app.config.revisions import RevisionStore
    from app.runtime_paths import get_home_dir

    try:
        store = RevisionStore(get_home_dir())
        history = [info.as_dict() for info in store.history()]
        active = store.active_number()
    except AppError as exc:
        return _error(exc, args.json)
    if args.json:
        print(json.dumps({"active": active, "revisions": history}))
        return 0
    if not history:
        print("No configuration revision yet (silene init, or the first start, writes one).")
        return 0
    for info in history:
        mark = "*" if info["revision"] == active else " "
        print(
            f"{mark} {info['revision']:>4}  {info['created_at']}  {info['origin']:<8}  "
            f"publication {info['publication_status']} (revision "
            f"{info['publication_revision']})  {info['key_id'] or '-'}  {info['reason']}"
        )
    return 0


def _write(args: argparse.Namespace, action: str) -> int:
    """Rollback or import, the service stopped, in this process."""
    from app.config.revisions import ServingLock
    from app.runtime_paths import get_home_dir

    lock = ServingLock(get_home_dir() / "config")
    try:
        if not lock.acquire(shared=False):
            raise AppError(
                "config_service_running",
                "Silene is running on this data directory: use the admin console "
                "(Configuration history) or the admin API, or stop the service first.",
                status_code=409,
            )
        from app.publication import history

        confirm = (
            history.Confirmation.parse(args.confirm_widening) if args.confirm_widening else None
        )
        if action == "rollback":
            result = history.rollback(args.revision, confirm=confirm, reason=args.reason)
        else:
            path = Path(args.file) if args.file else None
            result = history.import_file(path, confirm=confirm, reason=args.reason)
    except AppError as exc:
        return _error(exc, args.json)
    finally:
        lock.release()
    _print(result, args.json)
    return 0


def cmd_config_rollback(args: argparse.Namespace) -> int:
    return _write(args, "rollback")


def cmd_config_import(args: argparse.Namespace) -> int:
    return _write(args, "import")


def add_config_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    config = sub.add_parser(
        "config", help="Configuration history: status, revisions, rollback, import (I-31)"
    )
    steps = config.add_subparsers(dest="config_command", required=True)

    status = steps.add_parser("status", help="Active revision, seed and legacy file")
    status.add_argument("--json", action="store_true", help="One JSON line on stdout")
    status.set_defaults(func=cmd_config_status)

    revisions = steps.add_parser("revisions", help="The revisions kept, newest first")
    revisions.add_argument("--json", action="store_true", help="One JSON line on stdout")
    revisions.set_defaults(func=cmd_config_revisions)

    for name, helptext, func in (
        (
            "rollback",
            "Write a new revision with the content of revision N (service stopped)",
            cmd_config_rollback,
        ),
        (
            "import",
            "Write a new revision with the content of the seed (SILENE_CONFIG_SEED) or of "
            "FILE (service stopped)",
            cmd_config_import,
        ),
    ):
        step = steps.add_parser(name, help=helptext)
        if name == "rollback":
            step.add_argument("revision", type=int, help="The revision whose content to restore")
        else:
            step.add_argument("file", nargs="?", default=None, help="A YAML file (default: seed)")
        step.add_argument(
            "--confirm-widening",
            default=None,
            metavar="ACTIVE:TARGET",
            help="Apply a change that exposes more, for exactly this pair (named by the refusal)",
        )
        step.add_argument("--reason", default=None, help="Why (written in the revision)")
        step.add_argument("--json", action="store_true", help="One JSON line on stdout")
        step.set_defaults(func=func)
