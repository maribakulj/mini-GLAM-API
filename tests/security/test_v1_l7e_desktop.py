"""Lot L7-e, part 2: the desktop launcher (decisions I-28, I-29).

I-28: the admin session cookie leaves ``Secure`` out on the desktop
launcher's own loopback server only, for a local request, and nowhere
else; ``launch`` refuses a non-loopback host; ``--webview-check`` drives
the real window through ``evaluate_js``. I-29: a windowed launch with
neither a window nor a dialog stops its server and exits 3, saying why
on the original stderr without the one-time link.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import types
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient
from starlette.requests import Request
from starlette.responses import Response

from app import desktop
from app.admin_ui import routes as admin_routes
from app.auth.session_cookie import (
    desktop_cookie_exception,
    is_loopback_literal,
    session_cookie_secure,
)
from app.config.models import AppConfig
from app.dependencies import container
from app.network.address import RELAY_HEADERS
from app.store.environment import InstanceLock, StoreUnavailable

ROOT = Path(__file__).resolve().parents[2]
ADMIN_KEY = "test-admin-key-abcdefghijklmnop"
LOCAL = "http://127.0.0.1:8765"


def _secure_by_default() -> None:
    """The production default (conftest turns Secure off for TestClient)."""
    cfg = container.config.model_copy(deep=True)
    cfg.auth.admin_cookie_secure = True
    cfg.auth.admin_cookie_samesite = "strict"
    container.config = cfg


def _sign_in(
    *,
    base_url: str = LOCAL,
    peer: str = "127.0.0.1",
    headers: dict[str, str] | None = None,
) -> str:
    """The ``Set-Cookie`` of a sign-in, lower-cased."""
    from app.main import app

    client = TestClient(app, base_url=base_url, client=(peer, 50000), follow_redirects=False)
    response = client.post("/admin/login", data={"api_key": ADMIN_KEY}, headers=headers or {})
    assert response.status_code == 303, response.text
    return response.headers["set-cookie"].lower()


def _attributes(set_cookie: str) -> set[str]:
    return {part.strip() for part in set_cookie.split(";")[1:]}


@pytest.fixture
def desktop_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    """What ``app.desktop.launch`` sets before uvicorn starts."""
    _secure_by_default()
    container.mark_desktop_launcher("127.0.0.1")


# ---------------------------------------------------------------------------
# I-28: the Secure attribute
# ---------------------------------------------------------------------------


def test_without_the_flag_the_cookie_is_secure() -> None:
    _secure_by_default()
    attributes = _attributes(_sign_in())
    assert {"secure", "httponly", "samesite=strict"} <= attributes


def test_the_desktop_loopback_request_gets_no_secure(desktop_flag: None) -> None:
    attributes = _attributes(_sign_in())
    assert "secure" not in attributes
    assert {"httponly", "samesite=strict"} <= attributes


def test_the_one_time_link_exchange_follows_the_same_rule(desktop_flag: None) -> None:
    from app.main import app

    otp = container.store.create_setup_otp("admin", ttl_seconds=300)
    client = TestClient(app, base_url=LOCAL, client=("127.0.0.1", 1), follow_redirects=False)
    response = client.get(f"/admin/setup-otp/{otp}")
    assert response.status_code == 303
    attributes = _attributes(response.headers["set-cookie"].lower())
    assert "secure" not in attributes and "httponly" in attributes


@pytest.mark.parametrize("relay", RELAY_HEADERS)
def test_a_relay_header_forces_secure(desktop_flag: None, relay: str) -> None:
    value = "for=127.0.0.1" if relay == "forwarded" else "127.0.0.1"
    assert "secure" in _attributes(_sign_in(headers={relay: value}))


def test_a_remote_peer_forces_secure(desktop_flag: None) -> None:
    assert "secure" in _attributes(_sign_in(peer="192.0.2.10"))


def test_a_non_loopback_host_forces_secure(desktop_flag: None) -> None:
    cfg = container.config.model_copy(deep=True)
    cfg.network.allowed_hosts = ["musee.example"]  # answered, but not local
    container.config = cfg
    # Loopback socket and peer, a public name in Host.
    assert "secure" in _attributes(_sign_in(headers={"host": "musee.example:8765"}))


def test_a_declared_public_address_forces_secure(desktop_flag: None) -> None:
    cfg = container.config.model_copy(deep=True)
    cfg.network.public_base_url = "http://musee.example"
    container.config = cfg
    assert "secure" in _attributes(_sign_in())


def test_samesite_none_forces_secure(desktop_flag: None) -> None:
    cfg = container.config.model_copy(deep=True)
    cfg.auth.admin_cookie_samesite = "none"
    container.config = cfg
    attributes = _attributes(_sign_in())
    assert "secure" in attributes and "samesite=none" in attributes


def test_lax_is_honoured_without_secure(desktop_flag: None) -> None:
    cfg = container.config.model_copy(deep=True)
    cfg.auth.admin_cookie_samesite = "lax"
    container.config = cfg
    attributes = _attributes(_sign_in())
    assert "secure" not in attributes and "samesite=lax" in attributes


def _request(
    *, server: tuple[str, int] = ("127.0.0.1", 8765), headers: list[tuple[bytes, bytes]]
) -> Request:
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/admin/logout",
            "headers": headers,
            "client": ("127.0.0.1", 50000),
            "server": server,
            "scheme": "http",
            "query_string": b"",
        }
    )


@pytest.mark.parametrize("flag", [False, True])
def test_the_cookie_is_cleared_with_the_attributes_it_was_set_with(
    flag: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    _secure_by_default()
    if flag:
        container.mark_desktop_launcher("127.0.0.1")
    response = Response()
    admin_routes._clear_session_cookie(response, _request(headers=[(b"host", b"127.0.0.1:8765")]))
    cleared = _attributes(response.headers["set-cookie"].lower())
    assert {"httponly", "samesite=strict", "max-age=0"} <= cleared
    assert ("secure" in cleared) is not flag


def test_the_server_socket_must_be_loopback(desktop_flag: None) -> None:
    """Bound to loopback by the launcher, and reached there."""
    request = _request(server=("192.0.2.1", 8765), headers=[(b"host", b"127.0.0.1:8765")])
    assert session_cookie_secure(request, container.config)
    local = _request(headers=[(b"host", b"127.0.0.1:8765")])
    assert not session_cookie_secure(local, container.config)


def test_the_operator_choice_still_turns_secure_off() -> None:
    """``admin_cookie_secure: false`` keeps its meaning, flag or not."""
    request = _request(headers=[(b"host", b"127.0.0.1:8765")])
    config = AppConfig()
    config.auth.admin_cookie_secure = False
    assert not session_cookie_secure(request, config)


def test_all_five_conditions_are_required() -> None:
    good: dict[str, Any] = {
        "desktop_bind": "127.0.0.1",
        "server_host": "127.0.0.1",
        "host_header": "127.0.0.1:8765",
        "peer": "127.0.0.1",
        "header_names": ["host", "content-type"],
        "public_base_url": None,
        "samesite": "strict",
    }
    assert desktop_cookie_exception(**good)
    for key, bad in (
        ("desktop_bind", None),
        ("desktop_bind", "0.0.0.0"),
        ("desktop_bind", "localhost"),
        ("server_host", "10.0.0.2"),
        ("host_header", "musee.example"),
        ("peer", "10.0.0.3"),
        ("peer", "testclient"),
        ("header_names", ["host", "x-forwarded-for"]),
        ("public_base_url", "http://musee.example"),
        ("samesite", "none"),
    ):
        assert not desktop_cookie_exception(**{**good, key: bad}), (key, bad)


def test_loopback_literals() -> None:
    for host in ("127.0.0.1", "127.0.0.2", "::1", "[::1]"):
        assert is_loopback_literal(host), host
    for host in ("0.0.0.0", "::", "localhost", "192.168.1.10", "", None, "10.0.0.1"):
        assert not is_loopback_literal(host), host


# ---------------------------------------------------------------------------
# I-28: nothing but app.desktop can set the flag
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "SILENE_DESKTOP",
        "SILENE_DESKTOP_LAUNCHER",
        "SILENE_DESKTOP_LOOPBACK",
        "SILENE_DESKTOP_HEADLESS",
        "SILENE_DESKTOP_CONSOLE",
        "SILENE_ADMIN_COOKIE_SECURE",
        "SILENE_COOKIE_SECURE",
    ],
)
def test_no_environment_variable_sets_the_flag(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.dependencies import Container

    monkeypatch.setenv(name, "1")
    assert Container().desktop_loopback_bind is None
    _secure_by_default()
    assert "secure" in _attributes(_sign_in())


@pytest.mark.parametrize(
    "block",
    [
        {"auth": {"desktop_loopback": True}},
        {"auth": {"desktop": True}},
        {"network": {"desktop_loopback": True}},
        {"desktop": {"loopback": True}},
    ],
)
def test_no_configuration_key_sets_the_flag(block: dict[str, Any]) -> None:
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        AppConfig.model_validate(block)
    assert "desktop" not in json.dumps(AppConfig().model_dump(mode="json"))


def test_only_the_launcher_sets_the_flag() -> None:
    callers = []
    for path in (ROOT / "app").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "mark_desktop_launcher(" in text:
            callers.append(path.relative_to(ROOT).as_posix())
        if path.name != "dependencies.py":
            assert "_desktop_loopback_bind" not in text, path
    assert sorted(callers) == ["app/dependencies.py", "app/desktop.py"]
    source = (ROOT / "app" / "auth" / "session_cookie.py").read_text(encoding="utf-8")
    assert "env(" not in source and "os.environ" not in source and "getenv" not in source


def test_the_container_refuses_a_non_loopback_flag() -> None:
    for host in ("0.0.0.0", "localhost", "192.0.2.1"):
        with pytest.raises(ValueError):
            container.mark_desktop_launcher(host)
    assert container.desktop_loopback_bind is None


# ---------------------------------------------------------------------------
# I-28: launch refuses a non-loopback host, sets the flag, logs it
# ---------------------------------------------------------------------------


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("SILENE_HOME", str(home))
    monkeypatch.setenv("SILENE_DESKTOP_CONSOLE", "1")
    for name in (
        "SILENE_STATE_DB_PATH",
        "SILENE_CONFIG_SEED",
        "SILENE_MIRROR_DB_PATH",
        "SILENE_BOOTSTRAP_ADMIN_KEY",
        "SILENE_DESKTOP_HEADLESS",
    ):
        monkeypatch.delenv(name, raising=False)
    return home


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.168.1.10", "localhost", "example.org"])
def test_launch_refuses_a_non_loopback_host(
    host: str, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(desktop, "prepare_state", lambda: pytest.fail("prepared"))
    monkeypatch.setattr(desktop, "_run_server", lambda *a: pytest.fail("served"))
    monkeypatch.setattr(desktop, "_start_server", lambda *a: pytest.fail("served"))
    for headless in (True, False):
        with pytest.raises(ValueError, match="loopback"):
            desktop.launch(host=host, port=8765, headless=headless)
    assert container.desktop_loopback_bind is None


def test_headless_sets_the_flag_before_serving(
    home: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    seen: list[str | None] = []
    monkeypatch.setattr(
        desktop,
        "_run_server",
        lambda host, port: seen.append(container.desktop_loopback_bind) or True,
    )
    port = desktop.find_free_port(start=31765, count=32)
    with caplog.at_level("INFO", logger="silene.desktop"):
        assert desktop.launch(port=port, headless=True) == 0
    assert seen == ["127.0.0.1"]
    assert "desktop_session_cookie_loopback" in caplog.text and "I-28" in caplog.text


def test_silene_start_and_run_never_set_the_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import argparse

    from app import cli

    flags: list[str | None] = []

    class Server:
        started = True
        should_exit = False

        def __init__(self, _config: object) -> None:
            flags.append(container.desktop_loopback_bind)

        def run(self) -> None:
            return None

    monkeypatch.setattr(cli.uvicorn, "Server", Server)
    cli.cmd_start(argparse.Namespace(host="127.0.0.1", port=8000, no_browser=True))
    cli.cmd_run(argparse.Namespace(host="127.0.0.1", port=8000, reload=False))
    assert flags == [None, None]


# ---------------------------------------------------------------------------
# I-29: no window and no dialog
# ---------------------------------------------------------------------------


class _StdErr:
    def __init__(self) -> None:
        self.text = ""

    def write(self, text: str) -> int:
        self.text += text
        return len(text)

    def flush(self) -> None:
        return None


def _windowed_without_display(
    home: Path, monkeypatch: pytest.MonkeyPatch, webview: Any, ports: int
) -> tuple[int, int, str, str, float]:
    """Launch for real (uvicorn on loopback), no window, failed dialog."""
    otp = "OTP-NEVER-PRINTED-0123456789"
    real_prepare = desktop.prepare_state

    def prepare(**_: Any) -> tuple[str, str]:
        _, key = real_prepare()
        return key, otp

    monkeypatch.setattr(desktop, "prepare_state_and_mint_otp", prepare)
    monkeypatch.setitem(sys.modules, "webview", webview)
    monkeypatch.setattr(desktop, "show_native_dialog", lambda *_: False)
    stderr = _StdErr()
    monkeypatch.setattr(sys, "__stderr__", stderr)
    port = desktop.find_free_port(start=ports, count=32)
    log = home / "logs" / "launcher.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    code = desktop.launch(port=port)
    elapsed = time.monotonic() - started
    return code, port, stderr.text, otp, elapsed


def _assert_stopped_and_explained(
    code: int, port: int, stderr: str, otp: str, elapsed: float, caplog: Any
) -> None:
    assert code == desktop.EXIT_NO_DISPLAY == 3
    assert elapsed < 60
    assert desktop.port_is_free(port)  # the server stopped
    assert "--headless" in stderr and "bootstrap_admin.key" in stderr
    assert "nothing is served" in stderr
    assert otp not in stderr and "setup-otp" not in stderr
    assert "desktop_no_display" in caplog.text
    assert otp not in caplog.text and "setup-otp" not in caplog.text


def test_no_pywebview_and_no_dialog_stops_with_exit_3(
    home: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level("INFO"):
        result = _windowed_without_display(home, monkeypatch, None, 32765)
    _assert_stopped_and_explained(*result, caplog)


def test_a_webview_that_raises_and_no_dialog_stops_with_exit_3(
    home: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    webview = types.ModuleType("webview")

    def start(*_: Any, **__: Any) -> None:
        raise RuntimeError("no display")

    webview.create_window = lambda *a, **k: object()  # type: ignore[attr-defined]
    webview.start = start  # type: ignore[attr-defined]
    with caplog.at_level("INFO"):
        result = _windowed_without_display(home, monkeypatch, webview, 35765)
    _assert_stopped_and_explained(*result, caplog)


def test_no_display_frees_the_instance_lock(
    home: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    lock = InstanceLock(tmp_path / "held" / "silene.lock")
    lock.acquire()
    monkeypatch.setattr(container, "_instance_lock", lock)
    _windowed_without_display(home, monkeypatch, None, 36765)
    other = InstanceLock(tmp_path / "held" / "silene.lock")
    try:
        other.acquire()  # would raise StoreUnavailable if still held
    except StoreUnavailable:  # pragma: no cover - the failure being tested
        pytest.fail("the instance lock is still held")
    finally:
        other.release()


def test_a_dialog_shown_keeps_serving(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    joined: list[bool] = []

    class Serving:
        def is_alive(self) -> bool:
            return True

        def join(self) -> None:
            joined.append(True)

        def stop(self, timeout: float = 0) -> bool:
            pytest.fail("stopped although the dialog gave the address")

    monkeypatch.setattr(desktop, "prepare_state_and_mint_otp", lambda **_: ("k", "OTP"))
    monkeypatch.setattr(desktop, "_start_server", lambda *a: Serving())
    monkeypatch.setattr(desktop, "_wait_for_server", lambda *a, **k: True)
    monkeypatch.setitem(sys.modules, "webview", None)
    monkeypatch.setattr(desktop, "show_native_dialog", lambda *_: True)
    assert desktop.launch(port=45678) == 0
    assert joined == [True]


class _Osascript:
    """A fake ``osascript`` process: the script arrives on its stdin."""

    def __init__(self, waits: list[Any], argv: list[str], kwargs: dict[str, Any]) -> None:
        self.waits = waits
        self.argv = argv
        self.kwargs = kwargs
        self.written = ""
        self.closed = False
        self.killed = False
        self.stdin = self
        self.stderr = types.SimpleNamespace(read=lambda: "execution error: -1728")

    def write(self, text: str) -> int:
        self.written += text
        return len(text)

    def close(self) -> None:
        self.closed = True

    def wait(self, timeout: float | None = None) -> int:
        answer = self.waits.pop(0)
        if answer == "timeout":
            raise subprocess.TimeoutExpired("osascript", timeout or 0)
        return int(answer)

    def kill(self) -> None:
        self.killed = True


def _osascript(monkeypatch: pytest.MonkeyPatch, waits: list[Any]) -> list[_Osascript]:
    monkeypatch.setattr(desktop.sys, "platform", "darwin")
    started: list[_Osascript] = []

    def popen(argv: list[str], **kwargs: Any) -> _Osascript:
        started.append(_Osascript(waits, list(argv), kwargs))
        return started[-1]

    monkeypatch.setattr(subprocess, "Popen", popen)
    return started


def test_osascript_timeout_counts_as_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    started = _osascript(monkeypatch, ["timeout", "timeout"])
    assert desktop.show_native_dialog("Silene", "body") is True
    assert not started[0].killed  # the dialog stays on screen


def test_osascript_that_fails_at_once_is_not_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    """No window server, a script error: osascript exits non-zero at once (I-29)."""
    _osascript(monkeypatch, [1])
    assert desktop.show_native_dialog("Silene", "body") is False


def test_osascript_clicked_is_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    _osascript(monkeypatch, [0])
    assert desktop.show_native_dialog("Silene", "body") is True


def test_osascript_gets_the_script_on_stdin_never_in_argv(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The body may hold the one-time link: ``ps`` must never show it."""
    started = _osascript(monkeypatch, ["timeout", "timeout"])
    link = f"{LOCAL}/admin/setup-otp/{OTP}"
    body = f'Open "this" URL\\now:\n{link}'
    assert desktop.show_native_dialog('Silene "title"', body) is True
    (dialog,) = started
    assert dialog.argv == ["osascript", "-"]
    assert OTP not in " ".join(dialog.argv)
    assert dialog.kwargs["stdin"] == subprocess.PIPE and dialog.closed
    assert OTP in dialog.written
    # AppleScript string literals: double quotes, backslashes and quotes escaped.
    assert desktop.applescript_string(body) in dialog.written
    assert desktop.applescript_string('a "b" \\ c') == '"a \\"b\\" \\\\ c"'


