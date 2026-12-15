"""Desktop launcher (Sprint 17, hardened in Sprint 21).

Entry point for the Briefcase-packaged Silene desktop app. Runs
uvicorn in a daemon thread, primes the config + state DB on first
launch, mints a magic link, and opens it inside a pywebview window.

Sprint 21 polish:
- redirects stdout/stderr to ``SILENE_HOME/logs/launcher.log`` at the
  very start so a windowed (non-console) Briefcase build does not
  lose the magic URL or uvicorn output;
- falls back to a platform-native ``MessageBox`` / AppleScript
  dialog when pywebview cannot open (missing WebView2 runtime on
  old Windows, missing WebKit on headless Linux), so the operator
  still sees the URL instead of a silent crash.

Lot L7-d (unsigned preview installers, decisions D-6, I-12, I-19, I-24):

- at every start, before anything else touches the data, a pending
  schema migration runs behind a backup (I-12), like ``silene run``;
  a failure restores the backup and refuses the start with the reason;
- the server is ``app.main:app`` with its lifespan, so a manual restore's
  marker (I-19) suspends the publication before the first request, and
  a refused lifespan stops the launcher instead of opening a dead window;
- ``--selfcheck`` runs ``silene selfcheck`` (SQLite, FTS5, paths, lock)
  with the bundle's own interpreter, then exits;
- ``--headless`` (or ``SILENE_DESKTOP_HEADLESS=1``) serves on loopback
  without a window, a dialog or a one-time link: the installers' CI test
  runs the installed app this way, with no Python on the ``PATH``.

No ``import webview`` at module scope: lets ``app.desktop`` be
imported during tests on hosts that don't have pywebview installed.
"""

from __future__ import annotations

import argparse
import contextlib
import logging
import os
import socket
import sys
import threading
import time
from collections.abc import Sequence
from pathlib import Path

import uvicorn

from app.config.manager import ConfigManager
from app.config.models import AppConfig
from app.env import env, env_flag, var_name
from app.errors import AppError
from app.runtime_paths import (
    describe_bootstrap_key_source,
    desktop_home_dir,
    get_bootstrap_admin_key,
    get_config_path,
    get_state_db_path,
)
from app.storage.sqlite_store import SQLiteStore

logger = logging.getLogger("silene.desktop")


DEFAULT_PORT_RANGE_START = 8765
DEFAULT_PORT_RANGE_SIZE = 64
LOOPBACK = "127.0.0.1"
# Lifespan included (I-19 marker, scheduler): a slow first start of a
# cold bundle can take more than a few seconds.
SERVER_START_TIMEOUT = 60.0

EXIT_START_REFUSED = 1  # migration failed or refused, server did not start
EXIT_PORT_BUSY = 2


def ensure_desktop_home() -> Path:
    """Pin ``SILENE_HOME`` to the OS-native user data dir if unset.

    Creates the directory so the first config write does not race the
    mkdir. Safe to call multiple times: an operator-provided
    ``SILENE_HOME`` takes precedence.
    """
    configured = env("HOME")
    if configured:
        return Path(configured).expanduser()
    home = desktop_home_dir()
    home.mkdir(parents=True, exist_ok=True)
    os.environ[var_name("HOME")] = str(home)
    return home


def setup_file_logging(home: Path) -> Path:
    """Redirect stdout + stderr + logging to ``{home}/logs/launcher.log``.

    Windowed Briefcase builds (``console_app = false``) have no
    console attached: without this the magic URL the CLI prints
    evaporates into ``/dev/null``-equivalent. We append to a file
    under ``SILENE_HOME`` instead, which doubles as a post-mortem log
    for the support team.

    Called unconditionally at the top of :func:`main`. No-op when
    ``SILENE_DESKTOP_CONSOLE=1`` so developers iterating locally keep
    the usual terminal output.
    """
    log_dir = home / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "launcher.log"

    if env_flag("DESKTOP_CONSOLE"):
        return log_path

    # Open in append so consecutive launches keep history; line-buffered
    # so the file is usable from a text editor while the app is running.
    # NOTE: intentionally not using a context manager — the stream needs
    # to outlive this function and persist for the whole process.
    stream = open(  # noqa: SIM115
        log_path, "a", buffering=1, encoding="utf-8", errors="replace"
    )
    sys.stdout = stream
    sys.stderr = stream

    # Rebind Python logging to the same stream so uvicorn logs + our
    # ``logger.info()`` calls all land in the single file.
    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root.addHandler(handler)
    root.setLevel(logging.INFO)

    return log_path


