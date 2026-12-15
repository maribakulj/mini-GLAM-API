"""Lot L6-g, decision I-38: erasing a workstation's data, from the desktop launcher only.

* :func:`app.maintenance.erasure.check_erasable` accepts the desktop data
  directory holding a Silene layout and nothing else; it refuses another
  directory, a link (the directory itself or anything in it), a foreign
  layout, files Silene did not write, a special file;
* :func:`~app.maintenance.erasure.erase` never reaches outside the
  directory, even when a link appears after the check;
* the request is refused outside the launcher, without the typed word,
  and on a ``SILENE_HOME`` that is not the desktop directory;
* the real launcher, ``--headless``, erases on request: directory gone,
  process ended (exit 0), the result printed; with a link inside, it
  refuses and keeps serving, nothing deleted.
"""

from __future__ import annotations

import http.client
import json
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from app.errors import AppError
from app.maintenance import erasure
from tests._uvicorn import ROOT, free_port


def _layout(home: Path) -> Path:
    """What a desktop installation leaves: configuration, state, logs, a backup."""
    (home / "config" / "revisions" / "1").mkdir(parents=True)
    (home / "config" / "revisions" / "1" / "silene.yaml").write_text("publication: {}\n")
    (home / "config" / "active.json").write_text("{}")
    (home / "data").mkdir()
    (home / erasure.STATE_DB).write_bytes(b"SQLite format 3\x00")
    (home / "data" / "bootstrap_admin.key").write_text("secret")
    (home / "logs").mkdir()
    (home / "logs" / "launcher.log").write_text("log\n")
    (home / "backups").mkdir()
    (home / "backups" / "manual-x.silene-backup").write_bytes(b"PK")
    return home


@pytest.fixture()
def home(tmp_path: Path) -> Path:
    return _layout(tmp_path / "silene")


@pytest.fixture()
def outside(tmp_path: Path) -> Path:
    """A directory of the user's that must never be touched."""
    target = tmp_path / "documents"
    target.mkdir()
    (target / "thesis.txt").write_text("five years of work")
    return target


def _reason(exc: pytest.ExceptionInfo[AppError]) -> Any:
    assert exc.value.code == "erase_refused" and exc.value.status_code == 409
    return exc.value.details["reason"]


def test_a_silene_layout_in_the_desktop_directory_is_erasable(home: Path) -> None:
    assert erasure.check_erasable(home, expected=home) == home
    report = erasure.erase(home, expected=home)
    assert report.erased and report.error is None
    assert report.files == 6 and report.directories == 7
    assert not home.exists()


def test_another_directory_is_refused(home: Path, tmp_path: Path) -> None:
    with pytest.raises(AppError) as refused:
        erasure.erase(home, expected=tmp_path / "elsewhere")
    assert _reason(refused) == "not_desktop_home"
    assert (home / erasure.STATE_DB).exists()


def test_the_directory_as_a_link_is_refused(home: Path, tmp_path: Path) -> None:
    link = tmp_path / "linked"
    link.symlink_to(home, target_is_directory=True)
    with pytest.raises(AppError) as refused:
        erasure.erase(link, expected=link)
    assert _reason(refused) == "symlink"
    assert (home / erasure.STATE_DB).exists()


@pytest.mark.parametrize("where", ["data/documents", "logs/old", "backups/archive.silene-backup"])
def test_a_link_inside_is_refused_and_nothing_is_deleted(
    home: Path, outside: Path, where: str
) -> None:
    (home / where).symlink_to(outside, target_is_directory=True)
    with pytest.raises(AppError) as refused:
        erasure.erase(home, expected=home)
    assert _reason(refused) == "symlink"
    assert refused.value.details["path"] == where
    assert (outside / "thesis.txt").read_text() == "five years of work"
    assert (home / erasure.STATE_DB).exists()


