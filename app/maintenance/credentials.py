"""Source credentials that are missing (decision I-10, lot L6-c).

A backup never holds a secret: restored on a clean installation, a
source that needs credentials has none until the operator enters them
again. The admin status, the dashboard, the setup wizard and the
Maintenance page say so ("credentials to re-enter"), and a publication
that would read the source is refused with ``credentials_missing``
rather than failing on the source's refusal.
"""

from __future__ import annotations

from typing import Any

from app.config.models import AppConfig
from app.errors import AppError


def missing_credentials(config: AppConfig) -> list[dict[str, Any]]:
    """The credentials the configured source needs and that cannot be read.

    Each entry names the source, the field, why (``file_missing``: the
    secret file the configuration cites is not there, as after a restore;
    ``env_unset``: the variable it names is not set) and the file or
    variable name, never a value.
    """
    auth = config.backend.auth
    if auth.mode == "basic":
        field, env_name, file_name, value = (
            "password",
            auth.password_env,
            auth.password_file,
            auth.resolve_password(),
        )
    elif auth.mode in {"bearer", "api_key"}:
        field, env_name, file_name, value = (
            "token",
            auth.token_env,
            auth.token_file,
            auth.resolve_token(),
        )
    else:
        return []
    if value:
        return []
    if env_name:
        reason, name = "env_unset", env_name
    elif file_name:
        reason, name = "file_missing", file_name
    else:
        reason, name = "not_set", None
    return [{"source": "backend", "field": field, "reason": reason, "name": name}]


def require_credentials(config: AppConfig) -> None:
    """Refuse, explicitly, to read a source whose credentials are missing."""
    missing = missing_credentials(config)
    if missing:
        raise AppError(
            "credentials_missing",
            "The source's credentials are not available on this installation (a "
            "restored backup holds none): enter them again in the setup wizard or the "
            "configuration, then try again",
            {"missing": missing},
            status_code=409,
        )
