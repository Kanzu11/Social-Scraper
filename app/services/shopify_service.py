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
from app.services.parsers.bestsellers_parser import extract_ranked_product_handles
from app.services.parsers.collection_parser import (
    parse_collections_from_html,
    parse_collections_from_json,
)
from app.services.parsers.product_parser import (
    parse_product_from_ajax_js,
    parse_product_from_html,
    parse_product_from_shopify_json,
)
from app.services.parsers.sitemap_parser import (
    parse_product_sitemap_urls,
    parse_products_from_sitemap,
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

    async def _try_fetch_text(self, url: str) -> ScrapeResult | None:
        try:
            result = await self._scraper.fetch(url, expect_json=False)
            if result.status_code == 200:
                return result
            return None
        except AppError as exc:
            logger.debug("Optional text fetch skipped for %s: %s", url, exc.code)
            return None

    async def _count_sitemap_products(self, base_url: str) -> int | None:
        index_res = await self._try_fetch_text(f"{base_url}/sitemap.xml")
        if index_res is None:
            return None
        child_urls = parse_product_sitemap_urls(index_res.text)[:3]
        if not child_urls:
            direct = parse_products_from_sitemap(index_res.text)
            return len(direct) if direct else None
        child_results = await asyncio.gather(
            *(self._try_fetch_text(url) for url in child_urls),
            return_exceptions=True,
        )
        seen_handles: set[str] = set()
        found_any = False
        for res in child_results:
            if isinstance(res, ScrapeResult):
                pairs = parse_products_from_sitemap(res.text)
                if pairs:
                    found_any = True
                for _, handle in pairs:
                    seen_handles.add(handle.lower())
        return len(seen_handles) if found_any else None

    async def _hydrate_handles(
        self,
        base_url: str,
        handles: list[str],
        refresh: bool = False,
        concurrency: int = 4,
    ) -> list[NormalizedProduct]:
        sem = asyncio.Semaphore(concurrency)

        async def _fetch_one(handle: str) -> NormalizedProduct | None:
            async with sem:
                try:
                    product, _ = await self.get_single_product(
                        f"{base_url}/products/{handle}",
                        refresh=refresh,
                    )
                    return product
                except AppError:
                    return None

        results = await asyncio.gather(*(_fetch_one(h) for h in handles))
        return [p for p in results if p is not None]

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
            homepage_res, products_out, collections_out, meta_out, sitemap_count = await asyncio.gather(
                self._scraper.fetch(base_url, expect_json=False),
                self._try_fetch_json(f"{base_url}/products.json?limit=50"),
                self._try_fetch_json(f"{base_url}/collections.json?limit=50"),
                self._try_fetch_json(f"{base_url}/meta.json"),
                self._count_sitemap_products(base_url),
                return_exceptions=True,
            )

            if isinstance(homepage_res, BaseException):
                if isinstance(homepage_res, AppError):
                    raise homepage_res
                raise UpstreamScrapeError(f"Failed to fetch storefront '{base_url}': {homepage_res}")

            products_json = products_out[0] if isinstance(products_out, tuple) else None
            collections_json = collections_out[0] if isinstance(collections_out, tuple) else None
            meta_json = meta_out[0] if isinstance(meta_out, tuple) else None
            total_products_count = sitemap_count if isinstance(sitemap_count, int) else None

            built = parse_store_profile(
                domain=domain,
                base_url=base_url,
                final_url=homepage_res.final_url,
                html=homepage_res.text,
                headers=homepage_res.headers,
                meta_json=meta_json,
                products_json=products_json,
                collections_json=collections_json,
                total_products_count=total_products_count,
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
            currency = await self._fetch_store_currency(base_url, domain)

            try:
                payload, result = await self._scraper.fetch_json(feed_url)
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
                has_more = len(products) == limit
                strat = result.strategy
            except (ResourceNotFoundError, UpstreamScrapeError):
                logger.info("Products JSON unavailable at %s; trying sitemap/HTML fallback.", feed_url)
                discovered_handles: list[str] = []
                strat = "curl_cffi"

                if not collection_slug:
                    index_res = await self._try_fetch_text(f"{base_url}/sitemap.xml")
                    if index_res is not None:
                        strat = index_res.strategy
                        child_urls = parse_product_sitemap_urls(index_res.text)
                        if child_urls:
                            prod_sm = await self._try_fetch_text(child_urls[0])
                            if prod_sm is not None:
                                discovered_handles = [
                                    handle for _, handle in parse_products_from_sitemap(prod_sm.text)
                                ]
                        else:
                            discovered_handles = [
                                handle for _, handle in parse_products_from_sitemap(index_res.text)
                            ]

                if not discovered_handles:
                    listing_path = f"/collections/{collection_slug}" if collection_slug else "/collections/all"
                    html_res = await self._scraper.fetch(f"{base_url}{listing_path}", expect_json=False)
                    strat = html_res.strategy
                    discovered_handles = extract_ranked_product_handles(html_res.text, limit=250)

                fallback_limit = min(limit, 12)
                start = (page - 1) * fallback_limit
                page_handles = discovered_handles[start : start + fallback_limit]
                products = await self._hydrate_handles(base_url, page_handles, refresh=refresh)
                has_more = (start + fallback_limit) < len(discovered_handles)

            built = PaginatedProducts(
                store_domain=domain,
                page=page,
                limit=limit,
                count=len(products),
                has_more=has_more,
                collection=collection_slug,
                currency=currency,
                products=products,
            )

            await self._cache.set_json(
                cache_key,
                built.model_dump(mode="json"),
                self._settings.cache_ttl_products,
            )
            return built, strat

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

    async def get_best_sellers(
        self,
        raw_url: str,
        limit: int = 20,
        collection: str = "all",
        refresh: bool = False,
    ) -> tuple[PaginatedProducts, ScrapeMeta]:
        started = time.perf_counter()
        base_url = normalize_store_url(raw_url)
        domain = extract_domain(base_url)
        collection_slug = collection.strip().strip("/") or "all"
        cache_key = build_cache_key("bestsellers", domain, collection_slug, str(limit))

        if not refresh:
            cached = await self._cache.get_json(cache_key)
            if cached is not None:
                data = PaginatedProducts.model_validate(cached)
                elapsed_ms = int((time.perf_counter() - started) * 1000)
                return data, ScrapeMeta(
                    source_url=f"{base_url}/collections/{collection_slug}?sort_by=best-selling",
                    normalized_domain=domain,
                    cached=True,
                    cache_ttl_seconds=self._settings.cache_ttl_products,
                    scrape_strategy="cache",
                    elapsed_ms=elapsed_ms,
                )

        listing_url = f"{base_url}/collections/{collection_slug}?sort_by=best-selling"

        async def _load_bestsellers() -> tuple[PaginatedProducts, str]:
            await validate_public_hostname(base_url)
            html_out, json_out, currency_out = await asyncio.gather(
                self._scraper.fetch(listing_url, expect_json=False),
                self._try_fetch_json(f"{base_url}/collections/{collection_slug}/products.json?limit=250"),
                self._fetch_store_currency(base_url, domain),
                return_exceptions=True,
            )

            if isinstance(html_out, BaseException):
                if isinstance(html_out, AppError):
                    raise html_out
                raise UpstreamScrapeError(f"Failed to fetch best-sellers page '{listing_url}': {html_out}")

            currency = currency_out if isinstance(currency_out, str) else None
            ranked_handles = extract_ranked_product_handles(html_out.text, limit=limit)
            by_handle: dict[str, NormalizedProduct] = {}

            if isinstance(json_out, tuple) and isinstance(json_out[0], dict):
                for item in json_out[0].get("products") or []:
                    if isinstance(item, dict) and item.get("handle"):
                        parsed = parse_product_from_shopify_json(
                            raw=item,
                            store_domain=domain,
                            base_url=base_url,
                            currency=currency,
                        )
                        by_handle[parsed.handle.lower()] = parsed

            missing_handles = [h for h in ranked_handles if h.lower() not in by_handle]
            if missing_handles:
                hydrated = await self._hydrate_handles(base_url, missing_handles, refresh=refresh)
                for product in hydrated:
                    by_handle[product.handle.lower()] = product

            ordered = [by_handle[h.lower()] for h in ranked_handles if h.lower() in by_handle][:limit]
            built = PaginatedProducts(
                store_domain=domain,
                page=1,
                limit=limit,
                count=len(ordered),
                has_more=len(ranked_handles) > len(ordered),
                collection=collection_slug,
                currency=currency,
                products=ordered,
            )
            await self._cache.set_json(
                cache_key,
                built.model_dump(mode="json"),
                self._settings.cache_ttl_products,
            )
            return built, html_out.strategy

        if refresh:
            data, strategy = await _load_bestsellers()
        else:
            data, strategy = await self._singleflight.do(cache_key, _load_bestsellers)

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return data, ScrapeMeta(
            source_url=listing_url,
            normalized_domain=domain,
            cached=False,
            cache_ttl_seconds=self._settings.cache_ttl_products,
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
