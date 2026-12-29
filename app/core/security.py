import hmac
from dataclasses import dataclass
from typing import Literal

from fastapi import Request, Response

from app.cache.base import CacheBackend
from app.core.config import Settings
from app.core.exceptions import AuthenticationError, RateLimitExceededError


@dataclass(frozen=True, slots=True)
class AuthContext:
    client_id: str
    tier: str
    auth_method: Literal["rapidapi", "api_key", "anonymous"]


def _extract_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        first = forwarded.split(",", 1)[0].strip()
        if first:
            return first
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def verify_client_auth(request: Request, settings: Settings) -> AuthContext:
    """Authenticate requests via RapidAPI proxy secret or direct X-API-Key."""
    rapidapi_secret_expected = (settings.rapidapi_proxy_secret or "").strip()
    rapidapi_secret_provided = request.headers.get("x-rapidapi-proxy-secret")

    if rapidapi_secret_provided is not None and rapidapi_secret_expected:
        if hmac.compare_digest(rapidapi_secret_provided, rapidapi_secret_expected):
            rapidapi_user = (
                request.headers.get("x-rapidapi-user") or _extract_client_ip(request)
            ).strip()
            tier = (request.headers.get("x-rapidapi-subscription") or "BASIC").strip().upper()
            return AuthContext(
                client_id=f"rapidapi:{rapidapi_user}",
                tier=tier,
                auth_method="rapidapi",
            )
        raise AuthenticationError(
            message="Invalid X-RapidAPI-Proxy-Secret header.",
            status_code=403,
            code="FORBIDDEN",
        )

    api_key_provided = request.headers.get("x-api-key")
    valid_keys = settings.parsed_api_keys
    if api_key_provided is not None and valid_keys:
        if any(hmac.compare_digest(api_key_provided, expected) for expected in valid_keys):
            key_suffix = api_key_provided[-6:] if len(api_key_provided) >= 6 else "short"
            return AuthContext(
                client_id=f"apikey:{key_suffix}",
                tier="DIRECT",
                auth_method="api_key",
            )
        raise AuthenticationError(
            message="Invalid X-API-Key header.",
            status_code=403,
            code="FORBIDDEN",
        )

    if settings.is_auth_enabled:
        if rapidapi_secret_provided is not None or api_key_provided is not None:
            raise AuthenticationError(
                message="Provided authentication credentials are not valid.",
                status_code=403,
                code="FORBIDDEN",
            )
        raise AuthenticationError(
            message="Missing authentication credentials. Provide X-RapidAPI-Proxy-Secret or X-API-Key.",
            status_code=401,
            code="UNAUTHORIZED",
        )

    return AuthContext(
        client_id=f"ip:{_extract_client_ip(request)}",
        tier="LOCAL",
        auth_method="anonymous",
    )


async def enforce_rate_limit(
    response: Response,
    auth: AuthContext,
    cache: CacheBackend,
    settings: Settings,
) -> None:
    """Apply fixed-window rate limiting and attach standard X-RateLimit-* headers."""
    limit = settings.rate_limit_requests
    window = settings.rate_limit_window_seconds
    count, ttl_remaining = await cache.increment_window(
        f"shopify_intel:rl:{auth.client_id}",
        window_seconds=window,
    )
    remaining = max(0, limit - count)

    response.headers["X-RateLimit-Limit"] = str(limit)
    response.headers["X-RateLimit-Remaining"] = str(remaining)
    response.headers["X-RateLimit-Reset"] = str(ttl_remaining)

    if count > limit:
        raise RateLimitExceededError(
            limit=limit,
            window_seconds=window,
            retry_after=ttl_remaining,
        )
