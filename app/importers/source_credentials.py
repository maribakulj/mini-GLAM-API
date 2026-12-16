"""Credentials of an import source, kept in Silene's secrets (lot L5-i; I-3, I-45, CON-05).

A source read with an account (CollectiveAccess's dedicated account)
keeps its credentials in ``SILENE_HOME/secrets/sources/source-<id>.json``,
mode 0600 from the first byte, never in the state database, a job's
parameters, a backup or a log. The file is bound to the source: its id,
its creation time (an id is never handed out twice, but a restored state
database could) and the origin of its address (scheme, host, port). A
source whose address moved to another origin, or a file of another
source, is refused: credentials never follow an address implicitly.

Credentials are only stored for an address they may be sent to: HTTPS,
or this machine (CON-05). The file goes with its source.
"""

from __future__ import annotations

import contextlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.config.credential_binding import backend_origin
from app.connectors.detection import require_safe_credential_transport
from app.errors import AppError
from app.runtime_paths import get_secrets_dir, write_private_file

_MAX_FIELD = 4096


@dataclass(frozen=True)
class SourceCredential:
    """An account (user name and password) or a bearer token; never both."""

    username: str | None = None
    password: str | None = None
    token: str | None = None

    def __post_init__(self) -> None:
        account = self.username is not None or self.password is not None
        if account == (self.token is not None):
            raise ValueError("give a user name and a password, or a token")
        if account and not (self.username and self.password):
            raise ValueError("an account needs its user name and its password")
        for value in (self.username, self.password, self.token):
            if value is not None and (not value.strip() or len(value) > _MAX_FIELD):
                raise ValueError("a credential is between 1 and 4096 characters")

    @property
    def kind(self) -> str:
        return "bearer" if self.token is not None else "basic"

    def __repr__(self) -> str:  # never the secret
        return f"SourceCredential(kind={self.kind!r})"

    __str__ = __repr__


def credential_path(source_id: int) -> Path:
    return get_secrets_dir() / "sources" / f"source-{int(source_id)}.json"


def _missing(source_id: int) -> AppError:
    return AppError(
        "source_credentials_missing",
        "This source has no stored credentials for its address: delete it and add it again "
        "with the dedicated account",
        {"source_id": source_id},
        status_code=409,
    )


def save_credential(
    source_id: int, created_at: str, url: str, credential: SourceCredential
) -> None:
    """Store ``credential`` for source ``source_id`` at ``url`` (HTTPS or loopback)."""
    require_safe_credential_transport(url, has_credentials=True)
    scheme, host, port = backend_origin(url)
    payload: dict[str, Any] = {
        "source_id": int(source_id),
        "created_at": created_at,
        "origin": [scheme, host, port],
        "kind": credential.kind,
    }
    if credential.token is not None:
        payload["token"] = credential.token
    else:
        payload["username"] = credential.username
        payload["password"] = credential.password
    write_private_file(credential_path(source_id), json.dumps(payload))


def load_credential(source_id: int, created_at: str, url: str) -> SourceCredential:
    """The credential stored for this very source at this origin, or ``409``."""
    path = credential_path(source_id)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise _missing(source_id) from None
    origin = list(backend_origin(url))
    if (
        not isinstance(data, dict)
        or data.get("source_id") != int(source_id)
        or data.get("created_at") != created_at
        or data.get("origin") != origin
    ):
        raise _missing(source_id)
    require_safe_credential_transport(url, has_credentials=True)
    try:
        if data.get("kind") == "bearer":
            return SourceCredential(token=str(data["token"]))
        return SourceCredential(username=str(data["username"]), password=str(data["password"]))
    except (KeyError, ValueError):
        raise _missing(source_id) from None


def delete_credential(source_id: int) -> None:
    with contextlib.suppress(FileNotFoundError):
        credential_path(source_id).unlink()
