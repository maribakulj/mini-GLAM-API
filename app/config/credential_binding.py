"""Bind stored backend credentials to the backend origin they were set for.

Audit 2026-12 (C4): ``backend.url`` could be re-pointed while
``backend.auth`` was carried over, so the next backend call delivered the
stored password / token (or any process env var named by ``*_env``) to an
attacker-chosen host. A config change that moves the backend to another
origin must therefore supply fresh inline credentials in the same change;
credentials held server-side (inline or via ``*_env``) never follow the
URL implicitly.

The same module restores masked secrets on a round-trip: ``GET
/admin/v1/config`` shows ``"***"`` and a client that PUTs the payload back
unchanged must not overwrite the real secret with the sentinel.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from app.config.manager import ConfigManager
from app.config.models import AppConfig, BackendAuthConfig
from app.errors import AppError

_SENTINEL = ConfigManager.MASK_SENTINEL


def backend_origin(url: str) -> tuple[str, str, int | None]:
    """Return ``(scheme, host, port)`` with the scheme's default port filled in."""
    parts = urlsplit(url.strip())
    scheme = (parts.scheme or "").lower()
    port = parts.port
    if port is None:
        port = {"http": 80, "https": 443}.get(scheme)
    return scheme, (parts.hostname or "").lower(), port


def _inline_secret(auth: BackendAuthConfig) -> str | None:
    if auth.mode == "basic":
        return auth.password
    if auth.mode in {"bearer", "api_key"}:
        return auth.token
    return None


def _uses_env_reference(auth: BackendAuthConfig) -> bool:
    if auth.mode == "basic":
        return bool(auth.password_env)
    if auth.mode in {"bearer", "api_key"}:
        return bool(auth.token_env)
    return False


def bind_backend_credentials(previous: AppConfig, candidate: AppConfig) -> AppConfig:
    """Validate ``candidate`` against ``previous``; return the config to apply.

    Raises :class:`AppError` (400) when the backend origin changes without
    fresh inline credentials. Restores masked secrets when the origin is
    unchanged.
    """
    new_auth = candidate.backend.auth
    same_origin = backend_origin(previous.backend.url) == backend_origin(candidate.backend.url)

    if same_origin:
        if _SENTINEL in (new_auth.password, new_auth.token):
            restored = candidate.model_copy(deep=True)
            auth = restored.backend.auth
            if auth.password == _SENTINEL:
                auth.password = previous.backend.auth.password
            if auth.token == _SENTINEL:
                auth.token = previous.backend.auth.token
            return restored
        return candidate

    if new_auth.mode == "none":
        return candidate
    secret = _inline_secret(new_auth)
    if secret and secret != _SENTINEL and not _uses_env_reference(new_auth):
        return candidate
    raise AppError(
        "invalid_parameter",
        "The backend URL now points at a different host: re-enter the backend "
        "credentials in the same change (credentials stored on the server, "
        "inline or via *_env, never follow a new backend origin). To move "
        "env-based credentials, edit the config file on the server and restart.",
        {
            "previous_origin": "{}://{}:{}".format(*backend_origin(previous.backend.url)),
            "new_origin": "{}://{}:{}".format(*backend_origin(candidate.backend.url)),
        },
        status_code=400,
    )


# The fields that name where a stored secret is: an environment variable
# of this process, or a file of this installation.
_SECRET_REFERENCES: dict[str, tuple[str, str, str]] = {
    "basic": ("password", "password_env", "password_file"),
    "bearer": ("token", "token_env", "token_file"),
    "api_key": ("token", "token_env", "token_file"),
}


def same_backend_origin(a: object, b: object) -> bool:
    """Whether two ``backend.url`` values name the same origin (``False`` if unknown)."""
    if not isinstance(a, str) or not isinstance(b, str):
        return False
    return backend_origin(a) == backend_origin(b)


def unbind_stored_credentials(data: dict[str, Any], revision: int) -> tuple[dict[str, Any], bool]:
    """``data`` (a revision's content) without a reference to a stored secret.

    For a configuration that comes from elsewhere (a restore from another
    installation, an uploaded archive, another backend origin; audit C4,
    OPS-01): an ``*_env`` variable of this process or a secret file of
    this installation was set for this installation's backend, never for
    the one ``data`` names. Both go; the secret is then named after
    ``revision``, a file that does not exist yet, so the source shows
    "credentials to re-enter" (``file_missing``) and nothing is sent until
    the operator enters them. ``True`` when something was removed.
    """
    backend = data.get("backend")
    auth = backend.get("auth") if isinstance(backend, dict) else None
    if not isinstance(backend, dict) or not isinstance(auth, dict):
        return data, False
    fields = _SECRET_REFERENCES.get(str(auth.get("mode") or "none"))
    if fields is None:
        return data, False
    inline, env, file = fields
    # The name a secret entered for ``revision`` would get (SECRET_FIELDS).
    placeholder = f"backend_{inline}.{revision}"
    if not any(auth.get(name) for name in fields) or (
        auth.get(file) == placeholder and not auth.get(env) and not auth.get(inline)
    ):
        return data, False
    cleared = {**auth, inline: None, env: None, file: placeholder}
    return {**data, "backend": {**backend, "auth": cleared}}, True
