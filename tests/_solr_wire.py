"""What Silene sends to Solr, read back by the tests (lots L2-S, review fixes).

Searches are ``POST /solr/<core>/select`` with every parameter in a form
body; probes (schema, Luke, admin information and status) are ``GET``.
:func:`sent_params` reads a request's parameters wherever they are, and
:func:`check_read_only` is the read-only invariant every mocked Solr
asserts: ``GET`` for probes, ``POST`` only to ``/select``, never
``/update`` nor an admin action that changes anything.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlsplit

import httpx

FORM = "application/x-www-form-urlencoded"
_SELECT = re.compile(r"/solr/[A-Za-z0-9._][A-Za-z0-9._-]*/select")
# Admin actions that only read (Core Admin, Collections API).
_READ_ACTIONS = {"STATUS", "LIST", "LISTALIASES", "CLUSTERSTATUS"}


def sent_params(request: httpx.Request) -> list[tuple[str, str]]:
    """The request's parameters: its query string, then its form body."""
    params = parse_qsl(urlsplit(str(request.url)).query, keep_blank_values=True)
    if request.method == "POST":
        assert request.headers.get("content-type") == FORM, request.headers
        params += parse_qsl(request.content.decode("ascii"), keep_blank_values=True)
    return params


def check_read_only(request: httpx.Request) -> None:
    """``GET`` probes, ``POST`` to a core's ``/select`` only, nothing that writes."""
    path = request.url.path
    assert "/update" not in path, path
    if request.method == "POST":
        assert _SELECT.fullmatch(path), f"POST outside /select: {path}"
        assert not request.url.query, "a search carries its parameters in the body"
        return
    assert request.method == "GET", f"{request.method} {path}: Silene never writes to Solr"
    assert not path.endswith("/select"), "searches are POST"
    if "/admin/cores" in path or "/admin/collections" in path:
        action = dict(sent_params(request)).get("action")
        assert action in _READ_ACTIONS, f"admin action {action!r} is not a read"
