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
- the server is ``app.main:app`` with its lifespan, so a refused
  lifespan stops the launcher instead of opening a dead window;
- ``--selfcheck`` runs ``silene selfcheck`` (SQLite, FTS5, paths, lock)
  with the bundle's own interpreter, then exits;
- ``--headless`` (or ``SILENE_DESKTOP_HEADLESS=1``) serves on loopback
  without a window, a dialog or a one-time link: the installers' CI test
  runs the installed app this way, with no Python on the ``PATH``.

Lot L6-c (decision I-33): a restore prepared from the console is
switched in before the migration, at every start; the launcher marks in
memory that it restarts its own server, so the console offers "restart
now" here.

Lot L6-g (decision I-38): « Effacer toutes les données de ce poste » on
the « Retirer Silene » page is offered by this launcher alone; once asked,
the server stops, the databases, the lock and the log file are released,
the desktop data directory is checked again and erased
(:mod:`app.maintenance.erasure`), the result is printed (and shown in a
dialog when windowed), and the launcher exits.

Lot L7-e (decisions I-28, I-29):

- the launcher serves on a loopback literal only (``launch`` refuses any
  other host) and marks its process in memory before uvicorn starts: on
  that server alone, a local request's admin session cookie goes without
  ``Secure`` (:mod:`app.auth.session_cookie`), which WebKit may drop on
  ``http://127.0.0.1``;
- ``--webview-check`` opens the real window on the one-time link, checks
  by ``evaluate_js`` that the setup wizard's form is there, prints one
  JSON line that never holds the link, and exits 0 or 1 (a CI gate);
- a windowed launch that can show neither a window nor a dialog stops
  its server (port and lock freed), says why on the original stderr
  (``--headless`` and where the admin key is, never the link), and exits
  with :data:`EXIT_NO_DISPLAY`.

No ``import webview`` at module scope: lets ``app.desktop`` be
imported during tests on hosts that don't have pywebview installed.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import os
import socket
import sys
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import uvicorn

from app.auth.session_cookie import is_loopback_literal
from app.config.manager import ConfigManager
from app.env import env, env_flag, var_name
from app.errors import AppError
from app.runtime_paths import (
    describe_bootstrap_key_source,
    desktop_home_dir,
    get_bootstrap_admin_key,
    get_state_db_path,
)
from app.storage.sqlite_store import SQLiteStore

logger = logging.getLogger("silene.desktop")


DEFAULT_PORT_RANGE_START = 8765
DEFAULT_PORT_RANGE_SIZE = 64
LOOPBACK = "127.0.0.1"
# Lifespan included (configuration, scheduler): a slow first start of a
# cold bundle can take more than a few seconds.
SERVER_START_TIMEOUT = 60.0

EXIT_START_REFUSED = 1  # migration failed or refused, server did not start
EXIT_PORT_BUSY = 2
EXIT_NO_DISPLAY = 3  # windowed launch: neither a window nor a dialog (I-29)
EXIT_ERASE_FAILED = 4  # the erasure asked from the console stopped midway (I-38)

# How long --webview-check waits for the wizard in the window, and how
# long the launcher waits for its server to stop.
WEBVIEW_CHECK_TIMEOUT = 120.0
SERVER_STOP_TIMEOUT = 30.0
# Read in the window by --webview-check: the page's path and whether the
# setup wizard's form is there (never the URL, which may hold the link).
WEBVIEW_CHECK_SCRIPT = (
    "JSON.stringify({path: window.location.pathname, ready: document.readyState, "
    "form: document.querySelector('form[action=\"/admin/ui/setup/start\"]') !== null})"
)
# Each page reading by evaluate_js/run_js is bounded by this, and the
# window events reported when the check fails.
WEBVIEW_EVALUATE_TIMEOUT = 15.0
WEBVIEW_EVENTS = (
    ("shown", "shown"),
    ("before_load", "before_load"),
    ("loaded", "loaded"),
    ("_pywebviewready", "pywebview_ready"),
)
WIZARD_PATH = "/admin/ui/setup"
LOGIN_PATH = "/admin/login"
OTP_PATH_PREFIX = "/admin/setup-otp/"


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
        with _probe_socket() as s:
            try:
                s.bind((host, candidate))
            except OSError:
                continue
            return candidate
    # Fallback: ask the kernel for any free port.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return int(s.getsockname()[1])


