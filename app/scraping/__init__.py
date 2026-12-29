"""Hybrid scraping engine: curl_cffi fast path with Playwright Chromium fallback."""

from app.scraping.browser import PlaywrightBrowserClient
from app.scraping.client import HybridScraper, RawResponse, ScrapeResult
from app.scraping.detector import should_fallback_to_browser
from app.scraping.http_client import CurlHttpClient

__all__ = [
    "CurlHttpClient",
    "HybridScraper",
    "PlaywrightBrowserClient",
    "RawResponse",
    "ScrapeResult",
    "should_fallback_to_browser",
]
