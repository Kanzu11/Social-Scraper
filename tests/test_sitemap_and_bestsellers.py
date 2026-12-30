import json
import socket
from unittest.mock import patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.cache import MemoryCache
from app.core.config import Settings
from app.core.exceptions import UpstreamScrapeError
from app.main import create_app
from app.scraping.client import ScrapeResult
from app.services.parsers.bestsellers_parser import extract_ranked_product_handles
from app.services.parsers.sitemap_parser import (
    parse_product_sitemap_urls,
    parse_products_from_sitemap,
)
from app.services.parsers.store_parser import parse_store_profile

SITEMAP_INDEX = """<?xml version="1.0" encoding="UTF-8"?>
<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <sitemap><loc>https://demo-shop.example/sitemap_products_1.xml?from=1&amp;to=2</loc></sitemap>
  <sitemap><loc>https://demo-shop.example/sitemap_pages_1.xml</loc></sitemap>
</sitemapindex>
"""

SITEMAP_PRODUCTS = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>https://demo-shop.example/</loc></url>
  <url><loc>https://demo-shop.example/products/alpha-shoe</loc></url>
  <url><loc>https://demo-shop.example/products/beta-jacket</loc></url>
  <url><loc>https://demo-shop.example/products/gamma-cap</loc></url>
</urlset>
"""

BESTSELLERS_HTML = """
<html><body><main>
  <a href="/products/gamma-cap">Gamma Cap</a>
  <a href="/products/gamma-cap?variant=1">Gamma Cap Dup</a>
  <a href="/products/alpha-shoe">Alpha Shoe</a>
  <a href="/products/beta-jacket">Beta Jacket</a>
</main></body></html>
"""


@pytest.fixture(autouse=True)
def mock_public_dns():
    fake_dns = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
    with patch("app.utils.url.socket.getaddrinfo", return_value=fake_dns):
        yield


def test_sitemap_and_bestseller_parsers():
    children = parse_product_sitemap_urls(SITEMAP_INDEX)
    assert children == ["https://demo-shop.example/sitemap_products_1.xml?from=1&to=2"]

    pairs = parse_products_from_sitemap(SITEMAP_PRODUCTS)
    assert [handle for _, handle in pairs] == ["alpha-shoe", "beta-jacket", "gamma-cap"]

    ranked = extract_ranked_product_handles(BESTSELLERS_HTML)
    assert ranked == ["gamma-cap", "alpha-shoe", "beta-jacket"]


def test_store_parser_extracts_policies_and_frameworks():
    html = """
    <html><head>
      <script src="/_next/static/chunks/app.js"></script>
      <script>Shopify.shop = "headless.myshopify.com";</script>
      <script>window.__remixContext = {};</script>
    </head><body>
      <a href="/policies/refund-policy">Refunds</a>
      <a href="/policies/shipping-policy">Shipping</a>
      <a href="/policies/privacy-policy">Privacy</a>
      <a href="/policies/terms-of-service">Terms</a>
    </body></html>
    """
    profile = parse_store_profile(
        domain="headless.example",
        base_url="https://headless.example",
        final_url="https://headless.example/",
        html=html,
        headers={},
        total_products_count=342,
    )
    assert profile.catalog.total_products_count == 342
    assert set(profile.policy_urls.keys()) == {"refund", "shipping", "privacy", "terms"}
    slugs = {app.slug for app in profile.detected_apps}
    assert {"shopify-hydrogen", "nextjs-commerce"}.issubset(slugs)


async def test_bestsellers_ordering_and_locked_products_fallback():
    catalog = {
        "products": [
            {
                "id": 1,
                "title": "Alpha Shoe",
                "handle": "alpha-shoe",
                "variants": [{"id": 11, "price": "100.00", "available": True}],
            },
            {
                "id": 2,
                "title": "Beta Jacket",
                "handle": "beta-jacket",
                "variants": [{"id": 12, "price": "150.00", "available": True}],
            },
            {
                "id": 3,
                "title": "Gamma Cap",
                "handle": "gamma-cap",
                "variants": [{"id": 13, "price": "30.00", "available": True}],
            },
        ]
    }

    class LockedCatalogScraper:
        async def fetch(self, url: str, expect_json: bool = False) -> ScrapeResult:
            if url.endswith("/sitemap.xml"):
                body = SITEMAP_INDEX
            elif "sitemap_products_1.xml" in url:
                body = SITEMAP_PRODUCTS
            elif "sort_by=best-selling" in url:
                body = BESTSELLERS_HTML
            else:
                body = (
                    "<html><head><script>Shopify.shop='demo.myshopify.com';</script></head>"
                    "<body><a href='/policies/refund-policy'>Refund</a></body></html>"
                )
            return ScrapeResult(
                url=url,
                final_url=url,
                status_code=200,
                text=body,
                headers={"content-type": "text/html"},
                strategy="curl_cffi",
                elapsed_ms=5,
            )

        async def fetch_json(self, url: str):
            if "/products.json?" in url and "/collections/" not in url:
                raise UpstreamScrapeError("Disabled", details={"status_code": 403})
            if "/collections/all/products.json" in url:
                return catalog, ScrapeResult(
                    url=url,
                    final_url=url,
                    status_code=200,
                    text=json.dumps(catalog),
                    headers={"content-type": "application/json"},
                    strategy="curl_cffi",
                    elapsed_ms=5,
                )
            if url.endswith("/cart.js"):
                return {"currency": "USD"}, ScrapeResult(
                    url=url,
                    final_url=url,
                    status_code=200,
                    text='{"currency":"USD"}',
                    headers={"content-type": "application/json"},
                    strategy="curl_cffi",
                    elapsed_ms=3,
                )
            for item in catalog["products"]:
                if f"/products/{item['handle']}.json" in url:
                    return {"product": item}, ScrapeResult(
                        url=url,
                        final_url=url,
                        status_code=200,
                        text=json.dumps({"product": item}),
                        headers={"content-type": "application/json"},
                        strategy="curl_cffi",
                        elapsed_ms=4,
                    )
            raise UpstreamScrapeError("Unexpected")

        async def close(self) -> None:
            return None

    app = create_app(
        settings=Settings(redis_url=None, auth_required=False),
        scraper=LockedCatalogScraper(),  # type: ignore[arg-type]
        cache=MemoryCache(),
    )
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            store_resp = await client.get("/api/v1/store", params={"url": "demo-shop.example"})
            assert store_resp.status_code == 200
            assert store_resp.json()["data"]["catalog"]["total_products_count"] == 3

            # /products.json returns 403; service must fall back to sitemap + single-product hydration.
            prods_resp = await client.get("/api/v1/products", params={"url": "demo-shop.example", "limit": 10})
            assert prods_resp.status_code == 200
            assert [p["handle"] for p in prods_resp.json()["data"]["products"]] == [
                "alpha-shoe",
                "beta-jacket",
                "gamma-cap",
            ]

            best_resp = await client.get("/api/v1/bestsellers", params={"url": "demo-shop.example", "limit": 3})
            assert best_resp.status_code == 200
            assert [p["handle"] for p in best_resp.json()["data"]["products"]] == [
                "gamma-cap",
                "alpha-shoe",
                "beta-jacket",
            ]
