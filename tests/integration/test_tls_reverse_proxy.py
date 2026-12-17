"""TLS for real, behind the nginx configuration Silene generates (L8-n, I-59, TST-20).

A throwaway CA signs a certificate for ``silene.test``; the nginx
configuration of ``app.network.snippets.nginx`` serves it in front of a
real ``uvicorn app.main:app`` published in mirror mode, with
``network.public_base_url`` ``https://silene.test:<port>`` and
``network.trusted_proxies`` ``127.0.0.1``. The client connects to
127.0.0.1 with the SNI ``silene.test`` and verifies the certificate
against the CA. Proven over that chain:

* the absolute links (OAI-PMH ``baseURL`` and ``request``) and a
  ``Location`` carry ``https://silene.test:<port>``;
* HSTS over HTTPS only (I-18): neither on nginx's plain-HTTP redirect
  nor on the loopback;
* the console stays off the public address (nginx answers 404), and the
  session cookie issued on the loopback (the SSH tunnel) is ``Secure``,
  ``HttpOnly`` and ``SameSite``;
* an unknown ``Host`` is refused through the proxy; ``X-Forwarded-*``
  sent by the client are not believed (nginx replaces them, Silene reads
  them only from the trusted hop);
* ``/v1/readyz`` 200 while published, 503 while suspended;
* a client without the CA fails the handshake: TLS is really verified.

The generated configuration is used as given except four things an
unprivileged test cannot keep, each checked present before it is
replaced: the two ``ssl_certificate*`` paths, and the ports 443 and 80
(bound on the loopback, on free high ports).

Needs ``nginx`` and ``openssl``: skipped without them, failed when
``SILENE_TEST_TLS_PROXY=required`` (the CI ``tls-proxy`` job), like the
browser suite (``SILENE_TEST_BROWSER``).
"""

from __future__ import annotations

import os
import shutil
import socket
import sqlite3
import ssl
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.config.models import AppConfig
from app.connectors.contracts import ChangeBatch, Generation
from app.network import snippets
from app.runtime_paths import DEFAULT_MIRROR_DB_RELATIVE, DEFAULT_STATE_DB_RELATIVE
from app.storage.sqlite_store import SQLiteStore
from app.store.mirror import MirrorStore
from app.store.writer import MirrorWriter
from app.sync.projection import canonical, fingerprint, projection_spec
from app.sync.task import index_spec
from tests._config import write_active_config
from tests._uvicorn import UVICORN_ADMIN_KEY, free_port, running_app

REQUIRED_ENV = "SILENE_TEST_TLS_PROXY"
HOST = "silene.test"
RECORD = "FRAD075_3Fi_12"
FORGED_CLIENT = "203.0.113.9"


def _unavailable(reason: str) -> None:
    if os.environ.get(REQUIRED_ENV) == "required":
        pytest.fail(f"{REQUIRED_ENV}=required but {reason}", pytrace=False)
    pytest.skip(reason)


def _tool(name: str) -> str:
    found = shutil.which(name) or (
        f"/usr/sbin/{name}" if os.access(f"/usr/sbin/{name}", os.X_OK) else None
    )
    if found is None:
        _unavailable(f"{name} is not installed")
    assert found is not None
    return found


# -- A throwaway CA and the certificate of silene.test ----------------------


@dataclass(frozen=True)
class Pki:
    ca: Path
    cert: Path
    key: Path


