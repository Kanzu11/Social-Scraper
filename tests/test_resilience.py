import asyncio
import socket
import sys
import types
from unittest.mock import AsyncMock, MagicMock, patch

from redis.exceptions import ConnectionError as RedisConnectionError

from app.cache import MemoryCache, RedisCache
from app.core.config import Settings
from app.scraping.browser import PlaywrightBrowserClient
from app.scraping.client import ScrapeResult
from app.scraping.proxy import ProxyRotator
from app.services.shopify_service import ShopifyIntelligenceService


def test_proxy_rotator_round_robin_and_cooldown():
    rotator = ProxyRotator(["http://p1:8000", "http://p2:8000", "http://p3:8000"], cooldown_seconds=60.0)
    assert rotator.has_proxies is True
    assert len(rotator) == 3

    assert rotator.next_proxy() == "http://p1:8000"
    assert rotator.next_proxy() == "http://p2:8000"
    rotator.mark_unhealthy("http://p3:8000")
    assert rotator.next_proxy() == "http://p1:8000"
    assert rotator.next_proxy() == "http://p2:8000"


async def test_redis_cache_fails_open_to_memory_at_runtime():
    fake_client = AsyncMock()
    fake_client.set.side_effect = RedisConnectionError("redis restarted")
    fake_client.get.side_effect = RedisConnectionError("redis restarted")
    fake_client.pipeline = MagicMock(side_effect=RedisConnectionError("redis restarted"))
    fake_client.ping.side_effect = RedisConnectionError("redis restarted")

    cache = RedisCache(fake_client, fallback=MemoryCache())
    await cache.set_json("k1", {"status": "ok"}, ttl_seconds=60)
    assert await cache.get_json("k1") == {"status": "ok"}

    count, ttl = await cache.increment_window("rl:test", window_seconds=30)
    assert count == 1
    assert ttl >= 1
    assert await cache.ping() is False


async def test_playwright_relaunches_when_disconnected():
    settings = Settings(playwright_enabled=True)
    client = PlaywrightBrowserClient(settings)

    dead_browser = MagicMock()
    dead_browser.is_connected.return_value = False
    dead_browser.close = AsyncMock()

    fresh_browser = MagicMock()
    fresh_browser.is_connected.return_value = True
    fresh_browser.close = AsyncMock()

    fake_pw_instance = MagicMock()
    fake_pw_instance.chromium.launch = AsyncMock(return_value=fresh_browser)
    fake_pw_instance.stop = AsyncMock()

    fake_cm = MagicMock()
    fake_cm.start = AsyncMock(return_value=fake_pw_instance)

    fake_module = types.ModuleType("playwright.async_api")
    fake_module.async_playwright = lambda: fake_cm

    client._browser = dead_browser
    with patch.dict(sys.modules, {"playwright.async_api": fake_module}):
        result = await client._ensure_browser()

    assert result is fresh_browser
    dead_browser.close.assert_awaited_once()
    fake_pw_instance.chromium.launch.assert_awaited_once()
    await client.close()


async def test_singleflight_deduplicates_concurrent_store_fetches():
    settings = Settings(redis_url=None)
    cache = MemoryCache()
    homepage_calls = 0
    sitemap_calls = 0

    class SlowFakeScraper:
        async def fetch(self, url: str, expect_json: bool = False) -> ScrapeResult:
            nonlocal homepage_calls, sitemap_calls
            if url.endswith("/sitemap.xml"):
                sitemap_calls += 1
            else:
                homepage_calls += 1
            await asyncio.sleep(0.05)
            return ScrapeResult(
                url=url,
                final_url=url,
                status_code=200,
                text=(
                    "<html><head><title>Stampede Shop</title>"
                    "<script>Shopify.shop='stampede.myshopify.com';</script></head>"
                    "<body><p>Ready</p></body></html>"
                ),
                headers={"content-type": "text/html"},
                strategy="curl_cffi",
                elapsed_ms=50,
            )

        async def fetch_json(self, url: str):
            return {"products": []}, ScrapeResult(
                url=url,
                final_url=url,
                status_code=200,
                text='{"products":[]}',
                headers={"content-type": "application/json"},
                strategy="curl_cffi",
                elapsed_ms=5,
            )

        async def close(self) -> None:
            return None

    service = ShopifyIntelligenceService(settings, SlowFakeScraper(), cache)  # type: ignore[arg-type]
    fake_dns = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
    with patch("app.utils.url.socket.getaddrinfo", return_value=fake_dns):
        results = await asyncio.gather(
            *(service.get_store_intelligence("stampede.example") for _ in range(15))
        )

    assert len(results) == 15
    assert homepage_calls == 1
    assert sitemap_calls == 1
    assert all(profile.myshopify_domain == "stampede.myshopify.com" for profile, _ in results)
