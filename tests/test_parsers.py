import pytest

from app.core.exceptions import NotShopifyStoreError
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

SAMPLE_STORE_HTML = """
<!DOCTYPE html>
<html lang="en">
<head>
  <title>Apex Gear - Performance Apparel</title>
  <meta name="description" content="Technical running apparel built for distance." />
  <meta property="og:site_name" content="Apex Gear" />
  <link rel="icon" href="//cdn.shopify.com/s/files/1/favicon.png" />
  <script src="https://static.klaviyo.com/onsite/js/klaviyo.js"></script>
  <script src="https://cdn.judge.me/widget.js"></script>
  <script src="https://connect.facebook.net/en_US/fbevents.js"></script>
  <script src="https://config.gorgias.chat/gorgias-chat-bundle.js"></script>
  <script>
    Shopify.shop = "apex-gear-demo.myshopify.com";
    Shopify.theme = {"name": "Dawn", "id": 123456, "theme_store_id": 887, "role": "main"};
    Shopify.currency = {"active": "USD", "rate": "1.0"};
    Shopify.country = "US";
    Shopify.locale = "en";
    var ShopifyAnalytics = {"meta": {"page": {}}, "shopId": 987654321};
  </script>
</head>
<body>
  <header>
    <img class="site-logo" src="//cdn.shopify.com/s/files/1/logo@2x.png" alt="Apex Gear Logo" />
  </header>
  <footer>
    <a href="mailto:support@apexgear.example">Email Us</a>
    <a href="mailto:bad@sentry.io">Ignore Sentry</a>
    <img src="banner@2x.png" />
    <a href="tel:+1-555-234-5678">Call</a>
    <a href="https://www.instagram.com/apexgear/">Instagram</a>
    <a href="https://www.tiktok.com/@apexgear">TikTok</a>
    <a href="https://twitter.com/intent/tweet?text=hi">Share</a>
    <a href="https://x.com/apexgear">X</a>
  </footer>
</body>
</html>
"""


def test_parse_store_profile_extracts_metadata_contacts_and_apps():
    products_json = {
        "products": [
            {
                "id": 1,
                "title": "Trail Jacket",
                "handle": "trail-jacket",
                "vendor": "Apex",
                "product_type": "Outerwear",
                "images": [{"src": "//cdn.shopify.com/jacket.jpg"}],
                "variants": [{"price": "129.99", "available": True}],
            },
            {
                "id": 2,
                "title": "Pace Cap",
                "handle": "pace-cap",
                "vendor": "Apex",
                "product_type": "Accessories",
                "images": [{"src": "https://cdn.shopify.com/cap.jpg"}],
                "variants": [{"price": "34.00", "available": False}],
            },
        ]
    }
    collections_json = {"collections": [{"id": 10, "handle": "running", "title": "Running"}]}

    profile = parse_store_profile(
        domain="apexgear.example",
        base_url="https://apexgear.example",
        final_url="https://apexgear.example/",
        html=SAMPLE_STORE_HTML,
        headers={"x-shopid": "987654321"},
        products_json=products_json,
        collections_json=collections_json,
    )

    assert profile.is_shopify is True
    assert profile.myshopify_domain == "apex-gear-demo.myshopify.com"
    assert profile.shop_id == "987654321"
    assert profile.name == "Apex Gear"
    assert profile.currency == "USD"
    assert profile.country == "US"
    assert profile.theme.name == "Dawn"
    assert profile.theme.theme_store_id == 887
    assert profile.logo_url == "https://cdn.shopify.com/s/files/1/logo@2x.png"
    assert profile.favicon_url == "https://cdn.shopify.com/s/files/1/favicon.png"
    assert profile.contact_emails == ["support@apexgear.example"]
    assert profile.phone_numbers == ["+1-555-234-5678"]
    assert profile.social_links.instagram == "https://instagram.com/apexgear"
    assert profile.social_links.tiktok == "https://tiktok.com/@apexgear"
    assert profile.social_links.twitter == "https://x.com/apexgear"

    app_slugs = {app.slug for app in profile.detected_apps}
    assert {"klaviyo", "judgeme", "meta-pixel", "gorgias"}.issubset(app_slugs)

    assert profile.catalog.sampled_products_count == 2
    assert profile.catalog.collections_count == 1
    assert profile.catalog.in_stock_ratio == 0.5
    assert profile.catalog.price_range.min == 34.0
    assert profile.catalog.price_range.max == 129.99


def test_parse_store_profile_rejects_non_shopify_html():
    html = "<html><head><title>Plain Blog</title></head><body><p>Hello world</p></body></html>"
    with pytest.raises(NotShopifyStoreError):
        parse_store_profile(
            domain="blog.example",
            base_url="https://blog.example",
            final_url="https://blog.example/",
            html=html,
            headers={},
        )