def _pki(openssl: str, folder: Path) -> Pki:
    folder.mkdir()
    ca, ca_key = folder / "ca.pem", folder / "ca.key"
    cert, key, csr = folder / "site.pem", folder / "site.key", folder / "site.csr"
    ext = folder / "site.ext"
    ext.write_text(
        f"subjectAltName=DNS:{HOST}\n"
        "basicConstraints=critical,CA:FALSE\n"
        "keyUsage=critical,digitalSignature,keyEncipherment\n"
        "extendedKeyUsage=serverAuth\n"
        "subjectKeyIdentifier=hash\n"
        "authorityKeyIdentifier=keyid,issuer\n"
    )

    def run(*args: str) -> None:
        subprocess.run([openssl, *args], check=True, capture_output=True)

    run(
        "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
        "-subj", "/CN=Silene throwaway test CA",
        "-addext", "basicConstraints=critical,CA:TRUE",
        "-addext", "keyUsage=critical,keyCertSign,cRLSign",
        "-keyout", str(ca_key), "-out", str(ca),
    )  # fmt: skip
    run(
        "req", "-newkey", "rsa:2048", "-nodes",
        "-subj", f"/CN={HOST}", "-keyout", str(key), "-out", str(csr),
    )  # fmt: skip
    run(
        "x509", "-req", "-in", str(csr), "-CA", str(ca), "-CAkey", str(ca_key),
        "-CAcreateserial", "-days", "2", "-extfile", str(ext), "-out", str(cert),
    )  # fmt: skip
    return Pki(ca=ca, cert=cert, key=key)


# -- Silene, published in mirror mode behind the declared address ----------


def _config(tls_port: int) -> AppConfig:
    return AppConfig.model_validate(
        {
            "backend": {"type": "mirror"},
            "network": {
                "public_base_url": f"https://{HOST}:{tls_port}",
                "trusted_proxies": ["127.0.0.1"],
            },
            "publication": {
                "status": "public",
                "anonymous_capabilities": ["search", "oai"],
                "scope": {
                    "collections": [{"id": "main", "label": "Main", "published": True}],
                    "visibility": {
                        "strategy": "verified_public_surface",
                        "evidence": "TLS proxy test record, public by construction",
                    },
                },
            },
            "oai": {
                "enabled": True,
                "repository_name": "Archives de test",
                "repository_identifier": "archives.example.org",
                "admin_email": "oai@example.org",
            },
        }
    )


def _populate(home: Path, config: AppConfig) -> None:
    """The configuration and one served record (as the L6-g retirement test does)."""
    write_active_config(home, config)
    state = SQLiteStore(home / DEFAULT_STATE_DB_RELATIVE)
    state.initialize()
    source = f"source-{state.add_import_source(label='file', kind='csv_file').id}"
    state.close()
    mirror = MirrorStore(home / DEFAULT_MIRROR_DB_RELATIVE)
    number = mirror.begin_generation(
        source,
        policy_revision=1,
        fingerprint=fingerprint(config),
        projection=canonical(projection_spec(config)),
        visibility_checked_at=None,
    )
    mirror.sync_serving(True, ["main"])
    writer = MirrorWriter(mirror, index_spec(config))
    record = {"id": RECORD, "type": "photograph", "title": "Carte du Pont Neuf"}
    docs = [{"source_record_id": "1", "collections": ["main"], "record": record}]
    generation = Generation(source, number)
    writer.apply(generation, ChangeBatch(upserts=tuple(docs)))
    writer.activate(generation)
    mirror.close()


# -- nginx, from the generated configuration -------------------------------


def _ipv6_loopback() -> bool:
    try:
        with socket.socket(socket.AF_INET6) as sock:
            sock.bind(("::1", 0))
    except OSError:
        return False
    return True


def _replace(text: str, old: str, new: str) -> str:
    """Replace ``old``, which the generated configuration must hold."""
    assert old in text, f"the generated nginx configuration no longer holds {old!r}"
    return text.replace(old, new)


def site_configuration(base_url: str, upstream: str, pki: Pki, tls: int, plain: int) -> str:
    """``snippets.nginx`` with only the certificate paths and the ports changed."""
    text = snippets.nginx(base_url, upstream)
    text = _replace(text, f"/etc/ssl/certs/{HOST}.pem", str(pki.cert))
    text = _replace(text, f"/etc/ssl/private/{HOST}.key", str(pki.key))
    v6 = _ipv6_loopback()
    text = _replace(
        text,
        "listen [::]:443 ssl;",
        f"listen [::1]:{tls} ssl;" if v6 else "# no IPv6 loopback here",
    )
    text = _replace(text, "listen 443 ssl;", f"listen 127.0.0.1:{tls} ssl;")
    text = _replace(
        text, "listen [::]:80;", f"listen [::1]:{plain};" if v6 else "# no IPv6 loopback here"
    )
    return _replace(text, "listen 80;", f"listen 127.0.0.1:{plain};")