def _probe_socket() -> socket.socket:
    """A socket that binds the way uvicorn will.

    Uvicorn sets ``SO_REUSEADDR``, so a port whose last connection sits in
    TIME_WAIT is servable; without the same option the probe called it
    busy and a quick relaunch of the app failed. A port another process
    listens on stays busy. Not on Windows, where the option lets a socket
    take a port that is in use (and TIME_WAIT does not block a bind).
    """
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if not sys.platform.startswith("win"):
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    return s


def port_is_free(port: int, host: str = LOOPBACK) -> bool:
    """Whether ``port`` can be bound now (an explicit ``--port``)."""
    with _probe_socket() as s:
        try:
            s.bind((host, port))
        except OSError:
            return False
    return True


def apply_prepared_restore() -> None:
    """Switch a prepared restore in, before anything opens the data (I-33).

    An abandoned restore (two failures) keeps the previous state and is
    reported; the start goes on.
    """
    from app.runtime_paths import get_home_dir
    from app.update import restore

    outcome = restore.apply_at_start(get_home_dir())
    if outcome is None:
        return
    logger.warning("desktop_restore %s", json.dumps(outcome.as_dict()))
    print(f"Restore of {outcome.archive}: {outcome.status}")


def migrate_before_start() -> None:
    """A prepared restore, then back up and migrate, before anything opens the data.

    Same rule as ``silene run`` (decisions I-33, I-12): a prepared restore
    is switched in first; nothing pending writes nothing; a pending
    migration runs behind a backup and, on failure, the backup is
    restored. Raises :class:`AppError` (``update_*``) when the start must
    be refused; the caller says why and does not serve.
    """
    from app.update.backup import Layout
    from app.update.migrate import migrate_with_backup

    apply_prepared_restore()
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
    return _initialize_state()


def _initialize_state() -> tuple[SQLiteStore, str]:
    # Revision 1 if there is none (decision I-31): the defaults, on a
    # workstation (no seed there).
    from app.dependencies import container
    from app.publication import history

    history.initialize()
    cfg = container.config_manager.config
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


def _server_config(host: str, port: int, app: Any = "app.main:app") -> uvicorn.Config:
    """The launcher's uvicorn: ``app.main:app`` with its lifespan, loopback.

    No reload, lifespan on (configuration revisions, scheduler),
    ``proxy_headers=False`` as in ``silene run``: only
    ``network.trusted_proxies`` decides whose ``X-Forwarded-*`` counts.
    """
    return uvicorn.Config(
        app,
        host=host,
        port=port,
        reload=False,
        proxy_headers=False,
        log_level="info",
    )


def restart_in_process() -> None:
    """The launcher starts its server again after a restart (decision I-33).

    The server has stopped (its lifespan released the serving lock): the
    jobs stop and every database handle closes, a prepared restore is
    switched in and a migration runs as at any start, then everything is
    read again from disk.
    """
    from app.dependencies import container

    container.close_data()
    migrate_before_start()
    container.reopen()
    _initialize_state()


def erase_after_stop(home: Path) -> Any:
    """The server has stopped for an erasure asked from the console (decision I-38).

    Every database handle and the instance lock are released, the log
    file under ``home`` is closed, then :func:`app.maintenance.erasure.erase`
    checks ``home`` again and deletes it. Returns its
    :class:`~app.maintenance.erasure.ErasureReport` (also kept as
    ``erasure.control.last_report``); a refusal deletes nothing.
    """
    from app.dependencies import container
    from app.maintenance import erasure

    container.close_data()
    erasure.detach_logs(home)
    try:
        report = erasure.erase(home)
    except AppError as exc:
        report = erasure.ErasureReport(str(home), False, 0, 0, exc.message)
    erasure.control.last_report = report
    return report