def test_osascript_that_cannot_start_is_not_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(desktop.sys, "platform", "darwin")

    def missing(*_: Any, **__: Any) -> None:
        raise FileNotFoundError("osascript")

    monkeypatch.setattr(subprocess, "Popen", missing)
    assert desktop.show_native_dialog("Silene", "body") is False


def test_a_failed_message_box_is_not_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(desktop.sys, "platform", "win32")
    user32 = types.SimpleNamespace(MessageBoxW=lambda *a: 0)
    fake_ctypes = types.SimpleNamespace(windll=types.SimpleNamespace(user32=user32))
    monkeypatch.setitem(sys.modules, "ctypes", fake_ctypes)  # type: ignore[arg-type]
    assert desktop.show_native_dialog("Silene", "body") is False


def test_exit_codes_are_distinct() -> None:
    assert (desktop.EXIT_START_REFUSED, desktop.EXIT_PORT_BUSY, desktop.EXIT_NO_DISPLAY) == (
        1,
        2,
        3,
    )


@pytest.mark.skipif(
    bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")),
    reason="a display could show a real dialog",
)
def test_for_real_without_a_display_the_launcher_exits_3(tmp_path: Path) -> None:
    """The bundle's entry module, as a process: stderr is the terminal's."""
    pytest.importorskip("uvicorn")
    try:
        import webview  # noqa: F401
    except Exception:
        pass
    else:  # pragma: no cover - pywebview could open a window
        pytest.skip("pywebview is installed")
    home = tmp_path / "home"
    port = desktop.find_free_port(start=33765, count=64)
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("SILENE_", "PYTHON", "DISPLAY", "WAYLAND"))
    }
    env.update(
        SILENE_HOME=str(home),
        PYTHONPATH=os.pathsep.join([str(ROOT), str(ROOT / "packaging" / "desktop")]),
    )
    started = time.monotonic()
    result = subprocess.run(
        [sys.executable, "-m", "silene", "--port", str(port)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 3, (result.stderr, _log(home))
    assert time.monotonic() - started < 120
    assert "--headless" in result.stderr and "setup-otp" not in result.stderr
    assert desktop.port_is_free(port)
    log = _log(home)
    assert "desktop_no_display" in log and "setup-otp" not in log
    # The lock is free: a selfcheck right after finds it so.
    lock = InstanceLock(home / "silene.lock")
    lock.acquire()
    lock.release()


def _log(home: Path) -> str:
    path = home / "logs" / "launcher.log"
    return path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""


# ---------------------------------------------------------------------------
# I-28: --webview-check
# ---------------------------------------------------------------------------


class _Window:
    def __init__(self, states: list[dict[str, Any]]) -> None:
        self.states = states
        self.scripts: list[str] = []
        self.destroyed = False

    def evaluate_js(self, script: str) -> str:
        self.scripts.append(script)
        state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        return json.dumps(state)

    def destroy(self) -> None:
        self.destroyed = True


def _fake_webview(window: _Window, opened: list[str]) -> types.ModuleType:
    module = types.ModuleType("webview")

    def create_window(title: str, url: str, **_: Any) -> _Window:
        opened.append(url)
        return window

    def start(func: Any = None, args: Any = None, **_: Any) -> None:
        # pywebview runs ``func`` in a thread once the GUI loop runs.
        worker = threading.Thread(target=func, args=args)
        worker.start()
        worker.join()

    module.create_window = create_window  # type: ignore[attr-defined]
    module.start = start  # type: ignore[attr-defined]
    return module


class _Stopped:
    def __init__(self) -> None:
        self.stopped = False

    def is_alive(self) -> bool:
        return not self.stopped

    def stop(self, timeout: float = 0) -> bool:
        self.stopped = True
        return True


OTP = "OTP-WEBVIEW-CHECK-abcdef0123"


def _check(
    monkeypatch: pytest.MonkeyPatch, webview: Any
) -> tuple[int, dict[str, Any], str, _Stopped]:
    monkeypatch.setitem(sys.modules, "webview", webview)
    stdout = _StdErr()
    monkeypatch.setattr(sys, "__stdout__", stdout)
    server = _Stopped()
    code = desktop._webview_check(server, f"{LOCAL}/admin/setup-otp/{OTP}", OTP)  # type: ignore[arg-type]
    lines = [line for line in stdout.text.splitlines() if line.strip()]
    assert len(lines) == 1, stdout.text
    return code, json.loads(lines[0]), lines[0], server


def test_webview_check_passes_on_the_wizard_form(monkeypatch: pytest.MonkeyPatch) -> None:
    window = _Window(
        [
            {"path": f"/admin/setup-otp/{OTP}", "ready": "loading", "form": False},
            {"path": "/admin/ui/setup", "ready": "complete", "form": True},
        ]
    )
    opened: list[str] = []
    code, report, line, server = _check(monkeypatch, _fake_webview(window, opened))
    assert code == 0 and report["ok"] is True and report["path"] == "/admin/ui/setup"
    assert report["form"] is True
    assert opened == [f"{LOCAL}/admin/setup-otp/{OTP}"]  # the real link, in the window
    assert OTP not in line and "setup-otp/OTP" not in line
    assert window.destroyed and server.stopped
    assert "/admin/ui/setup/start" in window.scripts[0] and "location.pathname" in window.scripts[0]


def test_webview_check_fails_on_the_sign_in_page(monkeypatch: pytest.MonkeyPatch) -> None:
    """A refused cookie lands the window on /admin/login: exit 1."""
    window = _Window([{"path": "/admin/login", "ready": "complete", "form": False}])
    code, report, _line, server = _check(monkeypatch, _fake_webview(window, []))
    assert code == 1 and report["ok"] is False and "sign-in" in report["reason"]
    assert window.destroyed and server.stopped


def test_webview_check_never_reports_the_link(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(desktop, "WEBVIEW_CHECK_TIMEOUT", 1.0)
    window = _Window([{"path": f"/admin/setup-otp/{OTP}", "ready": "complete", "form": False}])
    code, report, line, _ = _check(monkeypatch, _fake_webview(window, []))
    assert code == 1 and "within" in report["reason"]
    assert OTP not in line
    assert report["path"] == "/admin/setup-otp/<redacted>"


def test_webview_check_fails_when_no_window_can_open(monkeypatch: pytest.MonkeyPatch) -> None:
    code, report, _, server = _check(monkeypatch, None)  # pywebview missing
    assert code == 1 and "pywebview" in report["reason"] and server.stopped

    broken = types.ModuleType("webview")

    def no_gui(*_: Any, **__: Any) -> None:
        raise RuntimeError("no GUI")

    broken.create_window = lambda *a, **k: object()  # type: ignore[attr-defined]
    broken.start = no_gui  # type: ignore[attr-defined]
    code, report, _, _ = _check(monkeypatch, broken)
    assert code == 1 and "did not open" in report["reason"]


def test_webview_check_option_runs_the_windowed_launch(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(desktop, "launch", lambda **kw: calls.append(kw) or 0)
    assert desktop.main(["--webview-check", "--port", "8765"]) == 0
    assert calls == [{"port": 8765, "headless": False, "webview_check": True}]
    assert desktop.parse_args([]).webview_check is False


def test_webview_check_refuses_headless(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(desktop, "launch", lambda **kw: pytest.fail("launched"))
    assert desktop.main(["--webview-check", "--headless"]) == desktop.EXIT_START_REFUSED
    monkeypatch.setenv("SILENE_DESKTOP_HEADLESS", "1")
    assert desktop.main(["--webview-check"]) == desktop.EXIT_START_REFUSED
    assert "--webview-check" in capsys.readouterr().err


def test_webview_check_through_launch_for_real_server(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """launch(webview_check=True): real uvicorn, fake window that signs in.

    The fake window follows the one-time link like a browser that keeps
    the cookie: the wizard form must be there, and the server stops.
    """
    import httpx

    _secure_by_default()  # only the launcher's flag lets httpx keep the cookie
    # In process, the server is the tests' container: mint the link there.
    monkeypatch.setattr(
        desktop,
        "prepare_state_and_mint_otp",
        lambda **_: ("k", container.store.create_setup_otp("admin", ttl_seconds=300)),
    )
    monkeypatch.setattr(desktop, "WEBVIEW_CHECK_TIMEOUT", 20.0)
    stdout = _StdErr()
    monkeypatch.setattr(sys, "__stdout__", stdout)
    port = desktop.find_free_port(start=34765, count=64)
    module = types.ModuleType("webview")

    class Browser:
        def __init__(self, url: str) -> None:
            self.url = url

        def evaluate_js(self, script: str) -> str:
            with httpx.Client(timeout=10, follow_redirects=True) as client:
                page = client.get(self.url)
                # A browser then loads the page's stylesheet.
                client.get(f"http://127.0.0.1:{port}/admin-static/admin.css")
            form = 'action="/admin/ui/setup/start"' in page.text
            return json.dumps({"path": page.url.path, "ready": "complete", "form": form})

        def destroy(self) -> None:
            return None

    windows: list[Browser] = []

    def create_window(title: str, url: str, **_: Any) -> Browser:
        windows.append(Browser(url))
        return windows[-1]

    def start(func: Any = None, args: Any = None, **_: Any) -> None:
        func(*args)

    module.create_window = create_window  # type: ignore[attr-defined]
    module.start = start  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "webview", module)
    assert desktop.launch(port=port, webview_check=True) == 0
    assert desktop.port_is_free(port)
    # The server's own trail: link consumed, wizard with the session, its CSS.
    report = json.loads(stdout.text.strip().splitlines()[-1])
    assert report["server_round_trip"] is True, report
    assert [e["status"] for e in report["server"][:3]] == [303, 200, 200]
    assert re.match(rf"http://127\.0\.0\.1:{port}/admin/setup-otp/", windows[0].url)


def test_free_port_helper_is_loopback() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        assert not desktop.port_is_free(s.getsockname()[1])


# ---------------------------------------------------------------------------
# I-28: probe.sh reads the sign-in's Set-Cookie (installed-app CI gate)
# ---------------------------------------------------------------------------


@pytest.mark.skipif(shutil.which("curl") is None, reason="curl not installed")
def test_probe_checks_the_desktop_cookie_against_the_real_launcher(tmp_path: Path) -> None:
    """``probe.sh --desktop`` passes on the headless launcher; plain fails."""
    home = tmp_path / "home"
    port = desktop.find_free_port(start=37765, count=64)
    env = {
        key: value for key, value in os.environ.items() if not key.startswith(("SILENE_", "PYTHON"))
    }
    env.update(
        SILENE_HOME=str(home),
        SILENE_DESKTOP_HEADLESS="1",
        PYTHONPATH=os.pathsep.join([str(ROOT), str(ROOT / "packaging" / "desktop")]),
    )
    process = subprocess.Popen(
        [sys.executable, "-m", "silene", "--port", str(port)],
        cwd=tmp_path,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    probe = str(ROOT / "scripts" / "desktop" / "probe.sh")
    base = f"http://127.0.0.1:{port}"
    key = str(home / "data" / "bootstrap_admin.key")
    try:
        desktop_mode = subprocess.run(
            ["bash", probe, "--desktop", base, key, "90", str(process.pid)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert desktop_mode.returncode == 0, desktop_mode.stdout + desktop_mode.stderr
        assert "not Secure (desktop, loopback)" in desktop_mode.stdout
        server_mode = subprocess.run(
            ["bash", probe, base, key, "30", str(process.pid)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert server_mode.returncode == 1
        assert "not Secure (SEC-14)" in server_mode.stderr
        key_value = Path(key).read_text().strip()
        for output in (desktop_mode, server_mode):
            assert key_value not in output.stdout + output.stderr
    finally:
        process.terminate()
        try:
            process.wait(timeout=30)
        except subprocess.TimeoutExpired:  # pragma: no cover - defensive
            process.kill()
            process.wait()


# ---------------------------------------------------------------------------
# I-28: the install tests (release gates on macos-15 and windows-2025)
# ---------------------------------------------------------------------------

SCRIPTS = ROOT / "scripts" / "desktop"


def test_macos_install_test_checks_the_cookie_and_the_real_window() -> None:
    text = (SCRIPTS / "install-test-macos.sh").read_text(encoding="utf-8")
    probe = text.index('"$here/probe.sh" --desktop "http://127.0.0.1:$port"')
    stop = text.index('echo "== Stop (SIGTERM)"')
    check = text.index('"$binary" --webview-check --port "$port"')
    uninstall = text.index('echo "== Uninstall: the data stay"')
    assert probe < stop < check < uninstall
    block = text[check:uninstall]
    assert 'fail "Silene --webview-check exited with $status' in block
    assert "'\"ok\": true'" in block and "skip" not in block.lower()
    assert "run_bounded 300" in text[stop : check + 80]
    assert "SILENE_DESKTOP_HEADLESS" not in block


def test_windows_install_test_checks_the_cookie_and_the_real_window() -> None:
    text = (SCRIPTS / "install-test-windows.ps1").read_text(encoding="utf-8")
    cookie = text.index("$attributes -contains 'secure'")
    assert "$attributes -notcontains 'httponly'" in text
    assert "$attributes -notcontains 'samesite=strict'" in text
    headless_off = text.index("Remove-Item Env:SILENE_DESKTOP_HEADLESS")
    check = text.index("@('--webview-check', '--port', \"$Port\")")
    uninstall = text.index("Write-Output '== Uninstall (msiexec /x): the data stay'")
    assert cookie < headless_off < check < uninstall
    block = text[check:uninstall]
    assert 'Fail "Silene.exe --webview-check exited with $code' in block
    assert ".ok -ne $true" in block and "skip" not in block.lower()


@pytest.mark.parametrize(
    ("workflow", "job"), [("release.yml", "desktop"), ("desktop-package.yml", "package")]
)
def test_the_webview_check_is_a_gate_on_pinned_runners(workflow: str, job: str) -> None:
    data = yaml.safe_load((ROOT / ".github" / "workflows" / workflow).read_text())
    steps = data["jobs"][job]["steps"]
    runners = {
        leg["platform"]: leg["runner"] for leg in data["jobs"][job]["strategy"]["matrix"]["include"]
    }
    assert runners == {"windows": "windows-2025", "macOS": "macos-15"}
    tests = [s for s in steps if "install-test-" in str(s.get("run", ""))]
    assert len(tests) == 2
    for step in tests:
        assert "continue-on-error" not in step
        assert step["if"] in {"matrix.platform == 'windows'", "matrix.platform == 'macOS'"}


# ---------------------------------------------------------------------------
# Review of L7: headless exit code, --webview-check diagnostics and evidence
# ---------------------------------------------------------------------------


def test_headless_start_failure_is_1_never_uvicorns_3(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """uvicorn.run exits 3 when the start fails: EXIT_NO_DISPLAY's code."""

    class NotStarted:
        def __init__(self, config: Any) -> None:
            self.config = config
            self.started = False

        def run(self) -> None:
            return None  # what uvicorn does when the lifespan refuses

    monkeypatch.setattr(desktop.uvicorn, "Server", NotStarted)
    monkeypatch.setattr(desktop.uvicorn, "run", lambda *a, **k: pytest.fail("uvicorn.run"))
    port = desktop.find_free_port(start=37765, count=32)
    assert desktop.main(["--headless", "--port", str(port)]) == desktop.EXIT_START_REFUSED
    assert "did not start" in capsys.readouterr().err


def test_headless_refused_lifespan_for_real_exits_1(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A real uvicorn.Server whose app refuses its lifespan."""

    async def refusing(scope: Any, receive: Any, send: Any) -> None:
        assert scope["type"] == "lifespan"
        await receive()
        await send({"type": "lifespan.startup.failed", "message": "refused"})

    real = desktop._server_config
    monkeypatch.setattr(desktop, "_server_config", lambda h, p, app=None: real(h, p, refusing))
    port = desktop.find_free_port(start=38765, count=32)
    assert desktop.main(["--headless", "--port", str(port)]) == desktop.EXIT_START_REFUSED
    assert desktop.port_is_free(port)


class _StuckWindow(_Window):
    """evaluate_js as on the macOS runner: pywebview's bridge never ready."""

    def __init__(self, run_js_states: list[dict[str, Any]] | None = None) -> None:
        super().__init__([{}])
        self.run_js_states = run_js_states
        ready = threading.Event()
        loaded = threading.Event()
        loaded.set()
        self.events = types.SimpleNamespace(
            shown=loaded, before_load=loaded, loaded=loaded, _pywebviewready=ready
        )

    def evaluate_js(self, script: str) -> str:
        self.scripts.append(script)
        raise RuntimeError(f"Main window failed to start ({OTP})")

    def __getattr__(self, name: str) -> Any:
        if name == "run_js" and self.run_js_states is not None:
            states = self.run_js_states

            def run_js(script: str) -> str:
                return json.dumps(states.pop(0) if len(states) > 1 else states[0])

            return run_js
        raise AttributeError(name)


def test_webview_check_reports_the_last_evaluate_js_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(desktop, "WEBVIEW_CHECK_TIMEOUT", 1.0)
    window = _StuckWindow()
    code, report, line, server = _check(monkeypatch, _fake_webview(window, []))  # type: ignore[arg-type]
    assert code == 1 and server.stopped and window.destroyed
    assert "within 1 s" in report["reason"]
    assert "RuntimeError: Main window failed to start" in report["reason"]
    assert report["errors"]["evaluate_js"].startswith("evaluate_js: RuntimeError")
    assert report["events"] == {
        "shown": True,
        "before_load": True,
        "loaded": True,
        "pywebview_ready": False,
    }
    assert OTP not in line


def test_webview_check_reads_the_page_without_the_bridge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """evaluate_js fails, run_js (the engine's own evaluation) reads the same page."""
    window = _StuckWindow([{"path": "/admin/ui/setup", "ready": "complete", "form": True}])
    code, report, _line, _server = _check(monkeypatch, _fake_webview(window, []))  # type: ignore[arg-type]
    assert code == 0 and report["ok"] is True and report["form"] is True
    assert "evaluate_js" in report["errors"]


def test_webview_check_reports_a_call_that_blocks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(desktop, "WEBVIEW_CHECK_TIMEOUT", 5.0)
    monkeypatch.setattr(desktop, "WEBVIEW_EVALUATE_TIMEOUT", 0.2)
    release = threading.Event()

    class Blocked(_Window):
        def evaluate_js(self, script: str) -> str:
            release.wait(10)
            return "{}"

    window = Blocked([{}])
    started = time.monotonic()
    try:
        code, report, _line, _ = _check(monkeypatch, _fake_webview(window, []))
    finally:
        release.set()
    assert code == 1 and time.monotonic() - started < 4  # no point waiting further
    assert "evaluate_js did not return within 0 s" in report["reason"]


def test_request_trail_proves_the_cookie_round_trip() -> None:
    import asyncio

    async def app(scope: Any, receive: Any, send: Any) -> None:
        status = 303 if scope["path"].startswith("/admin/setup-otp/") else 200
        await send({"type": "http.response.start", "status": status, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    trail = desktop.RequestTrail(app)

    async def get(path: str, cookie: bool, peer: str = "127.0.0.1") -> None:
        headers = [(b"cookie", b"silene_admin_session=t")] if cookie else []
        scope = {"type": "http", "path": path, "headers": headers, "client": (peer, 1)}

        async def receive() -> dict[str, Any]:
            return {"type": "http.request"}

        async def send(_message: Any) -> None:
            return None

        await trail(scope, receive, send)

    asyncio.run(get("/v1/livez", False))
    asyncio.run(get(f"/admin/setup-otp/{OTP}", False))
    assert not trail.round_trip()
    asyncio.run(get("/admin/ui/setup", False))  # no session: proves nothing
    asyncio.run(get("/admin-static/admin.css", False))
    assert not trail.round_trip()
    asyncio.run(get("/admin/ui/setup", True))
    asyncio.run(get("/admin-static/admin.css", True))
    assert trail.round_trip()
    assert all(e["path"] != "/v1/livez" for e in trail.entries)  # only the watched paths
    assert OTP not in json.dumps(trail.entries)