@contextmanager
def running_nginx(nginx: str, folder: Path, site: str, ports: tuple[int, int]) -> Iterator[None]:
    """An unprivileged nginx (``-p``, ``-c``) serving ``site``."""
    folder.mkdir()
    (folder / "silene.conf").write_text(site)
    temp = "".join(
        f"    {kind}_temp_path {folder / kind};\n"
        for kind in ("client_body", "proxy", "fastcgi", "uwsgi", "scgi")
    )
    (folder / "nginx.conf").write_text(
        "worker_processes 1;\n"
        "daemon off;\n"
        f"pid {folder / 'nginx.pid'};\n"
        f"error_log {folder / 'error.log'} info;\n"
        "events { worker_connections 64; }\n"
        "http {\n"
        "    access_log off;\n"
        f"{temp}"
        f"    include {folder / 'silene.conf'};\n"
        "}\n"
    )
    log = (folder / "stdout.log").open("wb")
    command = [nginx, "-p", str(folder), "-c", str(folder / "nginx.conf")]
    test = subprocess.run([*command, "-t"], capture_output=True, text=True)
    assert test.returncode == 0, test.stderr
    proc = subprocess.Popen([*command, "-e", str(folder / "error.log")], stdout=log, stderr=log)
    try:
        deadline = time.monotonic() + 15
        while not all(_listening(port) for port in ports):
            if proc.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError((folder / "error.log").read_text(errors="replace")[-3000:])
            time.sleep(0.05)
        yield
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:  # pragma: no cover
            proc.kill()
        log.close()


