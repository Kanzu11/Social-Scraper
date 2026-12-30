import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Literal

from app.core.config import Settings
from app.core.exceptions import ResourceNotFoundError, UpstreamScrapeError
from app.core.metrics import MetricsRegistry
from app.scraping.browser import PlaywrightBrowserClient
from app.scraping.detector import should_fallback_to_browser
from app.scraping.http_client import CurlHttpClient, RawResponse
from app.utils.url import validate_public_hostname

logger = logging.getLogger(__name__)

ScrapeStrategy = Literal["curl_cffi", "playwright"]


@dataclass(slots=True)
class ScrapeResult:
    url: str
    final_url: str
    status_code: int
    text: str
    headers: dict[str, str]
    strategy: ScrapeStrategy
    elapsed_ms: int


class HybridScraper:
    """Orchestrates curl_cffi fast path with automatic Playwright fallback."""

    def __init__(
        self,
        settings: Settings,
        http_client: CurlHttpClient | None = None,
        browser_client: PlaywrightBrowserClient | None = None,
        metrics: MetricsRegistry | None = None,
    ) -> None:
        self._settings = settings
        self._http_client = http_client or CurlHttpClient(settings)
        self._browser_client = browser_client or PlaywrightBrowserClient(settings)
        self._metrics = metrics

    async def fetch(self, url: str, expect_json: bool = False) -> ScrapeResult:
        started = time.perf_counter()
        await validate_public_hostname(url)

        raw: RawResponse = await self._http_client.fetch(url, expect_json=expect_json)
        strategy: ScrapeStrategy = "curl_cffi"

        fallback, reason = should_fallback_to_browser(
            status_code=raw.status_code,
            content_type=raw.headers.get("content-type", ""),
            text=raw.text,
            expect_json=expect_json,
            headers=raw.headers,
        )

        if fallback:
            if not self._settings.playwright_enabled:
                logger.warning(
                    "Fast path triggered fallback (%s) for %s, but Playwright is disabled.",
                    reason,
                    url,
                )
            else:
                logger.info(
                    "Falling back to Playwright for %s (reason=%s, status=%s)",
                    url,
                    reason,
                    raw.status_code,
                )
                raw = await self._browser_client.fetch(url, expect_json=expect_json)
                strategy = "playwright"

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        if self._metrics is not None:
            self._metrics.record_scrape(strategy, raw.status_code)
        return ScrapeResult(
            url=raw.url,
            final_url=raw.final_url,
            status_code=raw.status_code,
            text=raw.text,
            headers=raw.headers,
            strategy=strategy,
            elapsed_ms=elapsed_ms,
        )

    async def fetch_json(self, url: str) -> tuple[dict[str, Any], ScrapeResult]:
        result = await self.fetch(url, expect_json=True)
        if result.status_code == 404:
            raise ResourceNotFoundError(f"Resource not found at '{url}'.")
        if result.status_code >= 400:
            raise UpstreamScrapeError(
                f"Upstream JSON endpoint returned HTTP {result.status_code}.",
                details={"url": url, "status_code": result.status_code},
            )
        try:
            payload = json.loads(result.text)
        except json.JSONDecodeError as exc:
            raise UpstreamScrapeError(
                f"Upstream endpoint '{url}' did not return valid JSON.",
                details={"url": url, "strategy": result.strategy},
            ) from exc
        if not isinstance(payload, dict):
            raise UpstreamScrapeError(
                f"Unexpected JSON payload type from '{url}'.",
                details={"type": type(payload).__name__},
            )
        return payload, result

    async def close(self) -> None:
        await self._http_client.close()
        await self._browser_client.close()
