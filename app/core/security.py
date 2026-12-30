import hashlib
import hmac
from dataclasses import dataclass
from typing import Literal

from fastapi import Request, Response

from app.cache.base import CacheBackend
from app.core.config import Settings
from app.core.exceptions import AppError, AuthenticationError, RateLimitExceededError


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


def _hash_api_key(api_key: str) -> str:
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:16]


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
            return AuthContext(
                client_id=f"apikey:{_hash_api_key(api_key_provided)}",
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


def resolve_tier_rate_limit(auth: AuthContext, settings: Settings) -> int:
    if auth.auth_method != "rapidapi":
        return settings.rate_limit_requests
    tier_map = {
        "BASIC": settings.tier_rate_limit_basic,
        "PRO": settings.tier_rate_limit_pro,
        "ULTRA": settings.tier_rate_limit_ultra,
        "MEGA": settings.tier_rate_limit_mega,
    }
    return tier_map.get(auth.tier, settings.rate_limit_requests)


def resolve_tier_batch_limit(auth: AuthContext, settings: Settings) -> int:
    if auth.auth_method != "rapidapi":
        return settings.batch_max_urls
    tier_map = {
        "BASIC": settings.tier_batch_max_basic,
        "PRO": settings.tier_batch_max_pro,
        "ULTRA": settings.tier_batch_max_ultra,
        "MEGA": settings.tier_batch_max_mega,
    }
    return tier_map.get(auth.tier, settings.batch_max_urls)


def enforce_refresh_permission(auth: AuthContext, refresh: bool, settings: Settings) -> None:
    if (
        refresh
        and settings.restrict_cache_refresh_to_paid
        and auth.auth_method == "rapidapi"
        and auth.tier == "BASIC"
    ):
        raise AppError(
            code="TIER_UPGRADE_REQUIRED",
            message="Cache bypass (refresh=true) requires a paid subscription tier.",
            status_code=403,
        )


async def enforce_rate_limit(
    response: Response,
    auth: AuthContext,
    cache: CacheBackend,
    settings: Settings,
) -> None:
    """Apply fixed-window rate limiting and attach standard X-RateLimit-* headers."""
    limit = resolve_tier_rate_limit(auth, settings)
    window = settings.rate_limit_window_seconds
    count, ttl_remaining = await cache.increment_window(
        f"shopify_intel:rl:{auth.client_id}",
        window_seconds=window,
    )
    remaining = max(0, limit - count)

    response.headers["X-RateLimit-Tier"] = auth.tier
    response.headers["X-RateLimit-Limit"] = str(limit)
    response.headers["X-RateLimit-Remaining"] = str(remaining)
    response.headers["X-RateLimit-Reset"] = str(ttl_remaining)

    if count > limit:
        raise RateLimitExceededError(
            limit=limit,
            window_seconds=window,
            retry_after=ttl_remaining,
        )
