import socket
from unittest.mock import patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.cache import MemoryCache
from app.core.config import Settings
from app.main import create_app


@pytest.fixture(autouse=True)
def mock_public_dns():
    fake_dns = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
    with patch("app.utils.url.socket.getaddrinfo", return_value=fake_dns):
        yield


async def test_health_and_openapi_schema(fake_scraper):
    settings = Settings(redis_url=None, auth_required=False)
    app = create_app(settings=settings, scraper=fake_scraper)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            health = await client.get("/health")
            assert health.status_code == 200
            body = health.json()
            assert body["status"] == "ok"
            assert body["cache_backend"] == "memory"
            assert "x-request-id" in health.headers

            openapi = await client.get("/openapi.json")
            assert openapi.status_code == 200
            paths = openapi.json()["paths"]
            assert "/api/v1/store" in paths
            assert "/api/v1/products" in paths
            assert "/api/v1/product" in paths
            assert "/api/v1/batch/products" in paths
            assert "/api/v1/collections" in paths


async def test_store_products_product_collections_and_caching(fake_scraper):
    settings = Settings(redis_url=None, auth_required=False, rate_limit_requests=30)
    app = create_app(settings=settings, scraper=fake_scraper, cache=MemoryCache())
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r1 = await client.get("/api/v1/store", params={"url": "demo-outfitters.com"})
            assert r1.status_code == 200
            assert r1.headers["x-cache"] == "MISS"
            store_data = r1.json()["data"]
            assert store_data["is_shopify"] is True
            assert store_data["theme"]["name"] == "Horizon"
            assert any(a["slug"] == "klaviyo" for a in store_data["detected_apps"])

            r2 = await client.get("/api/v1/store", params={"url": "demo-outfitters.com"})
            assert r2.status_code == 200
            assert r2.headers["x-cache"] == "HIT"
            assert r2.json()["meta"]["scrape_strategy"] == "cache"

            r3 = await client.get(
                "/api/v1/store",
                params={"url": "demo-outfitters.com", "refresh": "true"},
            )
            assert r3.status_code == 200
            assert r3.headers["x-cache"] == "MISS"

            prods = await client.get(
                "/api/v1/products",
                params={"url": "demo-outfitters.com", "page": 1, "limit": 10},
            )
            assert prods.status_code == 200
            assert prods.json()["data"]["count"] == 1
            assert prods.json()["data"]["products"][0]["max_discount_percent"] == 20.0

            prod = await client.get(
                "/api/v1/product",
                params={"url": "https://demo-outfitters.com/products/everyday-tee?utm_source=ig"},
            )
            assert prod.status_code == 200
            assert prod.json()["data"]["price_min"] == 32.0
            assert prod.json()["data"]["available"] is True

            cols = await client.get(
                "/api/v1/collections",
                params={"url": "demo-outfitters.com"},
            )
            assert cols.status_code == 200
            assert cols.json()["data"]["collections"][0]["handle"] == "bestsellers"


async def test_batch_products_isolates_item_errors(fake_scraper):
    settings = Settings(redis_url=None, auth_required=False)
    app = create_app(settings=settings, scraper=fake_scraper, cache=MemoryCache())
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/v1/batch/products",
                json={
                    "urls": [
                        "https://demo-outfitters.com/products/everyday-tee",
                        "https://demo-outfitters.com/products/missing-item",
                        "http://127.0.0.1/products/evil",
                    ]
                },
            )
            assert resp.status_code == 200
            data = resp.json()["data"]
            assert data["total"] == 3
            assert data["succeeded"] == 1
            assert data["failed"] == 2
            assert data["results"][0]["success"] is True
            assert data["results"][1]["error"]["code"] == "RESOURCE_NOT_FOUND"
            assert data["results"][2]["error"]["code"] == "SSRF_BLOCKED"


async def test_rapidapi_and_api_key_authentication(fake_scraper):
    settings = Settings(
        redis_url=None,
        rapidapi_proxy_secret="top-secret-proxy",
        api_keys="direct-key-123456",
        rate_limit_requests=20,
    )
    app = create_app(settings=settings, scraper=fake_scraper, cache=MemoryCache())
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            missing = await client.get("/api/v1/store", params={"url": "demo-outfitters.com"})
            assert missing.status_code == 401
            assert missing.json()["error"]["code"] == "UNAUTHORIZED"

            wrong = await client.get(
                "/api/v1/store",
                params={"url": "demo-outfitters.com"},
                headers={"X-RapidAPI-Proxy-Secret": "wrong"},
            )
            assert wrong.status_code == 403
            assert wrong.json()["error"]["code"] == "FORBIDDEN"

            ok_rapid = await client.get(
                "/api/v1/store",
                params={"url": "demo-outfitters.com"},
                headers={
                    "X-RapidAPI-Proxy-Secret": "top-secret-proxy",
                    "X-RapidAPI-User": "acme-user",
                    "X-RapidAPI-Subscription": "PRO",
                },
            )
            assert ok_rapid.status_code == 200

            ok_key = await client.get(
                "/api/v1/store",
                params={"url": "demo-outfitters.com"},
                headers={"X-API-Key": "direct-key-123456"},
            )
            assert ok_key.status_code == 200


async def test_rate_limiting_and_error_responses(fake_scraper):
    settings = Settings(
        redis_url=None,
        auth_required=False,
        rate_limit_requests=2,
        rate_limit_window_seconds=60,
    )
    app = create_app(settings=settings, scraper=fake_scraper, cache=MemoryCache())
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            ok1 = await client.get("/api/v1/store", params={"url": "demo-outfitters.com"})
            assert ok1.status_code == 200
            assert ok1.headers["x-ratelimit-remaining"] == "1"

            non_shopify = await client.get("/api/v1/store", params={"url": "not-shopify.example"})
            assert non_shopify.status_code == 422
            assert non_shopify.json()["error"]["code"] == "NOT_SHOPIFY_STORE"

            limited = await client.get("/api/v1/store", params={"url": "demo-outfitters.com"})
            assert limited.status_code == 429
            assert limited.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"
            assert "retry-after" in limited.headers
