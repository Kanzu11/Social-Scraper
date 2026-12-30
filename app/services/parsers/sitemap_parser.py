import re
import xml.etree.ElementTree as ET
from urllib.parse import urlparse

_PRODUCT_LOC_RE = re.compile(r"/products/([^/?#]+)", re.IGNORECASE)
_LOC_FALLBACK_RE = re.compile(r"<loc[^>]*>(.*?)</loc>", re.IGNORECASE | re.DOTALL)


def _extract_locs(xml_text: str) -> list[str]:
    if not xml_text or "<loc" not in xml_text.lower():
        return []
    try:
        root = ET.fromstring(xml_text.strip())
    except ET.ParseError:
        return [match.strip() for match in _LOC_FALLBACK_RE.findall(xml_text) if match.strip()]

    locs: list[str] = []
    for elem in root.iter():
        tag = elem.tag.rsplit("}", 1)[-1].lower()
        if tag == "loc" and elem.text:
            cleaned = elem.text.strip()
            if cleaned:
                locs.append(cleaned)
    return locs


def parse_product_sitemap_urls(xml_text: str) -> list[str]:
    """Return deduplicated child product sitemap URLs from a Shopify sitemap.xml index."""
    urls: list[str] = []
    seen: set[str] = set()
    for loc in _extract_locs(xml_text):
        lower = loc.lower()
        if "sitemap_products" in lower and loc not in seen:
            seen.add(loc)
            urls.append(loc)
    return urls


def parse_products_from_sitemap(xml_text: str) -> list[tuple[str, str]]:
    """Return deduplicated (product_url, handle) pairs from a product sitemap XML."""
    results: list[tuple[str, str]] = []
    seen_handles: set[str] = set()
    for loc in _extract_locs(xml_text):
        path = urlparse(loc).path
        match = _PRODUCT_LOC_RE.search(path)
        if not match:
            continue
        handle = match.group(1).strip().rstrip("/")
        if not handle or handle.lower() in seen_handles:
            continue
        seen_handles.add(handle.lower())
        results.append((loc, handle))
    return results
