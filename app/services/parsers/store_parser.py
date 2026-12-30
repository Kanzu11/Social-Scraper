import json
import re
from typing import Any
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from app.core.exceptions import NotShopifyStoreError
from app.models.store import (
    CatalogSummary,
    PriceRange,
    ProductPreview,
    SocialLinks,
    StoreProfile,
    ThemeInfo,
)
from app.services.signatures import detect_apps
from app.utils.url import normalize_media_url

_SHOPIFY_DOMAIN_RE = re.compile(
    r'Shopify\.shop\s*=\s*["\']([a-zA-Z0-9-]+\.myshopify\.com)["\']',
    re.IGNORECASE,
)
_SHOPIFY_THEME_RE = re.compile(
    r"Shopify\.theme\s*=\s*(\{[^;]+\})\s*;",
    re.DOTALL,
)
_SHOPIFY_CURRENCY_RE = re.compile(
    r'Shopify\.currency\s*=\s*\{[^}]*["\']?active["\']?\s*:\s*["\']([A-Z]{3})["\']',
    re.IGNORECASE,
)
_SHOPIFY_COUNTRY_RE = re.compile(
    r'Shopify\.country\s*=\s*["\']([A-Z]{2})["\']',
    re.IGNORECASE,
)
_SHOPIFY_LOCALE_RE = re.compile(
    r'Shopify\.locale\s*=\s*["\']([a-zA-Z_-]+)["\']',
    re.IGNORECASE,
)
_SHOP_ID_RE = re.compile(
    r'["\']?shopId["\']?\s*[:=]\s*["\']?(\d{5,})["\']?',
    re.IGNORECASE,
)

_EMAIL_RE = re.compile(r"\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b")
_IGNORED_EMAIL_DOMAINS = (
    "sentry.io",
    "example.com",
    "wixpress.com",
    "shopify.com",
    "schema.org",
    "w3.org",
)
_IGNORED_EMAIL_EXTENSIONS = (
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".svg",
    ".css",
    ".js",
    ".woff",
    ".woff2",
)

_SOCIAL_HOSTS: dict[str, tuple[str, ...]] = {
    "instagram": ("instagram.com",),
    "tiktok": ("tiktok.com",),
    "twitter": ("twitter.com", "x.com"),
    "facebook": ("facebook.com", "fb.com"),
    "youtube": ("youtube.com", "youtu.be"),
    "pinterest": ("pinterest.com", "pin.it"),
    "linkedin": ("linkedin.com",),
}
_IGNORED_SOCIAL_PATHS = {"", "/", "/sharer", "/share", "/intent", "/tr", "/plugins"}
_IGNORED_SOCIAL_PREFIXES = ("/intent/", "/sharer/", "/share/", "/plugins/", "/dialog/")

_PHONE_CLEAN_RE = re.compile(r"[^\d+]")
_POLICY_SLUGS: dict[str, str] = {
    "refund-policy": "refund",
    "shipping-policy": "shipping",
    "privacy-policy": "privacy",
    "terms-of-service": "terms",
}


def detect_is_shopify(
    html: str,
    headers: dict[str, str],
    meta_json: dict[str, Any] | None = None,
    products_json: dict[str, Any] | None = None,
) -> bool:
    if meta_json and isinstance(meta_json, dict) and meta_json.get("myshopify_domain"):
        return True
    if products_json and isinstance(products_json, dict) and isinstance(products_json.get("products"), list):
        return True
    if any(key in headers for key in ("x-shopid", "x-shardid", "x-shopify-stage")):
        return True
    if "shopify" in headers.get("powered-by", "").lower():
        return True

    sample = html.lower()
    markers = (
        "cdn.shopify.com",
        "/cdn/shop/",
        "shopify.shop =",
        "shopify.shop=",
        "shopify.theme =",
        "shopify.theme=",
        "shopify-digital-wallet",
        "shopify-section",
        "myshopify.com",
    )
    return any(marker in sample for marker in markers)


