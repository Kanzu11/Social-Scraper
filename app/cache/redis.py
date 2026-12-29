import json
import logging
from typing import Any

from redis.asyncio import Redis

from app.cache.base import CacheBackend
from app.cache.memory import MemoryCache
from app.core.config import Settings

logger = logging.getLogger(__name__)


class RedisCache:
    """Async Redis cache backend."""

    backend_name: str = "redis"

    def __init__(self, client: Redis) -> None:
        self._client = client

    @classmethod
    def from_url(cls, redis_url: str) -> "RedisCache":
        client = Redis.from_url(
            redis_url,
            decode_responses=True,
            socket_connect_timeout=3.0,
            socket_timeout=3.0,
            health_check_interval=30,
        )
        return cls(client)

    async def get_json(self, key: str) -> Any | None:
        raw = await self._client.get(key)
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            await self._client.delete(key)
            return None

    async def set_json(self, key: str, value: Any, ttl_seconds: int) -> None:
        if ttl_seconds <= 0:
            return
        serialized = json.dumps(value, separators=(",", ":"), ensure_ascii=False)
        await self._client.set(key, serialized, ex=ttl_seconds)

    async def delete(self, key: str) -> None:
        await self._client.delete(key)

    async def increment_window(self, key: str, window_seconds: int) -> tuple[int, int]:
        pipe = self._client.pipeline(transaction=True)
        pipe.incr(key)
        pipe.ttl(key)
        count, ttl = await pipe.execute()
        if int(count) == 1 or int(ttl) < 0:
            await self._client.expire(key, window_seconds)
            ttl = window_seconds
        return int(count), max(1, int(ttl))

    async def ping(self) -> bool:
        result = await self._client.ping()
        return bool(result)

    async def close(self) -> None:
        await self._client.aclose()


async def create_cache_backend(settings: Settings) -> CacheBackend:
    """Connect to Redis when configured; otherwise fall back to MemoryCache."""
    default_memory_ttl = max(
        settings.cache_ttl_store,
        settings.cache_ttl_products,
        settings.cache_ttl_product,
        settings.cache_ttl_collections,
        settings.rate_limit_window_seconds,
    )

    redis_url = (settings.redis_url or "").strip()
    if not redis_url:
        logger.info("REDIS_URL not configured; using in-memory TTL cache fallback.")
        return MemoryCache(
            max_items=settings.cache_max_memory_items,
            default_ttl=default_memory_ttl,
        )

    cache = RedisCache.from_url(redis_url)
    try:
        if await cache.ping():
            logger.info("Connected to Redis cache backend.")
            return cache
    except Exception as exc:
        logger.warning(
            "Redis unavailable (%s); falling back to in-memory TTL cache.",
            exc,
        )
        await cache.close()

    return MemoryCache(
        max_items=settings.cache_max_memory_items,
        default_ttl=default_memory_ttl,
    )
