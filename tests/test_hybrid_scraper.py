from unittest.mock import AsyncMock, patch

import pytest

from app.core.config import Settings
from app.core.exceptions import ResourceNotFoundError, SSRFBlockedError
from app.scraping.client import HybridScraper
from app.scraping.detector import should_fallback_to_browser
from app.scraping.http_client import RawResponse


def test_detector_triggers_on_cloudflare_challenge():
    html = "<html><head><title>Just a moment...</title></head><body>_cf_chl_opt</body></html>"
    fallback, reason = should_fallback_to_browser(
        status_code=403,
        content_type="text/html",
        text=html,
        expect_json=False,
        headers={"cf-mitigated": "challenge"},
    )
    assert fallback is True
    assert reason == "cloudflare_challenge"


def test_detector_ignores_clean_404_json():
    fallback, reason = should_fallback_to_browser(
        status_code=404,
        content_type="application/json",
        text='{"errors":"Not Found"}',
        expect_json=True,
    )
    assert fallback is False
    assert reason is None


def test_detector_ignores_plain_403_json():
    fallback, reason = should_fallback_to_browser(
        status_code=403,
        content_type="application/json",
        text='{"error":"disabled"}',
        expect_json=True,
    )
    assert fallback is False
    assert reason is None


def test_detector_triggers_when_json_endpoint_returns_html():
    fallback, reason = should_fallback_to_browser(
        status_code=200,
        content_type="text/html; charset=utf-8",
        text="<!DOCTYPE html><html><body><div>Loading...</div></body></html>",
        expect_json=True,
    )
    assert fallback is True
    assert reason == "json_blocked_html_returned"


def test_detector_triggers_on_empty_shell_dom():
    shell = "<!DOCTYPE html><html><head><title>Shop</title></head><body><div id='root'></div><script>app()</script></body></html>"
    fallback, reason = should_fallback_to_browser(
        status_code=200,
        content_type="text/html",
        text=shell,
        expect_json=False,
    )
    assert fallback is True
    assert reason == "empty_or_shell_dom"


def test_detector_accepts_rich_html():
    rich = (
        "<!DOCTYPE html><html><head><title>Demo Store</title></head><body>"
        + ("<h1>Welcome to our Shopify apparel store with sustainable wool shoes.</h1>" * 6)
        + "</body></html>"
    )
    fallback, reason = should_fallback_to_browser(
        status_code=200,
        content_type="text/html",
        text=rich,
        expect_json=False,
    )
    assert fallback is False
    assert reason is None


async def test_hybrid_scraper_uses_fast_path_without_playwright():
    settings = Settings(playwright_enabled=True)
    http_client = AsyncMock()
    browser_client = AsyncMock()
    http_client.fetch.return_value = RawResponse(
        url="https://demo.myshopify.com/products.json",
        final_url="https://demo.myshopify.com/products.json",
        status_code=200,
        text='{"products": []}',
        headers={"content-type": "application/json"},
    )

    scraper = HybridScraper(settings, http_client=http_client, browser_client=browser_client)
    with patch("app.scraping.client.validate_public_hostname", new=AsyncMock(return_value="demo.myshopify.com")):
        data, result = await scraper.fetch_json("https://demo.myshopify.com/products.json")

    assert data == {"products": []}
    assert result.strategy == "curl_cffi"
    browser_client.fetch.assert_not_awaited()


async def test_hybrid_scraper_falls_back_to_playwright_on_challenge():
    settings = Settings(playwright_enabled=True)
    http_client = AsyncMock()
    browser_client = AsyncMock()
    http_client.fetch.return_value = RawResponse(
        url="https://demo.myshopify.com/",
        final_url="https://demo.myshopify.com/",
        status_code=403,
        text="<html><title>Just a moment...</title><body>/cdn-cgi/challenge-platform/</body></html>",
        headers={"content-type": "text/html", "cf-mitigated": "challenge"},
    )
    rendered_html = (
        "<!DOCTYPE html><html><head><title>Demo</title></head><body>"
        + ("<p>Shopify storefront content rendered after challenge clearance.</p>" * 8)
        + "</body></html>"
    )
    browser_client.fetch.return_value = RawResponse(
        url="https://demo.myshopify.com/",
        final_url="https://demo.myshopify.com/",
        status_code=200,
        text=rendered_html,
        headers={"content-type": "text/html"},
    )

    scraper = HybridScraper(settings, http_client=http_client, browser_client=browser_client)
    with patch("app.scraping.client.validate_public_hostname", new=AsyncMock(return_value="demo.myshopify.com")):
        result = await scraper.fetch("https://demo.myshopify.com/", expect_json=False)

    assert result.strategy == "playwright"
    assert result.status_code == 200
    browser_client.fetch.assert_awaited_once()


async def test_hybrid_scraper_skips_playwright_when_disabled():
    settings = Settings(playwright_enabled=False)
    http_client = AsyncMock()
    browser_client = AsyncMock()
    http_client.fetch.return_value = RawResponse(
        url="https://demo.myshopify.com/",
        final_url="https://demo.myshopify.com/",
        status_code=403,
        text="<html><title>Just a moment...</title></html>",
        headers={"content-type": "text/html"},
    )

    scraper = HybridScraper(settings, http_client=http_client, browser_client=browser_client)
    with patch("app.scraping.client.validate_public_hostname", new=AsyncMock(return_value="demo.myshopify.com")):
        result = await scraper.fetch("https://demo.myshopify.com/")

    assert result.strategy == "curl_cffi"
    assert result.status_code == 403
    browser_client.fetch.assert_not_awaited()


async def test_hybrid_scraper_blocks_ssrf_before_request():
    settings = Settings(playwright_enabled=True)
    http_client = AsyncMock()
    browser_client = AsyncMock()
    scraper = HybridScraper(settings, http_client=http_client, browser_client=browser_client)

    with pytest.raises(SSRFBlockedError):
        await scraper.fetch("http://127.0.0.1:9000/secret")

    http_client.fetch.assert_not_awaited()
    browser_client.fetch.assert_not_awaited()


async def test_hybrid_scraper_fetch_json_raises_404():
    settings = Settings(playwright_enabled=True)
    http_client = AsyncMock()
    browser_client = AsyncMock()
    http_client.fetch.return_value = RawResponse(
        url="https://demo.myshopify.com/products/missing.json",
        final_url="https://demo.myshopify.com/products/missing.json",
        status_code=404,
        text='{"errors": "Not Found"}',
        headers={"content-type": "application/json"},
    )

    scraper = HybridScraper(settings, http_client=http_client, browser_client=browser_client)
    with patch("app.scraping.client.validate_public_hostname", new=AsyncMock(return_value="demo.myshopify.com")):
        with pytest.raises(ResourceNotFoundError):
            await scraper.fetch_json("https://demo.myshopify.com/products/missing.json")