def _extract_theme_info(html: str) -> ThemeInfo:
    match = _SHOPIFY_THEME_RE.search(html)
    if not match:
        return ThemeInfo()
    raw = match.group(1)
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return ThemeInfo(
                name=data.get("name"),
                id=data.get("id"),
                theme_store_id=data.get("theme_store_id"),
                role=data.get("role"),
            )
    except json.JSONDecodeError:
        pass

    name_m = re.search(r'"?name"?\s*:\s*"([^"]+)"', raw)
    id_m = re.search(r'"?id"?\s*:\s*(\d+)', raw)
    store_id_m = re.search(r'"?theme_store_id"?\s*:\s*(\d+)', raw)
    role_m = re.search(r'"?role"?\s*:\s*"([^"]+)"', raw)
    return ThemeInfo(
        name=name_m.group(1) if name_m else None,
        id=int(id_m.group(1)) if id_m else None,
        theme_store_id=int(store_id_m.group(1)) if store_id_m else None,
        role=role_m.group(1) if role_m else None,
    )


def _extract_meta_content(soup: BeautifulSoup, attr: str, value: str) -> str | None:
    tag = soup.find("meta", attrs={attr: value})
    if tag and tag.get("content"):
        text = str(tag["content"]).strip()
        return text or None
    return None


def _extract_logo_url(soup: BeautifulSoup, base_url: str) -> str | None:
    for script in soup.find_all("script", type="application/ld+json"):
        raw = script.string or ""
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        candidates = data if isinstance(data, list) else [data]
        for node in candidates:
            if not isinstance(node, dict):
                continue
            graph = node.get("@graph")
            nodes = graph if isinstance(graph, list) else [node]
            for item in nodes:
                if not isinstance(item, dict):
                    continue
                if item.get("@type") == "Organization" and item.get("logo"):
                    logo = item["logo"]
                    if isinstance(logo, str):
                        return normalize_media_url(urljoin(base_url, logo))
                    if isinstance(logo, dict) and logo.get("url"):
                        return normalize_media_url(urljoin(base_url, str(logo["url"])))

    header = soup.find("header")
    if header:
        img = header.find("img", attrs={"src": True})
        if img and "logo" in " ".join(img.get("class", []) + [img.get("alt", ""), img.get("src", "")]).lower():
            return normalize_media_url(urljoin(base_url, str(img["src"])))

    og_image = _extract_meta_content(soup, "property", "og:image")
    return normalize_media_url(urljoin(base_url, og_image)) if og_image else None


def _extract_favicon(soup: BeautifulSoup, base_url: str) -> str | None:
    for link in soup.find_all("link", href=True):
        rels = [str(r).lower() for r in (link.get("rel") or [])]
        if any("icon" in r for r in rels):
            return normalize_media_url(urljoin(base_url, str(link["href"])))
    return None


def _extract_emails(soup: BeautifulSoup, html: str) -> list[str]:
    found: set[str] = set()
    for anchor in soup.find_all("a", href=True):
        href = str(anchor["href"]).strip()
        if href.lower().startswith("mailto:"):
            candidate = href[7:].split("?", 1)[0].strip().lower()
            if _EMAIL_RE.fullmatch(candidate):
                found.add(candidate)

    for match in _EMAIL_RE.findall(html):
        found.add(match.lower())

    cleaned: list[str] = []
    for email in sorted(found):
        if any(email.endswith(ext) for ext in _IGNORED_EMAIL_EXTENSIONS):
            continue
        domain = email.split("@", 1)[-1]
        if any(domain == d or domain.endswith(f".{d}") for d in _IGNORED_EMAIL_DOMAINS):
            continue
        cleaned.append(email)
    return cleaned[:10]


def _extract_phones(soup: BeautifulSoup) -> list[str]:
    phones: list[str] = []
    seen: set[str] = set()
    for anchor in soup.find_all("a", href=True):
        href = str(anchor["href"]).strip()
        if href.lower().startswith("tel:"):
            raw = href[4:].split("?", 1)[0].strip()
            normalized = _PHONE_CLEAN_RE.sub("", raw)
            digits = normalized.lstrip("+")
            if 7 <= len(digits) <= 15 and normalized not in seen:
                seen.add(normalized)
                phones.append(raw)
    return phones[:5]