def find_free_port(
    start: int = DEFAULT_PORT_RANGE_START,
    count: int = DEFAULT_PORT_RANGE_SIZE,
    host: str = "127.0.0.1",
) -> int:
    """Return the first TCP port in ``[start, start+count)`` we can bind.

    The desktop app runs a loopback server, so we prefer a deterministic
    window of high ports (above the OS ephemeral range on most
    platforms) and fall back to ``0`` only when the entire window is
    busy.
    """
    for offset in range(count):
        candidate = start + offset
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, candidate))
            except OSError:
                continue
            return candidate
    # Fallback: ask the kernel for any free port.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return int(s.getsockname()[1])


def port_is_free(port: int, host: str = LOOPBACK) -> bool:
    """Whether ``port`` can be bound now (an explicit ``--port``)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
        except OSError:
            return False
    return True


def migrate_before_start() -> None:
    """Back up, then migrate, before anything else opens the data (I-12).

    Same rule as ``silene run``: nothing pending writes nothing; a
    pending migration runs behind a backup and, on failure, the backup
    is restored. Raises :class:`AppError` (``update_*``) when the start
    must be refused; the caller says why and does not serve.
    """
    from app.update.backup import Layout
    from app.update.migrate import migrate_with_backup

    outcome = migrate_with_backup(Layout.current())
    if outcome.status == "migrated":
        logger.info(
            "desktop_data_migrated migrated=%s backup=%s",
            ",".join(outcome.migrated),
            outcome.backup,
        )
        print(
            f"Data migrated ({', '.join(outcome.migrated)}); backup taken first: {outcome.backup}"
        )


def prepare_state() -> tuple[SQLiteStore, str]:
    """Migrate behind a backup, then make sure config, DB and admin key exist.

    Returns the store and the bootstrap admin key.
    """
    migrate_before_start()
    config_path = get_config_path()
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
    return store, bootstrap_key


def prepare_state_and_mint_otp(*, ttl_seconds: int = 300) -> tuple[str, str]:
    """:func:`prepare_state`, then mint a magic-link OTP.

    Returns ``(bootstrap_key, otp)``. The caller is expected to build
    the URL and show it to the operator; never persist the OTP.
    """
    store, bootstrap_key = prepare_state()
    otp = store.create_setup_otp("admin", ttl_seconds=ttl_seconds)
    return bootstrap_key, otp


def _run_server(host: str, port: int) -> None:
    """uvicorn on ``app.main:app``: no reload, loopback only, lifespan on.

    The lifespan applies a pending restore marker (I-19) before the
    first request. ``proxy_headers=False`` as in ``silene run``: only
    ``network.trusted_proxies`` decides whose ``X-Forwarded-*`` counts.
    """
    uvicorn.run(
        "app.main:app",
        host=host,
        port=port,
        reload=False,
        proxy_headers=False,
        log_level="info",
    )


def _wait_for_server(
    host: str, port: int, server: threading.Thread, timeout: float = SERVER_START_TIMEOUT
) -> bool:
    """Poll ``(host, port)`` until it accepts a connection.

    ``False`` as soon as the server thread is gone (uvicorn binds only
    after the lifespan started, so a refused start never opens the port)
    or when ``timeout`` runs out.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not server.is_alive():
            return False
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.2)
            try:
                s.connect((host, port))
                return True
            except OSError:
                time.sleep(0.1)
    return False


