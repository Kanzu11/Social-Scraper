import json
import re
from typing import Any

from bs4 import BeautifulSoup

from app.models.product import (
    NormalizedProduct,
    ProductMedia,
    ProductOption,
    ProductVariant,
)
from app.utils.url import normalize_media_url

_SPACE_RE = re.compile(r"\s+")


def _strip_html(raw_html: str | None) -> str | None:
    if not raw_html:
        return None
    text = BeautifulSoup(raw_html, "lxml").get_text(" ", strip=True)
    cleaned = _SPACE_RE.sub(" ", text).strip()
    return cleaned or None


def _parse_decimal_price(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        parsed = float(value)
        return round(parsed, 2) if parsed >= 0 else None
    except (TypeError, ValueError):
        return None


def _parse_cents_price(value: Any) -> float | None:
    """Convert Shopify Ajax .js integer cents (e.g. 4999) to decimal units (49.99)."""
    if value is None or value == "":
        return None
    try:
        parsed = float(value) / 100.0
        return round(parsed, 2) if parsed >= 0 else None
    except (TypeError, ValueError):
        return None


def _compute_discount_percent(price: float, compare_at: float | None) -> float | None:
    if compare_at is None or compare_at <= 0 or compare_at <= price:
        return None
    return round(((compare_at - price) / compare_at) * 100.0, 2)


def _normalize_tags(raw_tags: Any) -> list[str]:
    if isinstance(raw_tags, list):
        return [str(tag).strip() for tag in raw_tags if str(tag).strip()]
    if isinstance(raw_tags, str):
        return [part.strip() for part in raw_tags.split(",") if part.strip()]
    return []


def _summarize_pricing(
    variants: list[ProductVariant],
) -> tuple[float | None, float | None, float | None, float | None, float | None]:
    prices = [v.price for v in variants]
    compare_prices = [v.compare_at_price for v in variants if v.compare_at_price is not None]
    discounts = [v.discount_percent for v in variants if v.discount_percent is not None]
    return (
        min(prices) if prices else None,
        max(prices) if prices else None,
        min(compare_prices) if compare_prices else None,
        max(compare_prices) if compare_prices else None,
        max(discounts) if discounts else None,
    )


def parse_product_from_shopify_json(
    raw: dict[str, Any],
    store_domain: str,
    base_url: str,
    currency: str | None = None,
    ajax_js: dict[str, Any] | None = None,
) -> NormalizedProduct:
    """Normalize product from /products.json or /products/{handle}.json (decimal string prices).

    When ``ajax_js`` (from /products/{handle}.js) is supplied, variant availability
    and variant image URLs missing from `.json` are merged in.
    """
    handle = str(raw.get("handle") or "")
    product_url = f"{base_url}/products/{handle}"

    ajax_variants_by_id: dict[str, dict[str, Any]] = {}
    if ajax_js and isinstance(ajax_js.get("variants"), list):
        for v in ajax_js["variants"]:
            if isinstance(v, dict) and v.get("id") is not None:
                ajax_variants_by_id[str(v["id"])] = v

    images: list[ProductMedia] = []
    image_src_by_id: dict[str, str] = {}
    for idx, img in enumerate(raw.get("images") or [], start=1):
        if isinstance(img, dict) and img.get("src"):
            src = normalize_media_url(str(img["src"]))
            if not src:
                continue
            img_id = img.get("id")
            if img_id is not None:
                image_src_by_id[str(img_id)] = src
            images.append(
                ProductMedia(
                    id=img_id,
                    src=src,
                    alt=img.get("alt"),
                    width=img.get("width"),
                    height=img.get("height"),
                    position=img.get("position") or idx,
                )
            )

    options: list[ProductOption] = []
    for opt in raw.get("options") or []:
        if isinstance(opt, dict) and opt.get("name"):
            options.append(
                ProductOption(
                    name=str(opt["name"]),
                    position=opt.get("position"),
                    values=[str(v) for v in (opt.get("values") or [])],
                )
            )

    variants: list[ProductVariant] = []
    for v in raw.get("variants") or []:
        if not isinstance(v, dict):
            continue
        vid = v.get("id")
        ajax_v = ajax_variants_by_id.get(str(vid), {}) if vid is not None else {}

        price = _parse_decimal_price(v.get("price"))
        if price is None:
            price = _parse_cents_price(ajax_v.get("price"))
        if price is None:
            price = 0.0

        compare_at = _parse_decimal_price(v.get("compare_at_price"))
        if compare_at is None and ajax_v.get("compare_at_price") is not None:
            compare_at = _parse_cents_price(ajax_v.get("compare_at_price"))

        available = v.get("available") if isinstance(v.get("available"), bool) else ajax_v.get("available")
        if not isinstance(available, bool):
            available = None

        image_url = None
        if v.get("image_id") is not None:
            image_url = image_src_by_id.get(str(v["image_id"]))
        if not image_url and isinstance(v.get("featured_image"), dict):
            image_url = normalize_media_url(v["featured_image"].get("src"))
        if not image_url and isinstance(ajax_v.get("featured_image"), dict):
            image_url = normalize_media_url(ajax_v["featured_image"].get("src"))

        variants.append(
            ProductVariant(
                id=vid,
                title=str(v.get("title") or "Default Title"),
                sku=v.get("sku") or ajax_v.get("sku"),
                barcode=v.get("barcode") or ajax_v.get("barcode"),
                price=price,
                compare_at_price=compare_at,
                discount_percent=_compute_discount_percent(price, compare_at),
                available=available,
                inventory_quantity=v.get("inventory_quantity")
                if isinstance(v.get("inventory_quantity"), int)
                else None,
                requires_shipping=v.get("requires_shipping")
                if isinstance(v.get("requires_shipping"), bool)
                else ajax_v.get("requires_shipping"),
                taxable=v.get("taxable") if isinstance(v.get("taxable"), bool) else ajax_v.get("taxable"),
                grams=v.get("grams") if isinstance(v.get("grams"), int) else ajax_v.get("grams"),
                option1=v.get("option1") or ajax_v.get("option1"),
                option2=v.get("option2") or ajax_v.get("option2"),
                option3=v.get("option3") or ajax_v.get("option3"),
                image_url=image_url,
            )
        )

    avail_flags = [v.available for v in variants if v.available is not None]
    if avail_flags:
        product_available = any(avail_flags)
    elif ajax_js and isinstance(ajax_js.get("available"), bool):
        product_available = ajax_js["available"]
    else:
        product_available = bool(variants)

    featured_image = images[0].src if images else None
    if not featured_image and isinstance(raw.get("image"), dict):
        featured_image = normalize_media_url(raw["image"].get("src"))

    body_html = raw.get("body_html") or (ajax_js.get("description") if ajax_js else None)
    price_min, price_max, cmp_min, cmp_max, max_disc = _summarize_pricing(variants)

    return NormalizedProduct(
        id=raw.get("id"),
        title=str(raw.get("title") or handle),
        handle=handle,
        url=product_url,
        store_domain=store_domain,
        vendor=raw.get("vendor") or None,
        product_type=raw.get("product_type") or None,
        description_text=_strip_html(body_html),
        description_html=body_html,
        tags=_normalize_tags(raw.get("tags")),
        available=product_available,
        currency=currency,
        price_min=price_min,
        price_max=price_max,
        compare_at_price_min=cmp_min,
        compare_at_price_max=cmp_max,
        max_discount_percent=max_disc,
        options=options,
        variants=variants,
        featured_image=featured_image,
        images=images,
        published_at=raw.get("published_at"),
        created_at=raw.get("created_at"),
        updated_at=raw.get("updated_at"),
        extraction_source="shopify_json",
    )


def parse_product_from_ajax_js(
    raw: dict[str, Any],
    store_domain: str,
    base_url: str,
    currency: str | None = None,
) -> NormalizedProduct:
    """Normalize product from Shopify Ajax /products/{handle}.js (integer cent prices)."""
    handle = str(raw.get("handle") or "")
    product_url = f"{base_url}/products/{handle}"

    images: list[ProductMedia] = []
    for idx, img in enumerate(raw.get("images") or [], start=1):
        src = normalize_media_url(img if isinstance(img, str) else (img.get("src") if isinstance(img, dict) else None))
        if src:
            images.append(ProductMedia(src=src, position=idx))

    options: list[ProductOption] = []
    for opt in raw.get("options") or []:
        if isinstance(opt, dict) and opt.get("name"):
            options.append(
                ProductOption(
                    name=str(opt["name"]),
                    position=opt.get("position"),
                    values=[str(v) for v in (opt.get("values") or [])],
                )
            )
        elif isinstance(opt, str):
            options.append(ProductOption(name=opt, values=[]))

    variants: list[ProductVariant] = []
    for v in raw.get("variants") or []:
        if not isinstance(v, dict):
            continue
        price = _parse_cents_price(v.get("price"))
        if price is None:
            price = 0.0
        compare_at = _parse_cents_price(v.get("compare_at_price"))
        image_url = None
        if isinstance(v.get("featured_image"), dict):
            image_url = normalize_media_url(v["featured_image"].get("src"))
        variants.append(
            ProductVariant(
                id=v.get("id"),
                title=str(v.get("title") or "Default Title"),
                sku=v.get("sku"),
                barcode=v.get("barcode"),
                price=price,
                compare_at_price=compare_at,
                discount_percent=_compute_discount_percent(price, compare_at),
                available=v.get("available") if isinstance(v.get("available"), bool) else None,
                requires_shipping=v.get("requires_shipping")
                if isinstance(v.get("requires_shipping"), bool)
                else None,
                taxable=v.get("taxable") if isinstance(v.get("taxable"), bool) else None,
                grams=v.get("grams") if isinstance(v.get("grams"), int) else None,
                option1=v.get("option1"),
                option2=v.get("option2"),
                option3=v.get("option3"),
                image_url=image_url,
            )
        )

    featured_image = normalize_media_url(raw.get("featured_image")) or (
        images[0].src if images else None
    )
    body_html = raw.get("description")
    price_min, price_max, cmp_min, cmp_max, max_disc = _summarize_pricing(variants)

    return NormalizedProduct(
        id=raw.get("id"),
        title=str(raw.get("title") or handle),
        handle=handle,
        url=product_url,
        store_domain=store_domain,
        vendor=raw.get("vendor") or None,
        product_type=raw.get("type") or None,
        description_text=_strip_html(body_html),
        description_html=body_html,
        tags=_normalize_tags(raw.get("tags")),
        available=bool(raw.get("available", any(v.available for v in variants if v.available is not None))),
        currency=currency,
        price_min=price_min,
        price_max=price_max,
        compare_at_price_min=cmp_min,
        compare_at_price_max=cmp_max,
        max_discount_percent=max_disc,
        options=options,
        variants=variants,
        featured_image=featured_image,
        images=images,
        published_at=raw.get("published_at"),
        created_at=raw.get("created_at"),
        extraction_source="shopify_ajax_js",
    )


def _find_json_ld_product(soup: BeautifulSoup) -> dict[str, Any] | None:
    for script in soup.find_all("script", type="application/ld+json"):
        raw = script.string or ""
        if not raw.strip():
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            continue
        top_nodes = payload if isinstance(payload, list) else [payload]
        for node in top_nodes:
            if not isinstance(node, dict):
                continue
            graph = node.get("@graph")
            candidates = graph if isinstance(graph, list) else [node]
            for item in candidates:
                if not isinstance(item, dict):
                    continue
                node_type = item.get("@type")
                if node_type == "Product" or (
                    isinstance(node_type, list) and "Product" in node_type
                ):
                    return item
    return None


def parse_product_from_html(
    html: str,
    handle: str,
    store_domain: str,
    base_url: str,
) -> NormalizedProduct | None:
    """Fallback product parser using JSON-LD Product schema, embedded JSON, or OpenGraph."""
    soup = BeautifulSoup(html, "lxml")
    product_url = f"{base_url}/products/{handle}"

    ld_product = _find_json_ld_product(soup)
    if ld_product:
        raw_offers = ld_product.get("offers")
        offer_list = raw_offers if isinstance(raw_offers, list) else ([raw_offers] if isinstance(raw_offers, dict) else [])
        variants: list[ProductVariant] = []
        currency: str | None = None
        for idx, offer in enumerate(offer_list, start=1):
            if not isinstance(offer, dict):
                continue
            price = _parse_decimal_price(offer.get("price"))
            if price is None:
                continue
            currency = currency or offer.get("priceCurrency")
            avail_raw = str(offer.get("availability") or "").lower()
            available = "instock" in avail_raw if avail_raw else None
            variants.append(
                ProductVariant(
                    title=str(offer.get("name") or f"Offer {idx}"),
                    sku=offer.get("sku"),
                    price=price,
                    available=available,
                )
            )

        raw_images = ld_product.get("image")
        image_list = raw_images if isinstance(raw_images, list) else ([raw_images] if raw_images else [])
        images: list[ProductMedia] = []
        for idx, img in enumerate(image_list, start=1):
            src = normalize_media_url(img if isinstance(img, str) else (img.get("url") if isinstance(img, dict) else None))
            if src:
                images.append(ProductMedia(src=src, position=idx))

        brand = ld_product.get("brand")
        vendor = brand.get("name") if isinstance(brand, dict) else (str(brand) if brand else None)
        price_min, price_max, cmp_min, cmp_max, max_disc = _summarize_pricing(variants)

        return NormalizedProduct(
            title=str(ld_product.get("name") or handle),
            handle=handle,
            url=product_url,
            store_domain=store_domain,
            vendor=vendor,
            description_text=_strip_html(str(ld_product.get("description") or "")),
            available=any(v.available for v in variants if v.available is not None) if variants else False,
            currency=str(currency).upper() if currency else None,
            price_min=price_min,
            price_max=price_max,
            compare_at_price_min=cmp_min,
            compare_at_price_max=cmp_max,
            max_discount_percent=max_disc,
            variants=variants,
            featured_image=images[0].src if images else None,
            images=images,
            extraction_source="json_ld",
        )

    def _meta(attr: str, key: str) -> str | None:
        tag = soup.find("meta", attrs={attr: key})
        if tag and tag.get("content"):
            val = str(tag["content"]).strip()
            return val or None
        return None

    title = _meta("property", "og:title") or (
        soup.find("h1").get_text(" ", strip=True) if soup.find("h1") else None
    )
    if not title:
        return None

    og_price = _parse_decimal_price(_meta("property", "product:price:amount") or _meta("property", "og:price:amount"))
    og_currency = _meta("property", "product:price:currency") or _meta("property", "og:price:currency")
    og_image = normalize_media_url(_meta("property", "og:image"))
    og_desc = _meta("property", "og:description") or _meta("name", "description")
    avail_meta = (_meta("property", "product:availability") or "").lower()
    available = "in stock" in avail_meta or avail_meta == "instock" if avail_meta else True

    variants = (
        [ProductVariant(title="Default Title", price=og_price, available=available)]
        if og_price is not None
        else []
    )
    images = [ProductMedia(src=og_image, position=1)] if og_image else []
    price_min, price_max, cmp_min, cmp_max, max_disc = _summarize_pricing(variants)

    return NormalizedProduct(
        title=title,
        handle=handle,
        url=product_url,
        store_domain=store_domain,
        description_text=og_desc,
        available=available,
        currency=og_currency.upper() if og_currency else None,
        price_min=price_min,
        price_max=price_max,
        compare_at_price_min=cmp_min,
        compare_at_price_max=cmp_max,
        max_discount_percent=max_disc,
        variants=variants,
        featured_image=og_image,
        images=images,
        extraction_source="dom_fallback",
    )