def _listening(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
            return True
    except OSError:
        return False


# -- The deployment, once for the module -----------------------------------


@dataclass(frozen=True)
class Deployment:
    pki: Pki
    tls: int
    plain: int
    silene: int
    home: Path

    @property
    def public(self) -> str:
        return f"https://{HOST}:{self.tls}"


@pytest.fixture(scope="module")
def deployment(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Deployment]:
    nginx, openssl = _tool("nginx"), _tool("openssl")
    root = tmp_path_factory.mktemp("tls-proxy")
    pki = _pki(openssl, root / "pki")
    tls, plain = free_port(), free_port()
    config = _config(tls)
    home = root / "silene-home"
    home.mkdir()
    _populate(home, config)
    with running_app(None, home) as silene:
        assert config.network.public_base_url is not None
        site = site_configuration(
            config.network.public_base_url, f"127.0.0.1:{silene}", pki, tls, plain
        )
        with running_nginx(nginx, root / "nginx", site, (tls, plain)):
            yield Deployment(pki=pki, tls=tls, plain=plain, silene=silene, home=home)


def _verified(pki: Pki) -> ssl.SSLContext:
    return ssl.create_default_context(cafile=str(pki.ca))


def _through_proxy(
    d: Deployment,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    data: dict[str, str] | None = None,
) -> httpx.Response:
    """A request to nginx on 127.0.0.1, as a browser of silene.test makes it."""
    with httpx.Client(verify=_verified(d.pki), trust_env=False, timeout=10) as client:
        return client.request(
            method,
            f"https://127.0.0.1:{d.tls}{path}",
            headers={"Host": f"{HOST}:{d.tls}", **(headers or {})},
            data=data,
            extensions={"sni_hostname": HOST},
        )


def _loopback(
    d: Deployment, method: str, path: str, *, headers: dict[str, str] | None = None, **kw: Any
) -> httpx.Response:
    """A request to Silene itself on the loopback (the SSH tunnel to the console)."""
    with httpx.Client(trust_env=False, timeout=10) as client:
        return client.request(
            method, f"http://127.0.0.1:{d.silene}{path}", headers=headers or {}, **kw
        )


# -- What is proven --------------------------------------------------------


def test_the_generated_configuration_serves_https_with_the_throwaway_ca(
    deployment: Deployment,
) -> None:
    response = _through_proxy(deployment, "GET", "/v1/livez")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.extensions["http_version"] in {b"HTTP/1.1", b"HTTP/2"}


def test_links_and_location_carry_the_public_https_address(deployment: Deployment) -> None:
    public = deployment.public
    identify = _through_proxy(deployment, "GET", "/v1/oai?verb=Identify")
    assert identify.status_code == 200
    assert f"<baseURL>{public}/v1/oai</baseURL>" in identify.text
    assert f">{public}/v1/oai</request>" in identify.text
    # No other origin anywhere in the answer: not the loopback, not plain http.
    assert "127.0.0.1" not in identify.text
    assert f"http://{HOST}" not in identify.text

    moved = _through_proxy(deployment, "GET", "/v1/search/?q=carte")
    assert moved.status_code in {301, 302, 307, 308}
    assert moved.headers["location"].startswith(f"{public}/v1/search"), moved.headers
    # A client that leaves the port out of its Host (F7): the slash redirect
    # still names the declared port.
    bare = _through_proxy(deployment, "GET", "/v1/search/?q=carte", headers={"Host": HOST})
    assert bare.headers["location"] == f"{public}/v1/search?q=carte", bare.headers

    search = _through_proxy(deployment, "GET", "/v1/search?q=carte")
    assert search.status_code == 200
    assert [hit["id"] for hit in search.json()["results"]] == [RECORD]


def test_hsts_over_https_only(deployment: Deployment) -> None:
    secure = _through_proxy(deployment, "GET", "/v1/livez")
    assert secure.headers["strict-transport-security"].startswith("max-age=")
    # The client says the request was plain HTTP: nginx replaces it.
    forged = _through_proxy(deployment, "GET", "/v1/livez", headers={"X-Forwarded-Proto": "http"})
    assert "strict-transport-security" in forged.headers

    # nginx's port 80 sends to HTTPS, without HSTS (RFC 6797 §7.2).
    with httpx.Client(trust_env=False, timeout=10) as client:
        plain = client.get(f"http://127.0.0.1:{deployment.plain}/v1/livez", headers={"Host": HOST})
    assert plain.status_code == 301
    # Made exact by finding F7 of the second L8 review: the declared origin,
    # port included, and not the name the client sent.
    assert plain.headers["location"] == f"{deployment.public}/v1/livez"
    assert "strict-transport-security" not in plain.headers
    # Silene on the loopback, plain HTTP: no HSTS either.
    direct = _loopback(deployment, "GET", "/v1/livez")
    assert direct.status_code == 200
    assert "strict-transport-security" not in direct.headers


def test_the_console_stays_off_the_public_address(deployment: Deployment) -> None:
    for method, path in (
        ("GET", "/admin/ui"),
        ("POST", "/admin/login"),
        ("GET", "/admin/v1/status"),
    ):
        answer = _through_proxy(deployment, method, path, headers={"x-api-key": UVICORN_ADMIN_KEY})
        assert answer.status_code == 404, (method, path)
        assert "silene_admin_session" not in answer.headers.get("set-cookie", "")


def test_the_session_cookie_is_secure_httponly_and_samesite(deployment: Deployment) -> None:
    # The console is reached through an SSH tunnel to the loopback.
    login = _loopback(deployment, "POST", "/admin/login", data={"api_key": UVICORN_ADMIN_KEY})
    assert login.status_code == 303, login.text[:300]
    cookie = next(
        line
        for line in login.headers.get_list("set-cookie")
        if line.startswith("silene_admin_session=")
    )
    attributes = {part.strip().split("=", 1)[0].lower() for part in cookie.split(";")[1:]}
    assert {"secure", "httponly", "samesite"} <= attributes, cookie
    assert "samesite=none" not in cookie.lower()


def test_an_unknown_host_is_refused_through_the_proxy(deployment: Deployment) -> None:
    refused = _through_proxy(
        deployment, "GET", "/v1/search?q=carte", headers={"Host": "attacker.example"}
    )
    assert refused.status_code == 400
    assert refused.json()["error"]["code"] == "invalid_host"
    assert "attacker.example" not in refused.text


def test_forwarded_headers_from_the_client_are_not_believed(deployment: Deployment) -> None:
    forged = _through_proxy(
        deployment,
        "GET",
        "/v1/oai?verb=Identify",
        headers={
            "X-Forwarded-For": FORGED_CLIENT,
            "X-Forwarded-Proto": "http",
            "X-Forwarded-Host": "attacker.example",
            "Forwarded": f"for={FORGED_CLIENT};proto=http;host=attacker.example",
        },
    )
    assert forged.status_code == 200
    assert f"<baseURL>{deployment.public}/v1/oai</baseURL>" in forged.text
    assert "attacker.example" not in forged.text
    request_id = forged.headers["x-request-id"]
    # Silene recorded the client the trusted hop saw (nginx: the loopback).
    database = deployment.home / DEFAULT_STATE_DB_RELATIVE
    deadline = time.monotonic() + 5
    rows: list[tuple[str]] = []
    while not rows and time.monotonic() < deadline:
        with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as conn:
            rows = conn.execute(
                "SELECT subject FROM usage_events WHERE request_id = ?", (request_id,)
            ).fetchall()
        time.sleep(0.05)
    assert rows == [("127.0.0.1",)]


def test_readiness_through_the_proxy_follows_the_publication(deployment: Deployment) -> None:
    admin = {"x-api-key": UVICORN_ADMIN_KEY}
    assert _through_proxy(deployment, "GET", "/v1/readyz").status_code == 200
    assert _loopback(deployment, "POST", "/admin/v1/publication/suspend", headers=admin).is_success
    try:
        suspended = _through_proxy(deployment, "GET", "/v1/readyz")
        assert suspended.status_code == 503
        assert "strict-transport-security" in suspended.headers
    finally:
        resumed = _loopback(deployment, "POST", "/admin/v1/publication/resume", headers=admin)
        assert resumed.is_success, resumed.text
    assert _through_proxy(deployment, "GET", "/v1/readyz").status_code == 200


def test_a_client_without_the_ca_fails_the_handshake(deployment: Deployment) -> None:
    # The system's trust store only: the throwaway CA is not in it.
    with httpx.Client(verify=ssl.create_default_context(), trust_env=False, timeout=10) as client:
        with pytest.raises(httpx.ConnectError, match="CERTIFICATE_VERIFY_FAILED"):
            client.get(
                f"https://127.0.0.1:{deployment.tls}/v1/livez",
                headers={"Host": f"{HOST}:{deployment.tls}"},
                extensions={"sni_hostname": HOST},
            )
    # With the CA but another name: the certificate does not match.
    with httpx.Client(verify=_verified(deployment.pki), trust_env=False, timeout=10) as client:
        with pytest.raises(httpx.ConnectError, match="CERTIFICATE_VERIFY_FAILED"):
            client.get(
                f"https://127.0.0.1:{deployment.tls}/v1/livez",
                extensions={"sni_hostname": "other.test"},
            )


def test_ci_runs_this_file_with_nginx_required() -> None:
    """The ``tls-proxy`` job of ``ci.yml`` (I-59) cannot skip this file."""
    import yaml

    root = Path(__file__).resolve().parents[2]
    workflow = yaml.safe_load((root / ".github/workflows/ci.yml").read_text())
    job = workflow["jobs"]["tls-proxy"]
    assert job["runs-on"] == "ubuntu-24.04"
    steps = {step.get("name"): step for step in job["steps"]}
    assert "apt-get install -y nginx" in steps["Install nginx"]["run"]
    run = steps["Run the TLS reverse-proxy test"]
    assert run["env"] == {REQUIRED_ENV: "required"}
    assert run["run"].split()[-1] == "tests/integration/test_tls_reverse_proxy.py"