def _extract_social_links(soup: BeautifulSoup) -> SocialLinks:
    resolved: dict[str, str | None] = {key: None for key in _SOCIAL_HOSTS}
    for anchor in soup.find_all("a", href=True):
        href = str(anchor["href"]).strip()
        if not href.startswith(("http://", "https://")):
            continue
        parsed = urlparse(href)
        host = (parsed.hostname or "").lower().removeprefix("www.").removeprefix("m.")
        path = parsed.path.rstrip("/")
        path_lower = path.lower()
        if path_lower in _IGNORED_SOCIAL_PATHS or path_lower.startswith(_IGNORED_SOCIAL_PREFIXES):
            continue
        for platform, domains in _SOCIAL_HOSTS.items():
            if resolved[platform] is not None:
                continue
            if any(host == d or host.endswith(f".{d}") for d in domains):
                clean = f"https://{host}{path}"
                resolved[platform] = clean
                break
    return SocialLinks(**resolved)


def _extract_policy_urls(soup: BeautifulSoup, base_url: str) -> dict[str, str]:
    policies: dict[str, str] = {}
    for anchor in soup.find_all("a", href=True):
        href = str(anchor["href"]).strip()
        if "/policies/" not in href.lower():
            continue
        full_url = urljoin(base_url, href.split("?", 1)[0].split("#", 1)[0])
        path = urlparse(full_url).path.lower()
        for slug, key in _POLICY_SLUGS.items():
            if key not in policies and f"/policies/{slug}" in path:
                policies[key] = full_url
    return policies


def _is_password_protected(html: str, final_url: str) -> bool:
    if urlparse(final_url).path.rstrip("/").endswith("/password"):
        return True
    lower = html.lower()
    return (
        'action="/password"' in lower
        or "storefront_password" in lower
        or "password-page" in lower
    )


def _build_catalog_summary(
    base_url: str,
    currency: str | None,
    products_json: dict[str, Any] | None,
    collections_json: dict[str, Any] | None,
    total_products_count: int | None = None,
) -> CatalogSummary:
    raw_products = (
        products_json.get("products", [])
        if isinstance(products_json, dict) and isinstance(products_json.get("products"), list)
        else []
    )
    raw_collections = (
        collections_json.get("collections", [])
        if isinstance(collections_json, dict) and isinstance(collections_json.get("collections"), list)
        else None
    )

    prices: list[float] = []
    vendors: set[str] = set()
    product_types: set[str] = set()
    available_checks: list[bool] = []
    featured: list[ProductPreview] = []

    for item in raw_products:
        if not isinstance(item, dict):
            continue
        vendor = (item.get("vendor") or "").strip()
        if vendor:
            vendors.add(vendor)
        ptype = (item.get("product_type") or "").strip()
        if ptype:
            product_types.add(ptype)

        variants = item.get("variants") if isinstance(item.get("variants"), list) else []
        variant_prices: list[float] = []
        variant_avail: list[bool] = []
        for variant in variants:
            if not isinstance(variant, dict):
                continue
            try:
                price = float(variant["price"])
                if price >= 0:
                    variant_prices.append(price)
                    prices.append(price)
            except (KeyError, TypeError, ValueError):
                pass
            if isinstance(variant.get("available"), bool):
                variant_avail.append(variant["available"])

        is_avail = any(variant_avail) if variant_avail else None
        if is_avail is not None:
            available_checks.append(is_avail)

        if len(featured) < 10 and item.get("handle") and item.get("title"):
            images = item.get("images") if isinstance(item.get("images"), list) else []
            first_img = None
            if images and isinstance(images[0], dict):
                first_img = normalize_media_url(images[0].get("src"))
            featured.append(
                ProductPreview(
                    id=item.get("id"),
                    title=str(item["title"]),
                    handle=str(item["handle"]),
                    url=f"{base_url}/products/{item['handle']}",
                    price=round(min(variant_prices), 2) if variant_prices else None,
                    currency=currency,
                    available=is_avail,
                    featured_image=first_img,
                )
            )

    in_stock_ratio = (
        round(sum(1 for flag in available_checks if flag) / len(available_checks), 3)
        if available_checks
        else None
    )

    return CatalogSummary(
        sampled_products_count=len(raw_products),
        total_products_count=total_products_count,
        collections_count=len(raw_collections) if raw_collections is not None else None,
        in_stock_ratio=in_stock_ratio,
        price_range=PriceRange(
            min=round(min(prices), 2) if prices else None,
            max=round(max(prices), 2) if prices else None,
            currency=currency,
        ),
        vendors=sorted(vendors)[:20],
        product_types=sorted(product_types)[:20],
        featured_products=featured,
    )


