import re
import socket
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from starlette.requests import Request

from app.cache import MemoryCache
from app.core.config import Settings
from app.core.exceptions import SSRFBlockedError
from app.core.security import verify_client_auth
from app.main import create_app
from app.scraping.http_client import CurlHttpClient


@pytest.fixture(autouse=True)
def mock_public_dns():
    fake_dns = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
    with patch("app.utils.url.socket.getaddrinfo", return_value=fake_dns):
        yield


async def test_curl_client_blocks_redirect_to_metadata_before_hop():
    settings = Settings(scraper_max_retries=0)
    client = CurlHttpClient(settings)
    fake_session = AsyncMock()
    fake_session.get.return_value = SimpleNamespace(
        status_code=302,
        headers={"Location": "http://169.254.169.254/latest/meta-data/"},
        content=b"",
        text="",
        url="https://demo-shop.example/start",
    )
    client._session = fake_session

    with pytest.raises(SSRFBlockedError):
        await client.fetch("https://demo-shop.example/start")

    assert fake_session.get.await_count == 1
    assert fake_session.get.call_args.kwargs["allow_redirects"] is False


def test_verify_client_auth_hashes_api_key_identifier():
    settings = Settings(api_keys="sk-live-secret-999999")
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/store",
            "headers": [(b"x-api-key", b"sk-live-secret-999999")],
            "client": ("203.0.113.10", 12345),
        }
    )
    auth = verify_client_auth(request, settings)
    assert auth.auth_method == "api_key"
    assert auth.client_id.startswith("apikey:")
    assert "999999" not in auth.client_id
    assert re.fullmatch(r"apikey:[0-9a-f]{16}", auth.client_id)


async def test_rapidapi_tier_rate_limits_and_refresh_gating(fake_scraper):
    settings = Settings(
        redis_url=None,
        rapidapi_proxy_secret="proxy-secret",
        tier_rate_limit_basic=1,
        tier_rate_limit_pro=5,
        restrict_cache_refresh_to_paid=True,
    )
    app = create_app(settings=settings, scraper=fake_scraper, cache=MemoryCache())
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            basic_headers = {
                "X-RapidAPI-Proxy-Secret": "proxy-secret",
                "X-RapidAPI-User": "free-user",
                "X-RapidAPI-Subscription": "BASIC",
            }
            pro_headers = {
                "X-RapidAPI-Proxy-Secret": "proxy-secret",
                "X-RapidAPI-User": "paid-user",
                "X-RapidAPI-Subscription": "PRO",
            }

            r_refresh_denied = await client.get(
                "/api/v1/store",
                params={"url": "demo-outfitters.com", "refresh": "true"},
                headers=basic_headers,
            )
            assert r_refresh_denied.status_code == 403
            assert r_refresh_denied.json()["error"]["code"] == "TIER_UPGRADE_REQUIRED"

            r_basic_limit = await client.get(
                "/api/v1/store",
                params={"url": "demo-outfitters.com"},
                headers=basic_headers,
            )
            assert r_basic_limit.status_code == 429
            assert r_basic_limit.headers["x-ratelimit-limit"] == "1"

            r_pro_1 = await client.get(
                "/api/v1/store",
                params={"url": "demo-outfitters.com", "refresh": "true"},
                headers=pro_headers,
            )
            r_pro_2 = await client.get(
                "/api/v1/store",
                params={"url": "demo-outfitters.com"},
                headers=pro_headers,
            )
            assert r_pro_1.status_code == 200
            assert r_pro_1.headers["x-ratelimit-tier"] == "PRO"
            assert r_pro_2.status_code == 200
            assert r_pro_2.headers["x-ratelimit-limit"] == "5"


async def test_rapidapi_tier_batch_limits(fake_scraper):
    settings = Settings(
        redis_url=None,
        rapidapi_proxy_secret="proxy-secret",
        tier_batch_max_basic=3,
        tier_batch_max_ultra=25,
    )
    app = create_app(settings=settings, scraper=fake_scraper, cache=MemoryCache())
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            four_urls = [
                f"https://demo-outfitters.com/products/item-{i}" for i in range(4)
            ]
            twelve_urls = [
                f"https://demo-outfitters.com/products/item-{i}" for i in range(12)
            ]

            basic_resp = await client.post(
                "/api/v1/batch/products",
                json={"urls": four_urls},
                headers={
                    "X-RapidAPI-Proxy-Secret": "proxy-secret",
                    "X-RapidAPI-User": "basic-batch",
                    "X-RapidAPI-Subscription": "BASIC",
                },
            )
            assert basic_resp.status_code == 400
            assert basic_resp.json()["error"]["code"] == "BATCH_LIMIT_EXCEEDED"

            ultra_resp = await client.post(
                "/api/v1/batch/products",
                json={"urls": twelve_urls},
                headers={
                    "X-RapidAPI-Proxy-Secret": "proxy-secret",
                    "X-RapidAPI-User": "ultra-batch",
                    "X-RapidAPI-Subscription": "ULTRA",
                },
            )
            assert ultra_resp.status_code == 200
            assert ultra_resp.json()["data"]["total"] == 12