def test_parse_product_from_shopify_json_merges_ajax_availability():
    raw_json = {
        "id": 1001,
        "title": "Cloud Runner",
        "handle": "cloud-runner",
        "vendor": "Apex",
        "product_type": "Footwear",
        "body_html": "<p>Lightweight <strong>running</strong> shoe.</p>",
        "tags": "running, new, waterproof",
        "options": [{"name": "Size", "position": 1, "values": ["9", "10"]}],
        "images": [{"id": 500, "src": "//cdn.shopify.com/runner.jpg", "position": 1}],
        "variants": [
            {
                "id": 2001,
                "title": "9",
                "sku": "CR-9",
                "price": "80.00",
                "compare_at_price": "100.00",
                "image_id": 500,
                "option1": "9",
            },
            {
                "id": 2002,
                "title": "10",
                "sku": "CR-10",
                "price": "80.00",
                "compare_at_price": None,
                "option1": "10",
            },
        ],
    }
    ajax_js = {
        "available": True,
        "variants": [
            {"id": 2001, "price": 8000, "compare_at_price": 10000, "available": False},
            {"id": 2002, "price": 8000, "compare_at_price": None, "available": True},
        ],
    }

    product = parse_product_from_shopify_json(
        raw=raw_json,
        store_domain="apexgear.example",
        base_url="https://apexgear.example",
        currency="USD",
        ajax_js=ajax_js,
    )

    assert product.extraction_source == "shopify_json"
    assert product.price_min == 80.0
    assert product.compare_at_price_max == 100.0
    assert product.max_discount_percent == 20.0
    assert product.description_text == "Lightweight running shoe."
    assert product.tags == ["running", "new", "waterproof"]
    assert product.featured_image == "https://cdn.shopify.com/runner.jpg"
    assert product.variants[0].available is False
    assert product.variants[1].available is True
    assert product.variants[0].image_url == "https://cdn.shopify.com/runner.jpg"
    assert product.available is True


def test_parse_product_from_ajax_js_converts_cents():
    ajax_js = {
        "id": 42,
        "title": "Merino Beanie",
        "handle": "merino-beanie",
        "vendor": "Apex",
        "type": "Hats",
        "description": "<p>Warm knit beanie.</p>",
        "tags": ["winter", "merino"],
        "available": True,
        "images": ["//cdn.shopify.com/beanie.jpg"],
        "variants": [
            {"id": 1, "title": "Black", "price": 4999, "compare_at_price": 6500, "available": True}
        ],
    }
    product = parse_product_from_ajax_js(
        raw=ajax_js,
        store_domain="apexgear.example",
        base_url="https://apexgear.example",
        currency="USD",
    )
    assert product.extraction_source == "shopify_ajax_js"
    assert product.price_min == 49.99
    assert product.compare_at_price_min == 65.0
    assert product.max_discount_percent == 23.09
    assert product.featured_image == "https://cdn.shopify.com/beanie.jpg"


def test_parse_product_from_html_json_ld_graph():
    html = """
    <html><head>
      <script type="application/ld+json">
      {
        "@context": "https://schema.org",
        "@graph": [
          {"@type": "Organization", "name": "Apex"},
          {
            "@type": "Product",
            "name": "LD Windbreaker",
            "description": "<p>Packable shell.</p>",
            "brand": {"name": "Apex"},
            "image": ["//cdn.shopify.com/wind.jpg"],
            "offers": {
              "@type": "Offer",
              "price": "149.50",
              "priceCurrency": "EUR",
              "availability": "https://schema.org/InStock"
            }
          }
        ]
      }
      </script>
    </head><body></body></html>
    """
    product = parse_product_from_html(
        html=html,
        handle="ld-windbreaker",
        store_domain="apexgear.example",
        base_url="https://apexgear.example",
    )
    assert product is not None
    assert product.extraction_source == "json_ld"
    assert product.title == "LD Windbreaker"
    assert product.currency == "EUR"
    assert product.price_min == 149.5
    assert product.available is True


def test_parse_product_from_html_opengraph_fallback():
    html = """
    <html><head>
      <meta property="og:title" content="OG Bottle" />
      <meta property="og:description" content="Insulated steel bottle" />
      <meta property="og:image" content="//cdn.shopify.com/bottle.jpg" />
      <meta property="product:price:amount" content="29.00" />
      <meta property="product:price:currency" content="USD" />
      <meta property="product:availability" content="in stock" />
    </head><body></body></html>
    """
    product = parse_product_from_html(
        html=html,
        handle="og-bottle",
        store_domain="apexgear.example",
        base_url="https://apexgear.example",
    )
    assert product is not None
    assert product.extraction_source == "dom_fallback"
    assert product.price_min == 29.0
    assert product.currency == "USD"
    assert product.featured_image == "https://cdn.shopify.com/bottle.jpg"


def test_parse_collections_json_and_html():
    payload = {
        "collections": [
            {
                "id": 1,
                "title": "Best Sellers",
                "handle": "best-sellers",
                "body_html": "<p>Top items.</p>",
                "products_count": 24,
                "image": {"src": "//cdn.shopify.com/col.jpg"},
            }
        ]
    }
    cols = parse_collections_from_json(payload, "https://apexgear.example")
    assert len(cols) == 1
    assert cols[0].handle == "best-sellers"
    assert cols[0].description_text == "Top items."
    assert cols[0].image_url == "https://cdn.shopify.com/col.jpg"

    html = '<nav><a href="/collections/all">All</a><a href="/collections/new-arrivals">New Arrivals</a></nav>'
    fallback_cols = parse_collections_from_html(html, "https://apexgear.example")
    assert len(fallback_cols) == 1
    assert fallback_cols[0].handle == "new-arrivals"
