import asyncio
import logging
import time
from typing import Any

from app.cache.base import CacheBackend, build_cache_key
from app.cache.singleflight import SingleFlight
from app.core.config import Settings
from app.core.exceptions import AppError, ResourceNotFoundError, UpstreamScrapeError
from app.models.collection import PaginatedCollections
from app.models.common import ErrorDetail, ScrapeMeta
from app.models.product import (
    BatchProductItem,
    BatchProductsData,
    NormalizedProduct,
    PaginatedProducts,
)
from app.models.store import StoreProfile
from app.scraping.client import HybridScraper, ScrapeResult
from app.services.parsers.collection_parser import (
    parse_collections_from_html,
    parse_collections_from_json,
)
from app.services.parsers.product_parser import (
    parse_product_from_ajax_js,
    parse_product_from_html,
    parse_product_from_shopify_json,
)
from app.services.parsers.store_parser import parse_store_profile
from app.utils.url import (
    extract_domain,
    extract_product_target,
    normalize_store_url,
    sanitize_url,
    validate_public_hostname,
)

logger = logging.getLogger(__name__)


class ShopifyIntelligenceService:
    """High-level orchestration layer combining hybrid scraping, parsing, and caching."""

    def __init__(
        self,
        settings: Settings,
        scraper: HybridScraper,
        cache: CacheBackend,
    ) -> None:
        self._settings = settings
        self._scraper = scraper
        self._cache = cache
        self._singleflight = SingleFlight()

    async def _try_fetch_json(self, url: str) -> tuple[dict[str, Any] | None, ScrapeResult | None]:
        try:
            payload, result = await self._scraper.fetch_json(url)
            return payload, result
        except AppError as exc:
            logger.debug("Optional JSON fetch skipped for %s: %s", url, exc.code)
            return None, None

    async def _fetch_store_currency(self, base_url: str, domain: str) -> str | None:
        currency_key = build_cache_key("currency", domain)
        cached = await self._cache.get_json(currency_key)
        if isinstance(cached, dict) and cached.get("currency"):
            return str(cached["currency"])

        cart_js, _ = await self._try_fetch_json(f"{base_url}/cart.js")
        if isinstance(cart_js, dict) and cart_js.get("currency"):
            currency = str(cart_js["currency"]).upper()
            await self._cache.set_json(currency_key, {"currency": currency}, self._settings.cache_ttl_store)
            return currency
        return None

    async def get_store_intelligence(
        self,
        raw_url: str,
        refresh: bool = False,
    ) -> tuple[StoreProfile, ScrapeMeta]:
        started = time.perf_counter()
        base_url = normalize_store_url(raw_url)
        domain = extract_domain(base_url)
        cache_key = build_cache_key("store", domain)

        if not refresh:
            cached = await self._cache.get_json(cache_key)
            if cached is not None:
                profile = StoreProfile.model_validate(cached)
                elapsed_ms = int((time.perf_counter() - started) * 1000)
                return profile, ScrapeMeta(
                    source_url=base_url,
                    normalized_domain=domain,
                    cached=True,
                    cache_ttl_seconds=self._settings.cache_ttl_store,
                    scrape_strategy="cache",
                    elapsed_ms=elapsed_ms,
                )

        async def _load_store() -> tuple[StoreProfile, str]:
            await validate_public_hostname(base_url)
            homepage_res, products_out, collections_out, meta_out = await asyncio.gather(
                self._scraper.fetch(base_url, expect_json=False),
                self._try_fetch_json(f"{base_url}/products.json?limit=50"),
                self._try_fetch_json(f"{base_url}/collections.json?limit=50"),
                self._try_fetch_json(f"{base_url}/meta.json"),
                return_exceptions=True,
            )

            if isinstance(homepage_res, BaseException):
                if isinstance(homepage_res, AppError):
                    raise homepage_res
                raise UpstreamScrapeError(f"Failed to fetch storefront '{base_url}': {homepage_res}")

            products_json = products_out[0] if isinstance(products_out, tuple) else None
            collections_json = collections_out[0] if isinstance(collections_out, tuple) else None
            meta_json = meta_out[0] if isinstance(meta_out, tuple) else None

            built = parse_store_profile(
                domain=domain,
                base_url=base_url,
                final_url=homepage_res.final_url,
                html=homepage_res.text,
                headers=homepage_res.headers,
                meta_json=meta_json,
                products_json=products_json,
                collections_json=collections_json,
            )

            await self._cache.set_json(
                cache_key,
                built.model_dump(mode="json"),
                self._settings.cache_ttl_store,
            )
            if built.currency:
                await self._cache.set_json(
                    build_cache_key("currency", domain),
                    {"currency": built.currency},
                    self._settings.cache_ttl_store,
                )
            return built, homepage_res.strategy

        if refresh:
            profile, strategy = await _load_store()
        else:
            profile, strategy = await self._singleflight.do(cache_key, _load_store)

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return profile, ScrapeMeta(
            source_url=base_url,
            normalized_domain=domain,
            cached=False,
            cache_ttl_seconds=self._settings.cache_ttl_store,
            scrape_strategy=strategy,  # type: ignore[arg-type]
            elapsed_ms=elapsed_ms,
        )

    async def get_store_products(
        self,
        raw_url: str,
        page: int = 1,
        limit: int = 50,
        collection: str | None = None,
        refresh: bool = False,
    ) -> tuple[PaginatedProducts, ScrapeMeta]:
        started = time.perf_counter()
        base_url = normalize_store_url(raw_url)
        domain = extract_domain(base_url)
        collection_slug = collection.strip().strip("/") if collection else None
        cache_key = build_cache_key(
            "products",
            domain,
            collection_slug or "all",
            str(page),
            str(limit),
        )

        if not refresh:
            cached = await self._cache.get_json(cache_key)
            if cached is not None:
                data = PaginatedProducts.model_validate(cached)
                elapsed_ms = int((time.perf_counter() - started) * 1000)
                return data, ScrapeMeta(
                    source_url=base_url,
                    normalized_domain=domain,
                    cached=True,
                    cache_ttl_seconds=self._settings.cache_ttl_products,
                    scrape_strategy="cache",
                    elapsed_ms=elapsed_ms,
                )

        if collection_slug:
            feed_url = f"{base_url}/collections/{collection_slug}/products.json?limit={limit}&page={page}"
        else:
            feed_url = f"{base_url}/products.json?limit={limit}&page={page}"

        async def _load_products() -> tuple[PaginatedProducts, str]:
            await validate_public_hostname(base_url)
            payload, result = await self._scraper.fetch_json(feed_url)
            currency = await self._fetch_store_currency(base_url, domain)

            raw_products = payload.get("products")
            if not isinstance(raw_products, list):
                raise UpstreamScrapeError(f"Unexpected products feed payload from '{feed_url}'.")

            products = [
                parse_product_from_shopify_json(
                    raw=item,
                    store_domain=domain,
                    base_url=base_url,
                    currency=currency,
                )
                for item in raw_products
                if isinstance(item, dict) and item.get("handle")
            ]

            built = PaginatedProducts(
                store_domain=domain,
                page=page,
                limit=limit,
                count=len(products),
                has_more=len(products) == limit,
                collection=collection_slug,
                currency=currency,
                products=products,
            )

            await self._cache.set_json(
                cache_key,
                built.model_dump(mode="json"),
                self._settings.cache_ttl_products,
            )
            return built, result.strategy

        if refresh:
            data, strategy = await _load_products()
        else:
            data, strategy = await self._singleflight.do(cache_key, _load_products)

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return data, ScrapeMeta(
            source_url=feed_url,
            normalized_domain=domain,
            cached=False,
            cache_ttl_seconds=self._settings.cache_ttl_products,
            scrape_strategy=strategy,  # type: ignore[arg-type]
            elapsed_ms=elapsed_ms,
        )

    async def get_single_product(
        self,
        raw_url: str,
        refresh: bool = False,
    ) -> tuple[NormalizedProduct, ScrapeMeta]:
        started = time.perf_counter()
        clean_url = sanitize_url(raw_url)
        base_url, handle = extract_product_target(clean_url)
        domain = extract_domain(base_url)
        product_url = f"{base_url}/products/{handle}"
        cache_key = build_cache_key("product", domain, handle)

        if not refresh:
            cached = await self._cache.get_json(cache_key)
            if cached is not None:
                product = NormalizedProduct.model_validate(cached)
                elapsed_ms = int((time.perf_counter() - started) * 1000)
                return product, ScrapeMeta(
                    source_url=product_url,
                    normalized_domain=domain,
                    cached=True,
                    cache_ttl_seconds=self._settings.cache_ttl_product,
                    scrape_strategy="cache",
                    elapsed_ms=elapsed_ms,
                )

        async def _load_product() -> tuple[NormalizedProduct, str]:
            await validate_public_hostname(base_url)

            # Fetch .json and .js concurrently so decimal pricing/timestamps merge with live variant availability.
            json_task = self._scraper.fetch_json(f"{product_url}.json")
            ajax_task = self._try_fetch_json(f"{product_url}.js")
            currency_task = self._fetch_store_currency(base_url, domain)
            json_out, ajax_out, currency_out = await asyncio.gather(
                json_task,
                ajax_task,
                currency_task,
                return_exceptions=True,
            )

            currency = currency_out if isinstance(currency_out, str) else None
            ajax_payload = ajax_out[0] if isinstance(ajax_out, tuple) else None
            ajax_result = ajax_out[1] if isinstance(ajax_out, tuple) else None

            built: NormalizedProduct | None = None
            strat = "curl_cffi"

            if isinstance(json_out, tuple):
                json_payload, json_result = json_out
                strat = json_result.strategy
                raw_product = json_payload.get("product")
                if isinstance(raw_product, dict):
                    built = parse_product_from_shopify_json(
                        raw=raw_product,
                        store_domain=domain,
                        base_url=base_url,
                        currency=currency,
                        ajax_js=ajax_payload,
                    )
            elif isinstance(json_out, ResourceNotFoundError) and ajax_payload is None:
                raise json_out

            if built is None and isinstance(ajax_payload, dict) and ajax_payload.get("handle"):
                strat = ajax_result.strategy if ajax_result else strat
                built = parse_product_from_ajax_js(
                    raw=ajax_payload,
                    store_domain=domain,
                    base_url=base_url,
                    currency=currency,
                )

            if built is None:
                html_res = await self._scraper.fetch(product_url, expect_json=False)
                strat = html_res.strategy
                if html_res.status_code == 404:
                    raise ResourceNotFoundError(f"Product not found at '{product_url}'.")
                built = parse_product_from_html(
                    html=html_res.text,
                    handle=handle,
                    store_domain=domain,
                    base_url=base_url,
                )
                if built is None:
                    raise UpstreamScrapeError(
                        f"Could not extract structured product data from '{product_url}'."
                    )

            await self._cache.set_json(
                cache_key,
                built.model_dump(mode="json"),
                self._settings.cache_ttl_product,
            )
            return built, strat

        if refresh:
            product, strategy = await _load_product()
        else:
            product, strategy = await self._singleflight.do(cache_key, _load_product)

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return product, ScrapeMeta(
            source_url=product_url,
            normalized_domain=domain,
            cached=False,
            cache_ttl_seconds=self._settings.cache_ttl_product,
            scrape_strategy=strategy,  # type: ignore[arg-type]
            elapsed_ms=elapsed_ms,
        )

    async def get_store_collections(
        self,
        raw_url: str,
        page: int = 1,
        limit: int = 50,
        refresh: bool = False,
    ) -> tuple[PaginatedCollections, ScrapeMeta]:
        started = time.perf_counter()
        base_url = normalize_store_url(raw_url)
        domain = extract_domain(base_url)
        cache_key = build_cache_key("collections", domain, str(page), str(limit))

        if not refresh:
            cached = await self._cache.get_json(cache_key)
            if cached is not None:
                data = PaginatedCollections.model_validate(cached)
                elapsed_ms = int((time.perf_counter() - started) * 1000)
                return data, ScrapeMeta(
                    source_url=base_url,
                    normalized_domain=domain,
                    cached=True,
                    cache_ttl_seconds=self._settings.cache_ttl_collections,
                    scrape_strategy="cache",
                    elapsed_ms=elapsed_ms,
                )

        feed_url = f"{base_url}/collections.json?limit={limit}&page={page}"

        async def _load_collections() -> tuple[PaginatedCollections, str]:
            await validate_public_hostname(base_url)
            collections_out, res = await self._try_fetch_json(feed_url)

            if collections_out is not None and res is not None:
                collections = parse_collections_from_json(collections_out, base_url=base_url)
                strat = res.strategy
            else:
                html_res = await self._scraper.fetch(f"{base_url}/collections", expect_json=False)
                collections = parse_collections_from_html(html_res.text, base_url=base_url, limit=limit)
                strat = html_res.strategy

            built = PaginatedCollections(
                store_domain=domain,
                page=page,
                limit=limit,
                count=len(collections),
                has_more=len(collections) == limit,
                collections=collections,
            )

            await self._cache.set_json(
                cache_key,
                built.model_dump(mode="json"),
                self._settings.cache_ttl_collections,
            )
            return built, strat

        if refresh:
            data, strategy = await _load_collections()
        else:
            data, strategy = await self._singleflight.do(cache_key, _load_collections)

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return data, ScrapeMeta(
            source_url=feed_url,
            normalized_domain=domain,
            cached=False,
            cache_ttl_seconds=self._settings.cache_ttl_collections,
            scrape_strategy=strategy,  # type: ignore[arg-type]
            elapsed_ms=elapsed_ms,
        )

    async def get_batch_products(
        self,
        urls: list[str],
        refresh: bool = False,
    ) -> tuple[BatchProductsData, ScrapeMeta]:
        started = time.perf_counter()
        semaphore = asyncio.Semaphore(5)

        async def _resolve(target_url: str) -> BatchProductItem:
            async with semaphore:
                try:
                    product, meta = await self.get_single_product(target_url, refresh=refresh)
                    return BatchProductItem(
                        url=target_url,
                        success=True,
                        cached=meta.cached,
                        product=product,
                    )
                except AppError as exc:
                    return BatchProductItem(
                        url=target_url,
                        success=False,
                        error=ErrorDetail(
                            code=exc.code,
                            message=exc.message,
                            details=exc.details,
                        ),
                    )
                except Exception as exc:
                    return BatchProductItem(
                        url=target_url,
                        success=False,
                        error=ErrorDetail(
                            code="INTERNAL_ERROR",
                            message=str(exc),
                        ),
                    )

        results = list(await asyncio.gather(*(_resolve(url) for url in urls)))
        succeeded = sum(1 for item in results if item.success)
        failed = len(results) - succeeded
        all_cached = bool(results) and all(item.cached for item in results if item.success)

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return (
            BatchProductsData(
                total=len(results),
                succeeded=succeeded,
                failed=failed,
                results=results,
            ),
            ScrapeMeta(
                source_url="batch",
                normalized_domain="multiple",
                cached=all_cached and failed == 0,
                cache_ttl_seconds=self._settings.cache_ttl_product,
                scrape_strategy="cache" if all_cached and failed == 0 else "curl_cffi",
                elapsed_ms=elapsed_ms,
            ),
        )