def test_a_link_that_appears_after_the_check_is_never_followed(
    home: Path, outside: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (home / "data" / "documents").symlink_to(outside, target_is_directory=True)
    (home / "data" / "notes.txt").symlink_to(outside / "thesis.txt")
    monkeypatch.setattr(erasure, "check_erasable", lambda path, expected=None: path)
    report = erasure.erase(home, expected=home)
    assert not report.erased and "not a" in str(report.error)
    assert (outside / "thesis.txt").read_text() == "five years of work"


def test_files_silene_did_not_write_are_refused(home: Path) -> None:
    (home / "Photos").mkdir()
    with pytest.raises(AppError) as refused:
        erasure.erase(home, expected=home)
    assert _reason(refused) == "foreign_layout"
    assert refused.value.details["entries"] == ["Photos"]
    assert (home / "Photos").is_dir()


@pytest.mark.parametrize("missing", ["config", "data/silene_state.sqlite3"])
def test_a_directory_without_a_silene_layout_is_refused(home: Path, missing: str) -> None:
    import shutil

    target = home / missing
    if target.is_dir():
        shutil.rmtree(target)
    else:
        target.unlink()
    with pytest.raises(AppError) as refused:
        erasure.erase(home, expected=home)
    assert _reason(refused) == "foreign_layout"
    assert (home / "logs" / "launcher.log").exists()


def test_os_leftovers_are_erased_with_the_rest(home: Path) -> None:
    (home / ".DS_Store").write_bytes(b"\x00")
    assert erasure.erase(home, expected=home).erased


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no named pipes here")
def test_a_special_file_is_refused(home: Path) -> None:
    os.mkfifo(home / "data" / "pipe")
    with pytest.raises(AppError) as refused:
        erasure.erase(home, expected=home)
    assert _reason(refused) == "special_file"


def test_a_missing_directory_is_refused(tmp_path: Path) -> None:
    with pytest.raises(AppError) as refused:
        erasure.check_erasable(tmp_path / "nothing", expected=tmp_path / "nothing")
    assert _reason(refused) == "missing"


# ---------------------------------------------------------------------------
# The request: launcher only, typed word, the desktop directory
# ---------------------------------------------------------------------------


@pytest.fixture()
def launcher(home: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[list[int]]:
    """This process as the launcher's: the flag (I-28), a stopper, the desktop directory."""
    from app.dependencies import container
    from app.maintenance.restart import control

    stopped: list[int] = []
    monkeypatch.setenv("SILENE_HOME", str(home))
    monkeypatch.setattr("app.runtime_paths.desktop_home_dir", lambda: home)
    container.mark_desktop_launcher("127.0.0.1")
    control.register(lambda: stopped.append(1), desktop=True)
    yield stopped
    control.unregister()
    erasure.control.consume()


def test_outside_the_launcher_nothing_is_offered(home: Path) -> None:
    assert erasure.state() == {"available": False, "reason": "not_desktop"}
    with pytest.raises(AppError) as refused:
        erasure.request("ERASE")
    assert refused.value.code == "erase_unavailable"


def test_the_launcher_needs_the_typed_word(launcher: list[int], home: Path) -> None:
    assert erasure.state()["available"] is True
    for word in ("", "erase", "yes", "EFFACE"):
        with pytest.raises(AppError) as refused:
            erasure.request(word)
        assert refused.value.code == "erase_not_confirmed"
    assert not erasure.control.requested and not launcher
    stop = erasure.request("EFFACER")
    assert erasure.control.requested and not launcher  # stopped once answered
    stop()
    assert launcher == [1] and erasure.control.consume() == home


def test_the_launcher_refuses_another_home(
    launcher: list[int], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = _layout(tmp_path / "custom-home")
    monkeypatch.setenv("SILENE_HOME", str(other))
    state = erasure.state()
    assert state["available"] is False and state["reason"] == "not_desktop_home"
    with pytest.raises(AppError) as refused:
        erasure.request("ERASE")
    assert _reason(refused) == "not_desktop_home"
    assert not erasure.control.requested


def test_the_page_offers_the_typed_word_in_the_launcher(
    launcher: list[int], client: Any, admin_ui_session: str
) -> None:
    page = client.get("/admin/ui/retire?lang=fr").text
    assert 'action="/admin/ui/retire/erase"' in page and "EFFACER" in page
    wrong = client.post(
        "/admin/ui/retire/erase", data={"csrf_token": admin_ui_session, "confirmation": "oui"}
    )
    assert wrong.status_code == 400 and not erasure.control.requested
    asked = client.post(
        "/admin/ui/retire/erase", data={"csrf_token": admin_ui_session, "confirmation": "EFFACER"}
    )
    assert asked.status_code == 202 and 'id="retire-erasing"' in asked.text
    assert launcher == [1] and erasure.control.requested


# ---------------------------------------------------------------------------
# The real launcher, headless (I-38: "effacement réel par le lanceur --headless")
# ---------------------------------------------------------------------------

ADMIN_KEY = "erasure-test-admin-key-0123456789"


def _launcher_env(tmp_path: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("SILENE_")}
    env.update(
        HOME=str(tmp_path / "user"),
        XDG_DATA_HOME=str(tmp_path / "xdg"),
        SILENE_BOOTSTRAP_ADMIN_KEY=ADMIN_KEY,
        NO_PROXY="127.0.0.1,localhost",
        no_proxy="127.0.0.1,localhost",
    )
    return env


def _request(port: int, method: str, path: str, body: Any = None) -> tuple[int, Any]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        conn.request(
            method,
            path,
            body=json.dumps(body) if body is not None else None,
            headers={"x-api-key": ADMIN_KEY, "content-type": "application/json"},
        )
        response = conn.getresponse()
        text = response.read().decode("utf-8", "replace")
    finally:
        conn.close()
    try:
        return response.status, json.loads(text)
    except ValueError:
        return response.status, text


def _start(tmp_path: Path) -> tuple[subprocess.Popen[str], int, Path]:
    port = free_port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "app.desktop", "--headless", "--port", str(port)],
        cwd=ROOT,
        env=_launcher_env(tmp_path),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    home = tmp_path / "xdg" / "silene"
    deadline = time.monotonic() + 60
    while True:
        if proc.poll() is not None:
            raise AssertionError(proc.communicate()[0])
        try:
            if _request(port, "GET", "/v1/livez")[0] == 200:
                return proc, port, home
        except OSError:
            pass
        if time.monotonic() > deadline:
            proc.kill()
            raise AssertionError("the launcher did not start")
        time.sleep(0.2)


linux_only = pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="the desktop directory is read from XDG here"
)


@linux_only
def test_the_headless_launcher_erases_its_directory_and_exits(tmp_path: Path) -> None:
    proc, port, home = _start(tmp_path)
    try:
        assert (home / erasure.STATE_DB).is_file()
        state = _request(port, "GET", "/admin/v1/retirement")[1]
        assert state["installation"] == "desktop" and state["erase"]["available"] is True
        assert state["data_directory"] == str(home.resolve())
        status, body = _request(port, "POST", "/admin/v1/retirement/erase", {"confirm": "no"})
        assert status == 400 and body["error"]["code"] == "erase_not_confirmed"
        status, body = _request(port, "POST", "/admin/v1/retirement/erase", {"confirm": "ERASE"})
        assert status == 202, body
        output, _ = proc.communicate(timeout=60)
    finally:
        if proc.poll() is None:
            proc.kill()
    assert proc.returncode == 0, output
    assert "Silene erased its data" in output
    assert not home.exists()
    assert (tmp_path / "xdg").is_dir()  # its parent, the user's, stays


@linux_only
def test_the_headless_launcher_refuses_a_directory_with_a_link(tmp_path: Path) -> None:
    proc, port, home = _start(tmp_path)
    documents = tmp_path / "documents"
    documents.mkdir()
    (documents / "thesis.txt").write_text("five years of work")
    try:
        (home / "logs" / "documents").symlink_to(documents, target_is_directory=True)
        status, body = _request(port, "POST", "/admin/v1/retirement/erase", {"confirm": "ERASE"})
        assert status == 409 and body["error"]["code"] == "erase_refused", body
        assert body["error"]["details"]["reason"] == "symlink"
        assert _request(port, "GET", "/v1/livez")[0] == 200  # still serving
    finally:
        proc.terminate()
        proc.communicate(timeout=60)
    assert (documents / "thesis.txt").read_text() == "five years of work"
    assert (home / erasure.STATE_DB).is_file()


# ---------------------------------------------------------------------------
# The desktop install tests (desktop-package.yml, release gate): the
# uninstall keeps the data; the erasure is done from Silene, then the
# second uninstall leaves nothing.
# ---------------------------------------------------------------------------

DESKTOP_SCRIPTS = ROOT / "scripts" / "desktop"


@pytest.mark.parametrize(
    ("name", "steps"),
    [
        (
            "install-test-windows.ps1",
            (
                "Write-Output '== Uninstall (msiexec /x): the data stay'",
                "'the uninstall removed the user data'",
                "Install-Msi 'msiexec-reinstall.log'",
                "Request-Erase 'DELETE'",
                "Request-Erase 'ERASE'",
                "is still there after the erasure",
                "Uninstall-Msi 'msiexec-uninstall-2.log'",
            ),
        ),
        (
            "install-test-macos.sh",
            (
                'echo "== Uninstall: the data stay"',
                '"uninstall removed the user data"',
                "install_pkg installer-2.log",
                "erase_request DELETE",
                "erase_request ERASE",
                "is still there after the erasure",
                'echo "== Uninstall again: nothing left"',
            ),
        ),
    ],
)
def test_the_desktop_install_tests_erase_from_silene(name: str, steps: tuple[str, ...]) -> None:
    text = (DESKTOP_SCRIPTS / name).read_text(encoding="utf-8")
    positions = [text.index(step) for step in steps]
    assert positions == sorted(positions), name
    assert "/admin/v1/retirement/erase" in text
    # The key goes through a header file, never a command line or the logs.
    assert '"@$header"' in text and "x-api-key: " in text
    assert 'rm -f "$header"' in text or "Remove-Item -Force $header" in text
