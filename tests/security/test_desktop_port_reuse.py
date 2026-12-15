"""A desktop port left in TIME_WAIT is free for the launcher.

The launcher refused ``--port`` while a previous connection on it sat in
TIME_WAIT (macOS install test, L6-g erase step: the app relaunched on
the port it had just closed). Uvicorn binds with ``SO_REUSEADDR`` and
would have served; the launcher's own check did not set it, so a quick
relaunch of the desktop app failed with ``desktop_port_busy``. A port
another process listens on stays busy.
"""

from __future__ import annotations

import socket
import sys

import pytest

from app import desktop


def _leave_time_wait() -> int:
    """Close the accepting side first so the listening port enters TIME_WAIT."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    # Like the uvicorn listener of the previous run (Linux keeps the
    # option on the TIME_WAIT socket and checks it on both sides).
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = int(server.getsockname()[1])
    client = socket.create_connection(("127.0.0.1", port))
    conn, _ = server.accept()
    conn.close()  # active close on the server side: TIME_WAIT on (127.0.0.1, port)
    client.recv(1)
    client.close()
    server.close()
    return port


@pytest.mark.skipif(sys.platform.startswith("win"), reason="TIME_WAIT reuse is a POSIX rule")
def test_a_port_in_time_wait_is_free() -> None:
    port = _leave_time_wait()
    assert desktop.port_is_free(port)


def test_a_listening_port_stays_busy() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as other:
        other.bind(("127.0.0.1", 0))
        other.listen(1)
        assert not desktop.port_is_free(int(other.getsockname()[1]))
