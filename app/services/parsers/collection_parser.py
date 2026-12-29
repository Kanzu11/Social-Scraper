import re
from typing import Any

from bs4 import BeautifulSoup

from app.models.collection import NormalizedCollection
from app.utils.url import normalize_media_url

_COLLECTION_HREF_RE = re.compile(r"/collections/([a-zA-Z0-9_-]+)/?$")
_SPACE_RE = re.compile(r"\s+")


def _strip_html(raw_html: str | None) -> str | None:
    if not raw_html:
        return None
    text = BeautifulSoup(raw_html, "lxml").get_text(" ", strip=True)
    cleaned = _SPACE_RE.sub(" ", text).strip()
    return cleaned or None


def parse_collections_from_json(
    payload: dict[str, Any],
    base_url: str,
) -> list[NormalizedCollection]:
    raw_items = payload.get("collections")
    if not isinstance(raw_items, list):
        return []

    collections: list[NormalizedCollection] = []
    for item in raw_items:
        if not isinstance(item, dict) or not item.get("handle"):
            continue
        handle = str(item["handle"])
        image = item.get("image")
        image_url = normalize_media_url(image.get("src") if isinstance(image, dict) else None)
        collections.append(
            NormalizedCollection(
                id=item.get("id"),
                title=str(item.get("title") or handle),
                handle=handle,
                url=f"{base_url}/collections/{handle}",
                description_text=_strip_html(item.get("body_html")),
                products_count=item.get("products_count")
                if isinstance(item.get("products_count"), int)
                else None,
                image_url=image_url,
                published_at=item.get("published_at"),
                updated_at=item.get("updated_at"),
            )
        )
    return collections


def parse_collections_from_html(
    html: str,
    base_url: str,
    limit: int = 50,
) -> list[NormalizedCollection]:
    """Fallback extracting /collections/<handle> links when collections.json is disabled."""
    soup = BeautifulSoup(html, "lxml")
    collections: list[NormalizedCollection] = []
    seen: set[str] = set()

    for anchor in soup.find_all("a", href=True):
        href = str(anchor["href"]).split("?", 1)[0].split("#", 1)[0]
        match = _COLLECTION_HREF_RE.search(href)
        if not match:
            continue
        handle = match.group(1).lower()
        if handle in seen or handle in {"all", "frontpage"}:
            continue
        seen.add(handle)
        title = anchor.get_text(" ", strip=True) or handle.replace("-", " ").title()
        collections.append(
            NormalizedCollection(
                title=title[:120],
                handle=handle,
                url=f"{base_url}/collections/{handle}",
            )
        )
        if len(collections) >= limit:
            break
    return collections