def erasure_message(report: Any) -> str:
    """What the operator reads once the launcher erased, or failed to (I-38)."""
    if report.erased:
        return (
            f"Silene erased its data ({report.files} files) in {report.home} and closed.\n"
            "Remove the program with your system's uninstaller if you have not yet."
        )
    return (
        f"Silene could not erase all of its data in {report.home}: {report.error}\n"
        "Silene stopped; delete what remains of that directory yourself."
    )


def _say_erasure(report: Any, *, windowed: bool) -> int:
    """Print the erasure's result (original streams), and show it in a dialog when windowed."""
    message = erasure_message(report)
    for stream in (sys.__stdout__, sys.stdout):
        if stream is not None:
            with contextlib.suppress(Exception):
                print(message, file=stream, flush=True)
            break
    if windowed:
        show_native_dialog("Silene", message)
    return 0 if report.erased else EXIT_ERASE_FAILED


def _stopper(server: uvicorn.Server) -> Callable[[], None]:
    """What stops ``server`` at its next loop turn (a restart asked, I-33)."""

    def stop() -> None:
        server.should_exit = True

    return stop


def _run_server(host: str, port: int) -> bool:
    """``--headless``: uvicorn in this (main) thread; ``True`` if it started.

    ``uvicorn.Server.run`` rather than ``uvicorn.run``: the latter exits
    the process with status 3 when the start fails (a refused lifespan, a
    port taken meanwhile), which is :data:`EXIT_NO_DISPLAY` here. Stopped
    by SIGINT/SIGTERM. A restart asked from the console (I-33) stops the
    server, applies what the next start applies, and serves again.
    """
    from app.maintenance import erasure
    from app.maintenance.restart import control

    while True:
        server = uvicorn.Server(_server_config(host, port))
        control.register(_stopper(server), desktop=True)
        try:
            server.run()
        finally:
            control.unregister()
        if not server.started:
            return False
        target = erasure.control.consume()
        if target is not None:
            # Erasing this computer's data (I-38): done, the launcher exits.
            erase_after_stop(target)
            return True
        if not control.consume():
            return True
        logger.warning("desktop_restart host=%s port=%s", host, port)
        restart_in_process()


class BackgroundServer:
    """The windowed launcher's uvicorn, in a daemon thread it can stop (I-29).

    ``uvicorn.Server`` in a thread installs no signal handler; the
    launcher stops it by ``should_exit``, which runs the lifespan's
    shutdown and closes the listening socket. A restart asked from the
    console (I-33) stops it the same way; the thread then applies what
    the next start applies and serves again on the same address, the
    window left open.
    """

    def __init__(self, host: str, port: int, app: Any = "app.main:app") -> None:
        # The same server as _run_server's, in a thread.
        self.host, self.port, self.app = host, port, app
        self.server = uvicorn.Server(_server_config(host, port, app))
        self._stopping = False
        self.thread = threading.Thread(target=self._serve, daemon=True, name="silene-uvicorn")

    def _serve(self) -> None:
        from app.maintenance import erasure
        from app.maintenance.restart import control

        while True:
            control.register(self._request_stop, desktop=True)
            try:
                self.server.run()
            finally:
                control.unregister()
            if self._stopping or not self.server.started:
                return
            target = erasure.control.consume()
            if target is not None:
                # Erasing this computer's data (I-38): the report is kept
                # as erasure.control.last_report for launch() to show.
                erase_after_stop(target)
                _close_windows()
                return
            if not control.consume():
                return
            logger.warning("desktop_restart host=%s port=%s", self.host, self.port)
            try:
                restart_in_process()
            except Exception:
                logger.exception("desktop_restart_failed")
                return
            self.server = uvicorn.Server(_server_config(self.host, self.port, self.app))

    def _request_stop(self) -> None:
        self.server.should_exit = True

    def start(self) -> None:
        self.thread.start()

    def is_alive(self) -> bool:
        return self.thread.is_alive()

    def join(self) -> None:
        """Serve until the process ends (a dialog gave the address)."""
        self.thread.join()

    def stop(self, timeout: float = SERVER_STOP_TIMEOUT) -> bool:
        """Stop serving; ``True`` once the thread is gone (port closed)."""
        self._stopping = True
        self.server.should_exit = True
        self.thread.join(timeout)
        return not self.thread.is_alive()


