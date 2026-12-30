import asyncio
import logging
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin

from curl_cffi.requests import AsyncSession
from curl_cffi.requests.exceptions import RequestException, Timeout

from app.core.config import Settings
from app.core.exceptions import UpstreamScrapeError, UpstreamTimeoutError
from app.scraping.detector import should_fallback_to_browser
from app.scraping.proxy import ProxyRotator
from app.utils.url import validate_public_hostname

logger = logging.getLogger(__name__)

_RETRYABLE_STATUS_CODES = {502, 503, 504}
_PROXY_UNHEALTHY_STATUS_CODES = {403, 429, 502, 503, 504}
_REDIRECT_STATUS_CODES = {301, 302, 303, 307, 308}
_MAX_REDIRECTS = 6


@dataclass(slots=True)
class RawResponse:
    url: str
    final_url: str
    status_code: int
    text: str
    headers: dict[str, str]


class CurlHttpClient:
    """Fast-path async HTTP client using curl_cffi with browser TLS impersonation."""

    def __init__(
        self,
        settings: Settings,
        proxy_rotator: ProxyRotator | None = None,
    ) -> None:
        self._settings = settings
        self._proxy_rotator = proxy_rotator or ProxyRotator(
            settings.parsed_proxy_urls,
            cooldown_seconds=settings.proxy_cooldown_seconds,
        )
        self._session: AsyncSession[Any] | None = None
        self._lock = asyncio.Lock()

    async def _get_session(self) -> AsyncSession[Any]:
        if self._session is not None:
            return self._session
        async with self._lock:
            if self._session is None:
                self._session = AsyncSession(
                    impersonate=self._settings.scraper_impersonate,
                    timeout=self._settings.scraper_timeout_seconds,
                )
        return self._session

    @staticmethod
    def _build_headers(expect_json: bool) -> dict[str, str]:
        if expect_json:
            return {
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "en-US,en;q=0.9",
                "Cache-Control": "no-cache",
            }
        return {
            "Accept": (
                "text/html,application/xhtml+xml,application/xml;q=0.9,"
                "image/avif,image/webp,*/*;q=0.8"
            ),
            "Accept-Language": "en-US,en;q=0.9",
            "Upgrade-Insecure-Requests": "1",
            "Cache-Control": "no-cache",
        }

    def _normalize_headers(self, raw_headers: Any) -> dict[str, str]:
        return {str(k).lower(): str(v) for k, v in dict(raw_headers).items()}

    async def fetch(self, url: str, expect_json: bool = False) -> RawResponse:
        session = await self._get_session()
        headers = self._build_headers(expect_json)
        max_attempts = max(1, self._settings.scraper_max_retries + 1)
        last_error: Exception | None = None

        for attempt in range(1, max_attempts + 1):
            selected_proxy = self._proxy_rotator.next_proxy()
            req_kwargs: dict[str, Any] = {
                "headers": headers,
                "allow_redirects": False,
            }
            if selected_proxy:
                req_kwargs["proxy"] = selected_proxy

            current_url = url
            hops = 0
            response = None
            resp_headers: dict[str, str] = {}

            try:
                while True:
                    response = await session.get(current_url, **req_kwargs)
                    resp_headers = self._normalize_headers(response.headers)
                    location = resp_headers.get("location")
                    if response.status_code in _REDIRECT_STATUS_CODES and location:
                        if hops >= _MAX_REDIRECTS:
                            raise UpstreamScrapeError(
                                f"Exceeded maximum redirects ({_MAX_REDIRECTS}) fetching '{url}'."
                            )
                        next_url = urljoin(current_url, location.strip())
                        await validate_public_hostname(next_url)
                        current_url = next_url
                        hops += 1
                        continue
                    break
            except Timeout as exc:
                self._proxy_rotator.mark_unhealthy(selected_proxy)
                last_error = exc
                if attempt < max_attempts:
                    await asyncio.sleep(0.35 * (2 ** (attempt - 1)))
                    continue
                raise UpstreamTimeoutError(
                    f"Timed out fetching '{url}' after {self._settings.scraper_timeout_seconds}s."
                ) from exc
            except RequestException as exc:
                self._proxy_rotator.mark_unhealthy(selected_proxy)
                last_error = exc
                if attempt < max_attempts:
                    await asyncio.sleep(0.35 * (2 ** (attempt - 1)))
                    continue
                raise UpstreamScrapeError(
                    f"Network error while fetching '{url}': {exc}"
                ) from exc

            final_url = current_url
            content = response.content or b""
            if len(content) > self._settings.scraper_max_response_bytes:
                raise UpstreamScrapeError(
                    f"Upstream response from '{final_url}' exceeded max size limit."
                )

            if response.status_code in _PROXY_UNHEALTHY_STATUS_CODES:
                self._proxy_rotator.mark_unhealthy(selected_proxy)

            content_type = resp_headers.get("content-type", "")
            text = response.text

            should_fallback, _ = should_fallback_to_browser(
                status_code=response.status_code,
                content_type=content_type,
                text=text,
                expect_json=expect_json,
                headers=resp_headers,
            )
            if (
                response.status_code in _RETRYABLE_STATUS_CODES
                and not should_fallback
                and attempt < max_attempts
            ):
                logger.debug(
                    "Retrying %s (status=%s, attempt=%s/%s)",
                    url,
                    response.status_code,
                    attempt,
                    max_attempts,
                )
                await asyncio.sleep(0.35 * (2 ** (attempt - 1)))
                continue

            return RawResponse(
                url=url,
                final_url=final_url,
                status_code=int(response.status_code),
                text=text,
                headers=resp_headers,
            )

        raise UpstreamScrapeError(
            f"Failed to fetch '{url}' after {max_attempts} attempts: {last_error}"
        )

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None