def parse_store_profile(
    domain: str,
    base_url: str,
    final_url: str,
    html: str,
    headers: dict[str, str],
    meta_json: dict[str, Any] | None = None,
    products_json: dict[str, Any] | None = None,
    collections_json: dict[str, Any] | None = None,
    total_products_count: int | None = None,
) -> StoreProfile:
    """Build normalized StoreProfile or raise NotShopifyStoreError."""
    if not detect_is_shopify(html, headers, meta_json, products_json):
        raise NotShopifyStoreError(
            f"'{domain}' does not appear to be a Shopify storefront."
        )

    soup = BeautifulSoup(html, "lxml")

    myshopify_match = _SHOPIFY_DOMAIN_RE.search(html)
    currency_match = _SHOPIFY_CURRENCY_RE.search(html)
    country_match = _SHOPIFY_COUNTRY_RE.search(html)
    locale_match = _SHOPIFY_LOCALE_RE.search(html)
    shop_id_match = _SHOP_ID_RE.search(html)

    meta = meta_json if isinstance(meta_json, dict) else {}

    myshopify_domain = meta.get("myshopify_domain") or (
        myshopify_match.group(1).lower() if myshopify_match else None
    )
    shop_id = (
        meta.get("id")
        or headers.get("x-shopid")
        or (int(shop_id_match.group(1)) if shop_id_match else None)
    )
    currency = (
        meta.get("currency")
        or (currency_match.group(1).upper() if currency_match else None)
    )
    country = (
        meta.get("country")
        or (country_match.group(1).upper() if country_match else None)
    )
    locale = (
        locale_match.group(1)
        if locale_match
        else (soup.html.get("lang") if soup.html and soup.html.get("lang") else None)
    )

    page_title = soup.title.get_text(" ", strip=True) if soup.title else None
    og_site_name = _extract_meta_content(soup, "property", "og:site_name")
    description = _extract_meta_content(soup, "name", "description") or _extract_meta_content(
        soup, "property", "og:description"
    )
    name = meta.get("name") or og_site_name or page_title

    return StoreProfile(
        domain=domain,
        url=base_url,
        is_shopify=True,
        shop_id=shop_id,
        myshopify_domain=myshopify_domain,
        name=str(name).strip() if name else None,
        title=page_title,
        description=description,
        country=str(country).upper() if country else None,
        currency=str(currency).upper() if currency else None,
        locale=str(locale).strip() if locale else None,
        password_protected=_is_password_protected(html, final_url),
        logo_url=_extract_logo_url(soup, base_url),
        favicon_url=_extract_favicon(soup, base_url),
        theme=_extract_theme_info(html),
        contact_emails=_extract_emails(soup, html),
        phone_numbers=_extract_phones(soup),
        social_links=_extract_social_links(soup),
        policy_urls=_extract_policy_urls(soup, base_url),
        detected_apps=detect_apps(html),
        catalog=_build_catalog_summary(
            base_url=base_url,
            currency=str(currency).upper() if currency else None,
            products_json=products_json,
            collections_json=collections_json,
            total_products_count=total_products_count,
        ),
    )