def show_native_dialog(title: str, body: str) -> bool:
    """Best-effort native message box with ``title`` + ``body``.

    Windows: uses ``user32.MessageBoxW`` via ctypes (no extra dep,
    bundled WinAPI).  macOS: uses ``osascript`` to display a dialog.
    Linux/other: falls back to ``tkinter.messagebox`` when available.
    Returns ``True`` when something visible was shown, ``False``
    otherwise — callers can decide whether to also write to the log.
    """
    # Keep imports platform-specific so an unavailable backend never
    # breaks the launcher on the other OSes.
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(0, body, title, 0x00000040)  # MB_ICONINFORMATION
            return True
        except Exception:
            logger.exception("native_dialog_failed_windows")
            return False
    if sys.platform == "darwin":
        try:
            import shlex
            import subprocess

            script = (
                f"display dialog {shlex.quote(body)} with title {shlex.quote(title)} "
                'buttons {"OK"} default button "OK"'
            )
            subprocess.run(["osascript", "-e", script], check=False, timeout=10)  # noqa: S603, S607
            return True
        except Exception:
            logger.exception("native_dialog_failed_macos")
            return False
    # Linux / others — best effort via tkinter. Many Briefcase Linux
    # bundles ship tkinter already (std library). If it's missing,
    # the caller still has the log file + stdout fallback.
    try:
        import tkinter
        from tkinter import messagebox

        root = tkinter.Tk()
        root.withdraw()
        messagebox.showinfo(title, body)
        root.destroy()
        return True
    except Exception:
        logger.exception("native_dialog_failed_linux")
        return False


def _serve_headless(host: str, port: int) -> int:
    """No window, no dialog, no one-time link: uvicorn in this thread.

    For automation (the installers' CI test) and operators who open the
    admin UI themselves. Stops on SIGINT/SIGTERM like ``silene run``; a
    refused lifespan exits non-zero (uvicorn's own exit code).
    """
    config = ConfigManager(get_config_path(), require_existing=True).config
    key_source = describe_bootstrap_key_source(config.auth.bootstrap_admin_key)
    print(
        f"Silene (headless) on http://{host}:{port}/admin/login: sign in with the "
        f"admin key from {key_source}",
        flush=True,
    )
    _run_server(host, port)
    return 0


def launch(*, host: str = LOOPBACK, port: int | None = None, headless: bool = False) -> int:
    """Top-level entry point used by the Briefcase bundle.

    Returns the process exit code. Keeping it importable (rather than
    inlining everything in ``main``) makes it testable. Raises
    :class:`AppError` when the data cannot be migrated (I-12): nothing
    is served then.
    """
    home = ensure_desktop_home()
    if port is not None and not port_is_free(port, host):
        message = f"Port {port} on {host} is already in use: choose another --port."
        logger.error("desktop_port_busy port=%s", port)
        print(message, file=sys.stderr)
        if not headless:
            show_native_dialog("Silene cannot start", message)
        return EXIT_PORT_BUSY
    selected_port = port if port is not None else find_free_port(host=host)

    if headless:
        prepare_state()
        logger.info("desktop_headless host=%s port=%s", host, selected_port)
        return _serve_headless(host, selected_port)

    _, otp = prepare_state_and_mint_otp()
    magic_url = f"http://{host}:{selected_port}/admin/setup-otp/{otp}"

    # The one-time link is an admin credential until used: it goes to the
    # window and to a real terminal, never to launcher.log (L0-bis).
    logger.info("desktop_launching host=%s port=%s", host, selected_port)
    print("Silene desktop launcher")
    print("------------------------")
    print(f"Home directory: {home}")
    # A windowed build may have no stdout at all.
    if sys.stdout is not None and sys.stdout.isatty():
        print("Open this URL if the window does not appear:")
        print(f"  {magic_url}")
    else:
        print(
            "If the window does not appear, sign in at "
            f"http://{host}:{selected_port}/admin/login with the admin key "
            f"from {describe_bootstrap_key_source('')}"
        )

    server_thread = threading.Thread(
        target=_run_server, args=(host, selected_port), daemon=True, name="silene-uvicorn"
    )
    server_thread.start()
    if not _wait_for_server(host, selected_port, server_thread):
        # Never a window on a dead address: the lifespan refused the
        # start (e.g. a restore marker it could not apply, I-19) or the
        # server never answered.
        logger.error("desktop_server_not_started host=%s port=%s", host, selected_port)
        show_native_dialog(
            "Silene cannot start",
            (
                "The Silene server did not start; nothing is being served.\n"
                f"The reason is in the log: {home}/logs/launcher.log"
            ),
        )
        return EXIT_START_REFUSED

    try:
        import webview
    except ImportError:
        logger.warning("pywebview_unavailable; falling back to native dialog")
        # Surface the URL through whatever the OS can show natively;
        # keep the server running so the operator can paste into a
        # browser if the dialog is dismissed.
        show_native_dialog(
            "Silene",
            (
                "Silene is running but the embedded window is unavailable.\n\n"
                f"Open this URL in your browser to finish setup:\n{magic_url}"
            ),
        )
        with contextlib.suppress(KeyboardInterrupt):
            server_thread.join()
        return 0

    try:
        webview.create_window("Silene", magic_url, width=1100, height=820)
        webview.start()  # blocking — returns when the user closes the window
    except Exception:
        # WebView2 runtime missing on Windows 10 <2004, WebKitGTK
        # missing on headless Linux, etc. Keep the server up and
        # show the URL in a native dialog so the operator always
        # has a way forward.
        logger.exception("pywebview_start_failed; falling back to native dialog")
        show_native_dialog(
            "Silene — embedded window failed to open",
            (
                "Silene is running but the embedded window failed to start "
                "(usually a missing WebView2 runtime on Windows 10, or "
                "missing WebKitGTK on Linux).\n\n"
                f"Open this URL in your browser to finish setup:\n{magic_url}"
            ),
        )
        with contextlib.suppress(KeyboardInterrupt):
            server_thread.join()
    return 0


