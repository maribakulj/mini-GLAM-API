"""Run the application in a real ``uvicorn`` subprocess (phase 2, R2.18).

``TestClient`` hands Starlette an already-decoded ASGI scope: it never
exercises how a real server parses, decodes and routes the request line.
Identifiers with ``/``, ``%``, spaces, Unicode or ``..`` are exactly where
that matters, so these helpers start the app as operators run it and talk
to it with raw HTTP (``http.client``, no client-side normalisation).
"""

from __future__ import annotations

import http.client
import json
import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from app.config.models import AppConfig
from tests._config import write_active_config

ROOT = Path(__file__).resolve().parents[1]
# The bootstrap admin key of every server started here.
UVICORN_ADMIN_KEY = "uvicorn-test-admin-key-abcdefgh"
# Paths a test may have pointed elsewhere: the server keeps its state in
# its own home.
_HOME_PATH_VARS = ("SILENE_STATE_DB_PATH", "SILENE_MIRROR_DB_PATH", "SILENE_CONFIG_SEED")


# Loaded by the server's interpreter at start (``sitecustomize``): the
# names of the test resolve to the addresses given, every other name as usual.
_RESOLVER = """import socket

_NAMES = {names!r}
_system = socket.getaddrinfo


def _getaddrinfo(host, *args, **kwargs):
    name = host.decode() if isinstance(host, bytes) else host
    return _system(_NAMES.get(name, host), *args, **kwargs)


socket.getaddrinfo = _getaddrinfo
"""


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def raw_get(port: int, raw_path: str) -> tuple[int, Any]:
    """GET ``raw_path`` byte-for-byte as given; JSON body (or text)."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.putrequest("GET", raw_path, skip_accept_encoding=True)
        conn.endheaders()
        response = conn.getresponse()
        body = response.read().decode("utf-8", "replace")
    finally:
        conn.close()
    try:
        return response.status, json.loads(body)
    except ValueError:
        return response.status, body


@contextmanager
def running_app(
    config: AppConfig | None, home: Path, *, names: dict[str, str] | None = None
) -> Iterator[int]:
    """Start ``uvicorn app.main:app`` on ``config``; yield its port.

    ``None`` serves the configuration ``home`` already holds (a restart).
    ``names`` maps host names to the address the server's resolver gives
    them (``socket.getaddrinfo``, through a ``sitecustomize`` of the test):
    a qualified name leading to loopback, as an intranet's DNS would.
    """
    home.mkdir(parents=True, exist_ok=True)
    if config is not None:
        # The active revision is the configuration (decision I-31).
        write_active_config(home, config)
    port = free_port()
    env = {
        **{k: v for k, v in os.environ.items() if k not in _HOME_PATH_VARS},
        "SILENE_HOME": str(home),
        "SILENE_ENV": "development",
        "SILENE_BOOTSTRAP_ADMIN_KEY": UVICORN_ADMIN_KEY,
        "NO_PROXY": "127.0.0.1,localhost",
        "no_proxy": "127.0.0.1,localhost",
    }
    if names:
        site = home / "sitecustomize"
        site.mkdir(exist_ok=True)
        (site / "sitecustomize.py").write_text(_RESOLVER.format(names=names), encoding="utf-8")
        env["PYTHONPATH"] = os.pathsep.join(p for p in (str(site), env.get("PYTHONPATH")) if p)
    log = (home / "uvicorn.log").open("wb")
    proc = subprocess.Popen(
        # ``--no-proxy-headers`` as ``silene run`` (``proxy_headers=False``):
        # uvicorn would otherwise apply X-Forwarded-For from the loopback
        # itself, before ``network.trusted_proxies`` decides (decision I-61).
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--port",
            str(port),
            "--no-access-log",
            "--no-proxy-headers",
        ],
        cwd=ROOT,
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    try:
        deadline = time.monotonic() + 30
        while True:
            if proc.poll() is not None:
                raise RuntimeError((home / "uvicorn.log").read_text(errors="replace")[-3000:])
            try:
                if raw_get(port, "/v1/livez")[0] == 200:
                    break
            except OSError:
                pass
            if time.monotonic() > deadline:
                raise RuntimeError("uvicorn did not start in 30 s")
            time.sleep(0.1)
        yield port
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:  # pragma: no cover
            proc.kill()
        log.close()
