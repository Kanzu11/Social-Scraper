import asyncio
import logging
from typing import Any
from urllib.parse import urlparse

from app.core.config import Settings
from app.core.exceptions import (
    InvalidUrlError,
    SSRFBlockedError,
    UpstreamScrapeError,
    UpstreamTimeoutError,
)
from app.scraping.http_client import RawResponse
from app.scraping.proxy import ProxyRotator
from app.utils.url import validate_public_hostname

logger = logging.getLogger(__name__)

_BLOCKED_RESOURCE_TYPES = {"image", "media", "font"}
_BLOCKED_DOMAIN_SUBSTRINGS = (
    "doubleclick.net",
    "googlesyndication.com",
    "vimeo.com",
    "youtube.com/embed",
)
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


class PlaywrightBrowserClient:
    """Lazy async Chromium fallback client with bounded concurrency."""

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
        self._playwright: Any = None
        self._browser: Any = None
        self._startup_lock = asyncio.Lock()
        self._semaphore = asyncio.Semaphore(settings.playwright_max_concurrency)

    def _is_browser_alive(self) -> bool:
        if self._browser is None:
            return False
        is_connected = getattr(self._browser, "is_connected", None)
        if callable(is_connected):
            try:
                return bool(is_connected())
            except Exception:
                return False
        return True

    async def _ensure_browser(self) -> Any:
        if self._is_browser_alive():
            return self._browser
        async with self._startup_lock:
            if self._is_browser_alive():
                return self._browser
            if self._browser is not None or self._playwright is not None:
                logger.warning("Playwright Chromium disconnected; relaunching browser.")
                try:
                    await self.close()
                except Exception:
                    self._browser = None
                    self._playwright = None

            try:
                from playwright.async_api import async_playwright
            except ImportError as exc:
                raise UpstreamScrapeError(
                    "Playwright is not installed in this environment."
                ) from exc

            try:
                self._playwright = await async_playwright().start()
                launch_kwargs: dict[str, Any] = {
                    "headless": True,
                    "args": [
                        "--disable-blink-features=AutomationControlled",
                        "--disable-dev-shm-usage",
                        "--no-sandbox",
                    ],
                }
                if self._proxy_rotator.has_proxies:
                    launch_kwargs["proxy"] = {"server": "per-context"}
                self._browser = await self._playwright.chromium.launch(**launch_kwargs)
                logger.info("Initialized Playwright Chromium fallback browser.")
            except Exception as exc:
                await self.close()
                raise UpstreamScrapeError(
                    f"Failed to launch Playwright Chromium fallback: {exc}"
                ) from exc
        return self._browser

    async def fetch(self, url: str, expect_json: bool = False) -> RawResponse:
        browser = await self._ensure_browser()
        timeout_ms = self._settings.playwright_timeout_ms
        validated_hosts: set[str] = set()
        blocked_ssrf_error: list[SSRFBlockedError | InvalidUrlError] = []

        async def _route_handler(route: Any) -> None:
            request = route.request
            if request.resource_type in _BLOCKED_RESOURCE_TYPES:
                await route.abort()
                return
            req_url = request.url
            req_url_lower = req_url.lower()
            if any(domain in req_url_lower for domain in _BLOCKED_DOMAIN_SUBSTRINGS):
                await route.abort()
                return
            if req_url_lower.startswith(("http://", "https://")):
                host = (urlparse(req_url).hostname or "").lower()
                if host and host not in validated_hosts:
                    try:
                        await validate_public_hostname(req_url)
                        validated_hosts.add(host)
                    except (SSRFBlockedError, InvalidUrlError) as exc:
                        if request.is_navigation_request():
                            blocked_ssrf_error.append(exc)
                        await route.abort("accessdenied")
                        return
            await route.continue_()

        async with self._semaphore:
            selected_proxy = self._proxy_rotator.next_proxy()
            context_kwargs: dict[str, Any] = {
                "user_agent": _USER_AGENT,
                "viewport": {"width": 1366, "height": 768},
                "locale": "en-US",
                "java_script_enabled": True,
            }
            if selected_proxy:
                context_kwargs["proxy"] = {"server": selected_proxy}
            context = await browser.new_context(**context_kwargs)
            page = await context.new_page()
            try:
                await page.route("**/*", _route_handler)
                response = await page.goto(
                    url,
                    wait_until="domcontentloaded",
                    timeout=timeout_ms,
                )
                if blocked_ssrf_error:
                    raise blocked_ssrf_error[0]

                try:
                    title = (await page.title()).lower()
                    if "just a moment" in title or "checking your browser" in title:
                        await page.wait_for_timeout(4500)
                except Exception:
                    pass

                final_url = page.url or url
                if final_url != url:
                    await validate_public_hostname(final_url)

                status_code = int(response.status) if response is not None else 200
                if status_code in (403, 429):
                    self._proxy_rotator.mark_unhealthy(selected_proxy)
                resp_headers = (
                    {str(k).lower(): str(v) for k, v in (await response.all_headers()).items()}
                    if response is not None
                    else {}
                )

                if expect_json:
                    text = ""
                    if response is not None:
                        try:
                            text = await response.text()
                        except Exception:
                            text = ""
                    if not text or text.lstrip().startswith("<"):
                        text = await page.evaluate("() => document.body ? document.body.innerText : ''")
                else:
                    text = await page.content()

                return RawResponse(
                    url=url,
                    final_url=final_url,
                    status_code=status_code,
                    text=text,
                    headers=resp_headers,
                )
            except (SSRFBlockedError, InvalidUrlError):
                raise
            except TimeoutError as exc:
                self._proxy_rotator.mark_unhealthy(selected_proxy)
                if blocked_ssrf_error:
                    raise blocked_ssrf_error[0] from exc
                raise UpstreamTimeoutError(
                    f"Playwright timed out rendering '{url}' after {timeout_ms}ms."
                ) from exc
            except Exception as exc:
                self._proxy_rotator.mark_unhealthy(selected_proxy)
                if blocked_ssrf_error:
                    raise blocked_ssrf_error[0] from exc
                if exc.__class__.__name__ == "TimeoutError":
                    raise UpstreamTimeoutError(
                        f"Playwright timed out rendering '{url}' after {timeout_ms}ms."
                    ) from exc
                raise UpstreamScrapeError(
                    f"Playwright failed rendering '{url}': {exc}"
                ) from exc
            finally:
                await context.close()

    async def close(self) -> None:
        if self._browser is not None:
            try:
                await self._browser.close()
            finally:
                self._browser = None
        if self._playwright is not None:
            try:
                await self._playwright.stop()
            finally:
                self._playwright = None