def run_selfcheck() -> int:
    """``silene selfcheck --json`` with the bundle's own interpreter."""
    from app.cli import cmd_selfcheck

    ensure_desktop_home()
    return cmd_selfcheck(argparse.Namespace(json=True))


def _port(value: str) -> int:
    port = int(value)
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError(f"{value} is not a TCP port")
    return port


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="silene-desktop",
        description="Silene desktop launcher: the admin UI in a native window, on loopback.",
    )
    parser.add_argument(
        "--selfcheck",
        action="store_true",
        help="Check SQLite, FTS5, paths and the instance lock (as `silene selfcheck --json`), "
        "then exit (1 on failure)",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help=f"Serve without a window, a dialog or a one-time link "
        f"(also {var_name('DESKTOP_HEADLESS')}=1)",
    )
    parser.add_argument(
        "--port", type=_port, default=None, help="Loopback port (default: first free from 8765)"
    )
    return parser


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse the launcher's options; ``-psn_*`` (old macOS Finder) is ignored."""
    args = list(sys.argv[1:] if argv is None else argv)
    return build_parser().parse_args([a for a in args if not a.startswith("-psn_")])


def headless_requested(args: argparse.Namespace) -> bool:
    return bool(args.headless) or env_flag("DESKTOP_HEADLESS")


def main(argv: Sequence[str] | None = None) -> int:
    # S21: the Briefcase Windows build runs windowed (console_app =
    # false), so attached-console output is not available. Redirect
    # everything to a file under SILENE_HOME **before** any print() or
    # logging call so we never lose the magic URL.
    home = ensure_desktop_home()
    # If the log file cannot be opened (weird FS perms) keep the
    # original stdio; the launcher still works, logs just leak.
    with contextlib.suppress(Exception):
        setup_file_logging(home)
    args = parse_args(argv)
    if args.selfcheck:
        return run_selfcheck()
    headless = headless_requested(args)
    try:
        return launch(port=args.port, headless=headless)
    except KeyboardInterrupt:
        return 0
    except AppError as exc:
        # A migration that failed (data restored) or was refused (I-12):
        # nothing is served, and the operator is told why.
        logger.error("desktop_start_refused code=%s message=%s", exc.code, exc.message)
        print(f"Silene cannot start: {exc.message}\n(code: {exc.code})", file=sys.stderr)
        if not headless:
            show_native_dialog("Silene cannot start", f"{exc.message}\n\n(code: {exc.code})")
        return EXIT_START_REFUSED
    except Exception:  # pragma: no cover - defensive top-level catch
        logger.exception("desktop_launcher_failed")
        if not headless:
            show_native_dialog(
                "Silene — launcher crashed",
                (
                    "The Silene launcher crashed during startup.\n"
                    f"Check the log at: {home}/logs/launcher.log"
                ),
            )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
