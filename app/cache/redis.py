import json
import logging
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.cache.base import CacheBackend
from app.cache.memory import MemoryCache
from app.core.config import Settings

logger = logging.getLogger(__name__)


class RedisCache:
    """Async Redis cache backend with runtime fail-open fallback to MemoryCache."""

    backend_name: str = "redis"

    def __init__(self, client: Redis, fallback: MemoryCache | None = None) -> None:
        self._client = client
        self._fallback = fallback or MemoryCache()

    @classmethod
    def from_url(
        cls,
        redis_url: str,
        fallback: MemoryCache | None = None,
    ) -> "RedisCache":
        client = Redis.from_url(
            redis_url,
            decode_responses=True,
            socket_connect_timeout=3.0,
            socket_timeout=3.0,
            health_check_interval=30,
        )
        return cls(client, fallback=fallback)

    async def get_json(self, key: str) -> Any | None:
        try:
            raw = await self._client.get(key)
        except (RedisError, OSError) as exc:
            logger.warning("Redis get failed (%s); falling back to memory cache.", exc)
            return await self._fallback.get_json(key)
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            try:
                await self._client.delete(key)
            except (RedisError, OSError):
                pass
            return None

    async def set_json(self, key: str, value: Any, ttl_seconds: int) -> None:
        if ttl_seconds <= 0:
            return
        serialized = json.dumps(value, separators=(",", ":"), ensure_ascii=False)
        try:
            await self._client.set(key, serialized, ex=ttl_seconds)
        except (RedisError, OSError) as exc:
            logger.warning("Redis set failed (%s); writing to memory cache fallback.", exc)
            await self._fallback.set_json(key, value, ttl_seconds)

    async def delete(self, key: str) -> None:
        try:
            await self._client.delete(key)
        except (RedisError, OSError) as exc:
            logger.warning("Redis delete failed (%s); clearing memory cache fallback.", exc)
            await self._fallback.delete(key)

    async def increment_window(self, key: str, window_seconds: int) -> tuple[int, int]:
        try:
            pipe = self._client.pipeline(transaction=True)
            pipe.incr(key)
            pipe.ttl(key)
            count, ttl = await pipe.execute()
            if int(count) == 1 or int(ttl) < 0:
                await self._client.expire(key, window_seconds)
                ttl = window_seconds
            return int(count), max(1, int(ttl))
        except (RedisError, OSError) as exc:
            logger.warning("Redis rate-limit increment failed (%s); using memory fallback.", exc)
            return await self._fallback.increment_window(key, window_seconds)

    async def ping(self) -> bool:
        try:
            result = await self._client.ping()
            return bool(result)
        except (RedisError, OSError) as exc:
            logger.warning("Redis ping failed (%s).", exc)
            return False

    async def close(self) -> None:
        try:
            await self._client.aclose()
        finally:
            await self._fallback.close()


async def create_cache_backend(settings: Settings) -> CacheBackend:
    """Connect to Redis when configured; otherwise fall back to MemoryCache."""
    default_memory_ttl = max(
        settings.cache_ttl_store,
        settings.cache_ttl_products,
        settings.cache_ttl_product,
        settings.cache_ttl_collections,
        settings.rate_limit_window_seconds,
    )
    fallback = MemoryCache(
        max_items=settings.cache_max_memory_items,
        default_ttl=default_memory_ttl,
    )

    redis_url = (settings.redis_url or "").strip()
    if not redis_url:
        logger.info("REDIS_URL not configured; using in-memory TTL cache fallback.")
        return fallback

    cache = RedisCache.from_url(redis_url, fallback=fallback)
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
