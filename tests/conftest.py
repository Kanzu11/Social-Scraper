import json
from typing import Any

import pytest

from app.core.exceptions import ResourceNotFoundError
from app.scraping.client import ScrapeResult

STORE_HTML = """
<!DOCTYPE html>
<html lang="en">
<head>
  <title>Demo Outfitters</title>
  <meta property="og:site_name" content="Demo Outfitters" />
  <meta name="description" content="Modern everyday essentials." />
  <script src="https://static.klaviyo.com/onsite/js/klaviyo.js"></script>
  <script>
    Shopify.shop = "demo-outfitters.myshopify.com";
    Shopify.theme = {"name": "Horizon", "id": 555, "theme_store_id": 1234, "role": "main"};
    Shopify.currency = {"active": "USD"};
    Shopify.country = "US";
    Shopify.locale = "en";
  </script>
</head>
<body>
  <a href="mailto:hello@demo-outfitters.com">Contact</a>
  <a href="https://instagram.com/demooutfitters">IG</a>
</body>
</html>
"""

PRODUCTS_PAYLOAD: dict[str, Any] = {
    "products": [
        {
            "id": 101,
            "title": "Everyday Tee",
            "handle": "everyday-tee",
            "vendor": "Demo Outfitters",
            "product_type": "Apparel",
            "body_html": "<p>Soft organic cotton tee.</p>",
            "tags": "cotton, tee",
            "images": [{"id": 1, "src": "//cdn.shopify.com/tee.jpg", "position": 1}],
            "options": [{"name": "Size", "position": 1, "values": ["M", "L"]}],
            "variants": [
                {"id": 1001, "title": "M", "price": "32.00", "compare_at_price": "40.00", "available": True},
                {"id": 1002, "title": "L", "price": "32.00", "compare_at_price": None, "available": False},
            ],
        }
    ]
}

SINGLE_PRODUCT_JSON: dict[str, Any] = {"product": PRODUCTS_PAYLOAD["products"][0]}

SINGLE_PRODUCT_JS: dict[str, Any] = {
    "id": 101,
    "title": "Everyday Tee",
    "handle": "everyday-tee",
    "available": True,
    "variants": [
        {"id": 1001, "price": 3200, "compare_at_price": 4000, "available": True},
        {"id": 1002, "price": 3200, "compare_at_price": None, "available": False},
    ],
}

COLLECTIONS_PAYLOAD: dict[str, Any] = {
    "collections": [
        {
            "id": 11,
            "title": "Bestsellers",
            "handle": "bestsellers",
            "body_html": "<p>Most loved styles.</p>",
            "products_count": 12,
            "image": {"src": "//cdn.shopify.com/best.jpg"},
        }
    ]
}


class FakeHybridScraper:
    """In-memory mock scraper routing Shopify URLs without network access."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def fetch(self, url: str, expect_json: bool = False) -> ScrapeResult:
        self.calls.append(url)
        if "not-shopify.example" in url:
            return ScrapeResult(
                url=url,
                final_url=url,
                status_code=200,
                text="<html><head><title>Plain Site</title></head><body><p>Not Shopify.</p></body></html>",
                headers={"content-type": "text/html"},
                strategy="curl_cffi",
                elapsed_ms=5,
            )
        return ScrapeResult(
            url=url,
            final_url=url,
            status_code=200,
            text=STORE_HTML,
            headers={"content-type": "text/html", "x-shopid": "112233"},
            strategy="curl_cffi",
            elapsed_ms=8,
        )

    async def fetch_json(self, url: str) -> tuple[dict[str, Any], ScrapeResult]:
        self.calls.append(url)
        if "not-shopify.example" in url or "missing-item" in url:
            raise ResourceNotFoundError(f"Not found: {url}")
        if url.endswith("/cart.js"):
            payload: dict[str, Any] = {"currency": "USD"}
        elif url.endswith("/meta.json"):
            payload = {"myshopify_domain": "demo-outfitters.myshopify.com", "currency": "USD", "country": "US"}
        elif "collections.json" in url:
            payload = COLLECTIONS_PAYLOAD
        elif "products.json" in url:
            payload = PRODUCTS_PAYLOAD
        elif url.endswith(".json"):
            payload = SINGLE_PRODUCT_JSON
        elif url.endswith(".js"):
            payload = SINGLE_PRODUCT_JS
        else:
            raise ResourceNotFoundError(f"Unexpected URL: {url}")

        return payload, ScrapeResult(
            url=url,
            final_url=url,
            status_code=200,
            text=json.dumps(payload),
            headers={"content-type": "application/json"},
            strategy="curl_cffi",
            elapsed_ms=6,
        )

    async def close(self) -> None:
        return None


@pytest.fixture
def fake_scraper() -> FakeHybridScraper:
    return FakeHybridScraper()
