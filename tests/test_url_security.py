import socket
from unittest.mock import patch

import pytest

from app.core.exceptions import InvalidUrlError, SSRFBlockedError
from app.utils.url import (
    extract_collection_handle,
    extract_product_target,
    normalize_media_url,
    normalize_store_url,
    sanitize_url,
    validate_public_hostname,
)


def test_normalize_store_url_bare_domain():
    assert normalize_store_url("allbirds.com") == "https://allbirds.com"
    assert normalize_store_url("https://AllBirds.com:443/collections/all") == "https://allbirds.com"
    assert normalize_store_url("http://example-shop.myshopify.com:80/") == "http://example-shop.myshopify.com"


def test_normalize_store_url_rejects_bad_inputs():
    with pytest.raises(InvalidUrlError):
        normalize_store_url("")
    with pytest.raises(InvalidUrlError):
        normalize_store_url("ftp://example.com")
    with pytest.raises(InvalidUrlError):
        normalize_store_url("https://user:pass@example.com")


def test_extract_product_target_variants():
    assert extract_product_target(
        "https://store.example.com/products/mens-wool-runner?variant=123"
    ) == ("https://store.example.com", "mens-wool-runner")

    assert extract_product_target(
        "https://store.example.com/en-us/collections/featured/products/classic-tee"
    ) == ("https://store.example.com", "classic-tee")

    assert extract_product_target(
        "store.example.com/products/demo-item.json"
    ) == ("https://store.example.com", "demo-item")


def test_extract_product_target_invalid_path():
    with pytest.raises(InvalidUrlError):
        extract_product_target("https://store.example.com/collections/all")


def test_extract_collection_handle():
    assert extract_collection_handle("https://shop.com/collections/best-sellers") == "best-sellers"
    assert extract_collection_handle("https://shop.com/en/collections/shoes/products/x") == "shoes"
    assert extract_collection_handle("https://shop.com/products/x") is None


def test_sanitize_url_strips_tracking_params():
    raw = "https://shop.com/products/item?utm_source=ig&fbclid=abc&variant=42&_pos=1#reviews"
    assert sanitize_url(raw) == "https://shop.com/products/item"
    assert sanitize_url(raw, keep_variant=True) == "https://shop.com/products/item?variant=42"


def test_normalize_media_url():
    assert normalize_media_url("//cdn.shopify.com/img.jpg") == "https://cdn.shopify.com/img.jpg"
    assert normalize_media_url("https://cdn.shopify.com/img.jpg") == "https://cdn.shopify.com/img.jpg"
    assert normalize_media_url("") is None


@pytest.mark.parametrize(
    "blocked",
    [
        "http://localhost/admin",
        "http://127.0.0.1:8000/health",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.15/internal",
        "http://192.168.1.1/",
        "http://[::1]/",
        "http://service.internal/",
    ],
)
async def test_validate_public_hostname_blocks_private_targets(blocked: str):
    with pytest.raises(SSRFBlockedError):
        await validate_public_hostname(blocked)


async def test_validate_public_hostname_blocks_dns_rebinding_private_ip():
    fake_dns = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.20.30.40", 0))]
    with patch("app.utils.url.socket.getaddrinfo", return_value=fake_dns):
        with pytest.raises(SSRFBlockedError):
            await validate_public_hostname("https://sneaky-shop.com")


async def test_validate_public_hostname_allows_public_ip():
    fake_dns = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("23.227.38.65", 0))]
    with patch("app.utils.url.socket.getaddrinfo", return_value=fake_dns):
        assert await validate_public_hostname("https://allbirds.com") == "allbirds.com"
