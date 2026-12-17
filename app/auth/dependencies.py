from __future__ import annotations

from fastapi import Header, Request

from app.auth.subject import ANONYMOUS, set_public_subject, subject_of_address
from app.dependencies import container
from app.errors import AppError
from app.metrics import public_concurrency_refusals
from app.storage.sqlite_store import ApiKeyRecord

# What a caller past its share waits for: a public request is short, and
# Retry-After counts whole seconds (decision I-61).
CONCURRENCY_RETRY_AFTER_SECONDS = 1


def require_admin_key(x_api_key: str | None = Header(default=None)) -> str:
    identity = container.api_keys.get_identity(x_api_key) if x_api_key else None
    if identity is None:
        raise AppError("invalid_api_key", "Invalid admin API key", status_code=401)
    if identity.role != "admin":
        # A valid consumer key is not an admin credential (audit 2026-12, C1).
        raise AppError("forbidden", "Admin role required", status_code=403)
    return x_api_key or ""


def public_subject(request: Request, identity: ApiKeyRecord | None) -> str:
    """Who a public request counts for: quota and share alike (decision I-61).

    ``key:<key_id>`` for a key, from any address; else ``ip:<address>``,
    the address a declared proxy forwarded (``network.trusted_proxies``),
    IPv6 reduced to its /64; else ``anonymous``. Never the raw API key:
    it would keep the secret in the limiters' memory and let a caller
    cycle keys to dodge the quota.
    """
    if identity is not None:
        return f"key:{identity.key_id}"
    if request.client is not None:
        return subject_of_address(request.client.host)
    return ANONYMOUS


def authorize_public_caller(
    request: Request, x_api_key: str | None, capability: str | None = "search"
) -> ApiKeyRecord | None:
    """Gate a public request before it reaches the backend (lot L1).

    Order: the key (an unknown key is a 401, never silently anonymous),
    the admin-key refusal, the publication gate (status, capability),
    the rate limit (per-key quota when the key has one), then the
    subject's share of calls at once (decision I-61): a place taken
    without waiting, given back by
    :class:`~app.auth.subject.PublicShareMiddleware` once the response is
    sent. Returns the caller's identity, ``None`` for an anonymous
    caller, and keeps it on ``request.state`` for handlers that need a
    second capability.
    """
    identity = container.api_keys.get_identity(x_api_key) if x_api_key else None
    if x_api_key and identity is None:
        raise AppError("invalid_api_key", "Invalid public API key", status_code=401)
    if identity is not None and identity.role == "admin":
        # The admin key is not a partner key (spec V1, SEC-07): a leaked
        # integration secret must never be one that can reconfigure the
        # service. Partners get their own public-role keys.
        raise AppError(
            "forbidden", "Admin keys are not accepted on the public API", status_code=403
        )
    container.publication.gate(identity, capability)

    subject = public_subject(request, identity)
    cell = set_public_subject(subject)

    quota = identity.quota if identity is not None else None
    if not container.rate_limiter.allow(subject, quota):
        # The window length bounds the wait for every limiter backend
        # (in-memory or Redis): clients get a usable hint instead of
        # guessing (review follow-up: 429 carried no Retry-After).
        window = container.config.rate_limit.public_window_seconds
        raise AppError(
            "quota_exceeded",
            "Rate limit exceeded",
            status_code=429,
            headers={"Retry-After": str(max(1, int(window)))},
        )
    # One place per request, however many times it is authorised.
    if cell.place is None:
        share = container.config.rate_limit.public_max_inflight
        if not container.public_inflight.acquire(subject, share):
            public_concurrency_refusals.inc()
            raise AppError(
                "concurrency_exceeded",
                "Too many requests at once from this caller",
                {"public_max_inflight": share},
                status_code=429,
                headers={"Retry-After": str(CONCURRENCY_RETRY_AFTER_SECONDS)},
            )
        cell.place = subject
    request.state.public_identity = identity
    return identity


def enforce_public_auth(request: Request, x_api_key: str | None = Header(default=None)) -> None:
    """FastAPI dependency: the caller may ``search`` the publication."""
    authorize_public_caller(request, x_api_key, "search")


def require_capability(request: Request, capability: str) -> None:
    """A second capability for a caller already through :func:`enforce_public_auth`."""
    identity = getattr(request.state, "public_identity", None)
    container.publication.gate(identity, capability)
