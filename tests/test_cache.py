import asyncio
from unittest.mock import AsyncMock, patch

from app.cache import MemoryCache, build_cache_key, create_cache_backend
from app.core.config import Settings


def test_build_cache_key_deterministic():
    k1 = build_cache_key("store", "ALLBIRDS.COM")
    k2 = build_cache_key("store", "allbirds.com")
    k3 = build_cache_key("product", "allbirds.com", "runner")
    assert k1 == k2
    assert k1 != k3


async def test_memory_cache_set_get_delete():
    cache = MemoryCache(max_items=64, default_ttl=60)
    await cache.set_json("k1", {"name": "Allbirds"}, ttl_seconds=10)
    assert await cache.get_json("k1") == {"name": "Allbirds"}
    await cache.delete("k1")
    assert await cache.get_json("k1") is None


async def test_memory_cache_respects_per_key_ttl():
    cache = MemoryCache(max_items=64, default_ttl=60)
    await cache.set_json("short", {"ok": True}, ttl_seconds=1)
    assert await cache.get_json("short") == {"ok": True}
    await asyncio.sleep(1.05)
    assert await cache.get_json("short") is None


async def test_memory_cache_increment_window():
    cache = MemoryCache(max_items=64, default_ttl=60)
    c1, ttl1 = await cache.increment_window("rl:client1", window_seconds=30)
    c2, ttl2 = await cache.increment_window("rl:client1", window_seconds=30)
    assert c1 == 1
    assert c2 == 2
    assert 1 <= ttl1 <= 30
    assert 1 <= ttl2 <= 30


async def test_create_cache_backend_defaults_to_memory():
    settings = Settings(redis_url=None)
    backend = await create_cache_backend(settings)
    assert backend.backend_name == "memory"
    assert await backend.ping() is True
    await backend.close()


async def test_create_cache_backend_falls_back_when_redis_unreachable():
    settings = Settings(redis_url="redis://127.0.0.1:6399/0")
    fake_redis = AsyncMock()
    fake_redis.ping.side_effect = ConnectionError("refused")
    with patch("app.cache.redis.RedisCache.from_url", return_value=fake_redis):
        backend = await create_cache_backend(settings)
    assert backend.backend_name == "memory"
    fake_redis.close.assert_awaited_once()
    await backend.close()
