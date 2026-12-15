from __future__ import annotations

from fastapi import Header, Request

from app.dependencies import container
from app.errors import AppError


def require_admin_key(x_api_key: str | None = Header(default=None)) -> str:
    identity = container.api_keys.get_identity(x_api_key) if x_api_key else None
    if identity is None:
        raise AppError("invalid_api_key", "Invalid admin API key", status_code=401)
    if identity.role != "admin":
        # A valid consumer key is not an admin credential (audit 2026-12, C1).
        raise AppError("forbidden", "Admin role required", status_code=403)
    return x_api_key or ""


def enforce_public_auth(request: Request, x_api_key: str | None = Header(default=None)) -> None:
    mode = container.config_manager.config.auth.public_mode
    identity = container.api_keys.get_identity(x_api_key) if x_api_key else None

    if mode == "api_key_required" and identity is None:
        raise AppError("invalid_api_key", "Public API key required", status_code=401)
    if mode == "api_key_optional" and x_api_key and identity is None:
        raise AppError("invalid_api_key", "Invalid public API key", status_code=401)
    if identity is not None and identity.role == "admin":
        # The admin key is not a partner key (spec V1, SEC-07): a leaked
        # integration secret must never be one that can reconfigure the
        # service. Partners get their own public-role keys.
        raise AppError(
            "forbidden", "Admin keys are not accepted on the public API", status_code=403
        )

    # Never use the raw API key as the rate-limit bucket subject: it would
    # persist the secret in the limiter's in-memory structures and let an
    # attacker cycle keys to dodge the quota. Prefer the resolved key_id,
    # fall back to the client IP, and only use "anonymous" when we have
    # neither.
    if identity is not None:
        subject: str = f"key:{identity.key_id}"
    elif request.client is not None:
        subject = f"ip:{request.client.host}"
    else:
        subject = "anonymous"

    if not container.rate_limiter.allow(subject):
        # The window length bounds the wait for every limiter backend
        # (in-memory or Redis): clients get a usable hint instead of
        # guessing (review follow-up: 429 carried no Retry-After).
        window = container.config_manager.config.rate_limit.public_window_seconds
        raise AppError(
            "quota_exceeded",
            "Rate limit exceeded",
            status_code=429,
            headers={"Retry-After": str(max(1, int(window)))},
        )