def _close_windows() -> None:
    """Close the launcher's window(s), from the server thread (an erasure, I-38)."""
    with contextlib.suppress(Exception):
        import webview

        for window in list(webview.windows):
            window.destroy()


def _start_server(host: str, port: int, app: Any = "app.main:app") -> BackgroundServer:
    server = BackgroundServer(host, port, app)
    server.start()
    return server


def _wait_for_server(
    host: str, port: int, server: BackgroundServer, timeout: float = SERVER_START_TIMEOUT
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


def _stop_server(server: BackgroundServer) -> None:
    """Stop the server, then free the instance lock it may hold (I-29)."""
    if not server.stop():
        logger.error("desktop_server_stop_timeout seconds=%s", SERVER_STOP_TIMEOUT)
    from app.dependencies import container

    container.release_store()


# How long a dialog's osascript may take to fail before it counts as shown
# (I-29): a compile or launch error comes back at once; a dialog on screen
# keeps osascript running until the user clicks.
OSASCRIPT_FAIL_WINDOW = 3.0
OSASCRIPT_WAIT = 10.0


def applescript_string(text: str) -> str:
    """``text`` as an AppleScript string literal (double quotes, escaped)."""
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _show_macos_dialog(title: str, body: str) -> bool:
    """``display dialog`` through ``osascript``, the script on its stdin.

    Never on the command line: the body may hold the one-time link, and
    ``ps`` shows every process's arguments to every local user. Shown once
    osascript runs without failing (I-29): an osascript that exits with an
    error within :data:`OSASCRIPT_FAIL_WINDOW` (no window server, a script
    error) showed nothing, so the caller stops; one still running after it
    (the dialog waits for a click) or that ended well counts as shown, and
    the dialog stays on screen.
    """
    import subprocess

    script = (
        f"display dialog {applescript_string(body)} with title {applescript_string(title)} "
        'buttons {"OK"} default button "OK"'
    )
    try:
        dialog = subprocess.Popen(  # fixed argv; the script goes on stdin
            ["osascript", "-"],  # noqa: S607
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        assert dialog.stdin is not None
        dialog.stdin.write(script)
        dialog.stdin.close()
    except Exception:
        logger.exception("native_dialog_failed_macos")
        return False
    try:
        code = dialog.wait(timeout=OSASCRIPT_FAIL_WINDOW)
    except subprocess.TimeoutExpired:
        # On screen, waiting for a click: shown. Give the user a moment,
        # never kill it.
        with contextlib.suppress(subprocess.TimeoutExpired):
            dialog.wait(timeout=OSASCRIPT_WAIT - OSASCRIPT_FAIL_WINDOW)
        return True
    if code != 0:
        error = ""
        with contextlib.suppress(Exception):
            error = (dialog.stderr.read() if dialog.stderr else "")[-300:]
        logger.error("native_dialog_failed_macos osascript exited %s: %s", code, error.strip())
        return False
    return True


def show_native_dialog(title: str, body: str) -> bool:
    """Best-effort native message box with ``title`` + ``body``.

    Windows: uses ``user32.MessageBoxW`` via ctypes (no extra dep,
    bundled WinAPI).  macOS: uses ``osascript`` to display a dialog.
    Linux/other: falls back to ``tkinter.messagebox`` when available.
    Returns ``True`` when something visible was shown, ``False``
    otherwise: a windowed launch with neither a window nor a dialog
    stops (I-29).
    """
    # Keep imports platform-specific so an unavailable backend never
    # breaks the launcher on the other OSes.
    if sys.platform == "win32":
        try:
            import ctypes

            # 0 is MessageBoxW's failure; any button is a dialog shown.
            shown = ctypes.windll.user32.MessageBoxW(
                0, body, title, 0x00000040
            )  # MB_ICONINFORMATION
        except Exception:
            logger.exception("native_dialog_failed_windows")
            return False
        if not shown:
            logger.error("native_dialog_failed_windows MessageBoxW returned 0")
            return False
        return True
    if sys.platform == "darwin":
        return _show_macos_dialog(title, body)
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
    server that did not start (refused lifespan, port taken) returns
    :data:`EXIT_START_REFUSED`, never uvicorn's own 3 (:data:`EXIT_NO_DISPLAY`).
    """
    config = ConfigManager(require_existing=True).config
    key_source = describe_bootstrap_key_source(config.auth.bootstrap_admin_key)
    print(
        f"Silene (headless) on http://{host}:{port}/admin/login: sign in with the "
        f"admin key from {key_source}",
        flush=True,
    )
    if not _run_server(host, port):
        logger.error("desktop_server_not_started host=%s port=%s", host, port)
        print("Silene cannot start: the server did not start (see the log).", file=sys.stderr)
        return EXIT_START_REFUSED
    from app.maintenance import erasure

    report, erasure.control.last_report = erasure.control.last_report, None
    if report is not None:
        return _say_erasure(report, windowed=False)
    return 0


def require_loopback_host(host: str) -> None:
    """The launcher serves on a loopback literal only (decision I-28)."""
    if not is_loopback_literal(host):
        raise ValueError(
            f"The desktop launcher serves on a loopback address only, not {host!r}: "
            "use `silene run` to serve on another address."
        )


def mark_desktop_process(host: str) -> None:
    """Record, in memory, that this process is the launcher's (I-28).

    Before uvicorn starts, after the host was checked. On this loopback
    server alone, a local request's session cookie goes without
    ``Secure``; nothing in the environment or the configuration can set
    this.
    """
    from app.dependencies import container

    container.mark_desktop_launcher(host)
    logger.info(
        "desktop_session_cookie_loopback host=%s: the admin session cookie leaves "
        "Secure out for local requests to this loopback server (decision I-28)",
        host,
    )


def _key_source() -> str:
    with contextlib.suppress(Exception):
        config = ConfigManager(require_existing=True).config
        return describe_bootstrap_key_source(config.auth.bootstrap_admin_key)
    return describe_bootstrap_key_source("")


def _no_display(server: BackgroundServer, home: Path) -> int:
    """Neither a window nor a dialog: stop, say why, exit 3 (decision I-29).

    Nothing serves invisibly: the server stops (port and instance lock
    freed). The reason goes to the original stderr, which a terminal
    shows even though ``launcher.log`` took ``sys.stderr``, and to the
    log; it never holds the one-time link, which expires by itself.
    """
    message = (
        "Silene could not open a window or show a dialog: it stopped, nothing is served.\n"
        "To serve without a window, run:  silene-desktop --headless\n"
        "(the installed app takes the same option); it prints the address, where you "
        f"sign in with the admin key from {_key_source()}.\n"
        f"Log: {home / 'logs' / 'launcher.log'}"
    )
    logger.error("desktop_no_display %s", message.replace("\n", " "))
    _stop_server(server)
    stream = sys.__stderr__
    if stream is not None:
        with contextlib.suppress(Exception):
            print(message, file=stream, flush=True)
    return EXIT_NO_DISPLAY


def _show_window(server: BackgroundServer, home: Path, magic_url: str) -> int:
    """The window on the one-time link; a dialog when it cannot open."""
    try:
        import webview
    except ImportError:
        logger.warning("pywebview_unavailable; falling back to native dialog")
        # Surface the URL through whatever the OS can show natively;
        # keep the server running so the operator can paste into a
        # browser once the dialog is dismissed.
        shown = show_native_dialog(
            "Silene",
            (
                "Silene is running but the embedded window is unavailable.\n\n"
                f"Open this URL in your browser to finish setup:\n{magic_url}"
            ),
        )
    else:
        try:
            webview.create_window("Silene", magic_url, width=1100, height=820)
            webview.start()  # blocking — returns when the user closes the window
            return 0
        except Exception:
            # WebView2 runtime missing on Windows 10 <2004, WebKitGTK
            # missing on headless Linux, etc.
            logger.exception("pywebview_start_failed; falling back to native dialog")
            shown = show_native_dialog(
                "Silene — embedded window failed to open",
                (
                    "Silene is running but the embedded window failed to start "
                    "(usually a missing WebView2 runtime on Windows 10, or "
                    "missing WebKitGTK on Linux).\n\n"
                    f"Open this URL in your browser to finish setup:\n{magic_url}"
                ),
            )
    if not shown:
        return _no_display(server, home)
    # A dialog gave the address: keep serving until the process is stopped.
    with contextlib.suppress(KeyboardInterrupt):
        server.join()
    return 0


def _redact(text: str, otp: str) -> str:
    """No one-time link in anything --webview-check reports."""
    if text.startswith(OTP_PATH_PREFIX):
        return OTP_PATH_PREFIX + "<redacted>"
    return text.replace(otp, "<redacted>") if otp else text


def _short_error(exc: BaseException) -> str:
    """``Type: message``, on one line and bounded, for the check's report."""
    message = " ".join(str(exc).split())
    return f"{type(exc).__name__}: {message[:200]}" if message else type(exc).__name__


def _events_state(window: Any) -> dict[str, bool]:
    """Which of pywebview's window events fired (diagnostics of the check).

    ``loaded`` and ``_pywebviewready`` are set once pywebview injected its
    bridge into the page; ``evaluate_js`` waits for the latter.
    """
    events = getattr(window, "events", None)
    state: dict[str, bool] = {}
    for name, key in WEBVIEW_EVENTS:
        is_set = getattr(getattr(events, name, None), "is_set", None)
        if callable(is_set):
            with contextlib.suppress(Exception):
                state[key] = bool(is_set())
    return state


def _evaluate(window: Any, method: str) -> tuple[dict[str, Any] | None, str | None]:
    """Run :data:`WEBVIEW_CHECK_SCRIPT` by ``window.<method>``, bounded.

    In a worker thread joined for :data:`WEBVIEW_EVALUATE_TIMEOUT`: a call
    that blocks (a GUI loop that never serves it) is reported as such
    instead of hiding behind the overall timeout. Returns the page state,
    or ``None`` and why.
    """
    outcome: dict[str, Any] = {}

    def call() -> None:
        try:
            outcome["value"] = getattr(window, method)(WEBVIEW_CHECK_SCRIPT)
        except BaseException as exc:  # reported, never raised in the GUI's thread
            outcome["error"] = exc

    worker = threading.Thread(target=call, daemon=True, name=f"silene-webview-{method}")
    worker.start()
    worker.join(WEBVIEW_EVALUATE_TIMEOUT)
    if worker.is_alive():
        return None, f"{method} did not return within {WEBVIEW_EVALUATE_TIMEOUT:.0f} s"
    if "error" in outcome:
        return None, f"{method}: {_short_error(outcome['error'])}"
    value = outcome.get("value")
    try:
        state = json.loads(value) if isinstance(value, (str, bytes)) else value
    except ValueError as exc:
        return None, f"{method}: unreadable result ({_short_error(exc)})"
    if not isinstance(state, dict):
        return None, f"{method} returned {type(value).__name__}, not the page state"
    return state, None


def _drive_webview_check(window: Any, report: dict[str, Any], otp: str) -> None:
    """In pywebview's worker thread: wait for the wizard, then close.

    The page state is read by ``evaluate_js`` (pywebview's bridge), and by
    ``run_js`` (the engine's own evaluation, without the bridge) when the
    former fails: same script, same check. Each failure is kept in the
    report (``errors``), with the window events that fired, so a failed
    check says why rather than only that time ran out.
    """
    deadline = time.monotonic() + WEBVIEW_CHECK_TIMEOUT
    errors: dict[str, str] = {}
    blocked: set[str] = set()
    try:
        while time.monotonic() < deadline:
            state = None
            for method in ("evaluate_js", "run_js"):
                if method in blocked or not callable(getattr(window, method, None)):
                    continue
                state, error = _evaluate(window, method)
                if state is not None:
                    break
                errors[method] = _redact(str(error), otp)
                if error and "did not return" in error:
                    blocked.add(method)
            report["errors"] = dict(errors)
            report["events"] = _events_state(window)
            if state is None:
                if not any(
                    callable(getattr(window, m, None)) and m not in blocked
                    for m in ("evaluate_js", "run_js")
                ):
                    break  # every way of reading the page is stuck
                time.sleep(0.5)
                continue
            report["path"] = _redact(str(state.get("path", "")), otp)
            report["form"] = bool(state.get("form"))
            if report["path"] == WIZARD_PATH and report["form"]:
                report.update(ok=True, reason=None)
                return
            if report["path"] == LOGIN_PATH and state.get("ready") == "complete":
                # The one-time link's session did not hold: the cookie was
                # refused, the window fell back to the sign-in page.
                report["reason"] = "the window landed on the sign-in page"
                return
            time.sleep(0.5)
        last = "; ".join(errors.values())
        report["reason"] = f"no setup wizard within {WEBVIEW_CHECK_TIMEOUT:.0f} s" + (
            f" (last errors: {last})" if last else ""
        )
    finally:
        with contextlib.suppress(Exception):
            window.destroy()


class RequestTrail:
    """The in-process server's view of ``--webview-check`` (I-28 evidence).

    A transparent ASGI wrapper around ``app.main:app`` that notes, for the
    one-time link, the wizard and its stylesheet only: the status, whether
    the peer was the loopback and whether the request carried the admin
    session cookie. The link itself is never kept. It tells, beside the
    window's own reading, whether the cookie round trip happened.
    """

    WATCHED = (WIZARD_PATH, "/admin-static/admin.css")

    def __init__(self, app: Any) -> None:
        self.app = app
        self.entries: list[dict[str, Any]] = []

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        path = str(scope.get("path", "")) if scope.get("type") == "http" else ""
        if not (path in self.WATCHED or path.startswith(OTP_PATH_PREFIX)):
            await self.app(scope, receive, send)
            return
        seen: dict[str, int] = {}

        async def noting_send(message: Any) -> None:
            if message.get("type") == "http.response.start":
                seen["status"] = int(message.get("status", 0))
            await send(message)

        try:
            await self.app(scope, receive, noting_send)
        finally:
            from app.admin_ui.auth import SESSION_COOKIE
            from app.network.address import is_loopback_peer

            cookie = b""
            for name, value in scope.get("headers") or []:
                if name == b"cookie":
                    cookie += value + b";"
            client = scope.get("client")
            self.entries.append(
                {
                    "path": OTP_PATH_PREFIX + "<redacted>"
                    if path.startswith(OTP_PATH_PREFIX)
                    else path,
                    "status": seen.get("status"),
                    "loopback": is_loopback_peer(str(client[0]) if client else None),
                    "session": f"{SESSION_COOKIE}=".encode() in cookie,
                }
            )

    def round_trip(self) -> bool:
        """The link consumed (303), then the wizard (200) with the session, then its CSS."""
        stage = 0
        for entry in self.entries:
            if not entry["loopback"]:
                continue
            if stage == 0 and entry["path"].startswith(OTP_PATH_PREFIX) and entry["status"] == 303:
                stage = 1
            elif (
                stage == 1
                and entry["path"] == WIZARD_PATH
                and entry["status"] == 200
                and entry["session"]
            ):
                stage = 2
            elif stage == 2 and entry["path"] != WIZARD_PATH and entry["status"] == 200:
                return True
        return False


def _webview_check(
    server: BackgroundServer, magic_url: str, otp: str, trail: RequestTrail | None = None
) -> int:
    """``--webview-check``: the one-time link in the real window (I-28).

    Prints one JSON line (to the original stdout, and to the log) that
    never holds the link; 0 when the wizard's form showed, 1 otherwise,
    including when no window can open: never a silent skip. The server's
    trail (``server``, ``server_round_trip``) is reported beside it as
    evidence; the window's reading alone decides.
    """
    report: dict[str, Any] = {
        "check": "webview",
        "ok": False,
        "path": None,
        "form": False,
        "reason": None,
    }
    try:
        import webview
    except ImportError:
        report["reason"] = "pywebview is not available"
    else:
        try:
            report["platform"] = sys.platform
            window = webview.create_window("Silene", magic_url, width=1100, height=820)
            webview.start(_drive_webview_check, (window, report, otp))
        except Exception as exc:
            report.update(ok=False, reason=f"the window did not open: {type(exc).__name__}")
    _stop_server(server)
    if trail is not None:
        report["server"] = trail.entries[-10:]
        report["server_round_trip"] = trail.round_trip()
    line = _redact(json.dumps(report, sort_keys=True), otp)
    logger.info("desktop_webview_check %s", line)
    stream = sys.__stdout__
    if stream is not None:
        with contextlib.suppress(Exception):
            print(line, file=stream, flush=True)
    return 0 if report["ok"] else 1


def launch(
    *,
    host: str = LOOPBACK,
    port: int | None = None,
    headless: bool = False,
    webview_check: bool = False,
) -> int:
    """Top-level entry point used by the Briefcase bundle.

    Returns the process exit code. Keeping it importable (rather than
    inlining everything in ``main``) makes it testable. Raises
    :class:`AppError` when the data cannot be migrated (I-12): nothing
    is served then; :class:`ValueError` for a host that is not a loopback
    literal (I-28).
    """
    require_loopback_host(host)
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
        mark_desktop_process(host)
        logger.info("desktop_headless host=%s port=%s", host, selected_port)
        return _serve_headless(host, selected_port)

    _, otp = prepare_state_and_mint_otp()
    mark_desktop_process(host)
    magic_url = f"http://{host}:{selected_port}/admin/setup-otp/{otp}"

    # The one-time link is an admin credential until used: it goes to the
    # window and to a real terminal, never to launcher.log (L0-bis).
    logger.info("desktop_launching host=%s port=%s", host, selected_port)
    print("Silene desktop launcher")
    print("------------------------")
    print(f"Home directory: {home}")
    # A windowed build may have no stdout at all.
    if not webview_check and sys.stdout is not None and sys.stdout.isatty():
        print("Open this URL if the window does not appear:")
        print(f"  {magic_url}")
    else:
        print(
            "If the window does not appear, sign in at "
            f"http://{host}:{selected_port}/admin/login with the admin key "
            f"from {describe_bootstrap_key_source('')}"
        )

    # --webview-check: the server's own trail of the round trip, as evidence.
    trail = None
    if webview_check:
        from app.main import app as asgi_app

        trail = RequestTrail(asgi_app)
    server = (
        _start_server(host, selected_port)
        if trail is None
        else _start_server(host, selected_port, trail)
    )
    if not _wait_for_server(host, selected_port, server):
        # Never a window on a dead address: the lifespan refused the
        # start or the server never answered.
        logger.error("desktop_server_not_started host=%s port=%s", host, selected_port)
        _stop_server(server)
        if not webview_check:
            show_native_dialog(
                "Silene cannot start",
                (
                    "The Silene server did not start; nothing is being served.\n"
                    f"The reason is in the log: {home}/logs/launcher.log"
                ),
            )
        return EXIT_START_REFUSED

    if webview_check:
        return _webview_check(server, magic_url, otp, trail)
    code = _show_window(server, home, magic_url)
    from app.maintenance import erasure

    report, erasure.control.last_report = erasure.control.last_report, None
    if report is not None:
        return _say_erasure(report, windowed=True)
    return code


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
        "--webview-check",
        action="store_true",
        help="Open the real window on the one-time link, check that the setup wizard shows "
        "(evaluate_js), print one JSON line without the link, then exit (1 on failure)",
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
    if args.webview_check and headless:
        message = (
            f"--webview-check opens the window: not with --headless or "
            f"{var_name('DESKTOP_HEADLESS')}=1."
        )
        logger.error("desktop_options_refused %s", message)
        print(message, file=sys.stderr)
        return EXIT_START_REFUSED
    try:
        return launch(port=args.port, headless=headless, webview_check=args.webview_check)
    except KeyboardInterrupt:
        return 0
    except AppError as exc:
        # A migration that failed (data restored) or was refused (I-12):
        # nothing is served, and the operator is told why.
        logger.error("desktop_start_refused code=%s message=%s", exc.code, exc.message)
        print(f"Silene cannot start: {exc.message}\n(code: {exc.code})", file=sys.stderr)
        if not headless and not args.webview_check:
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
