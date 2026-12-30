import re

from bs4 import BeautifulSoup

_PRODUCT_HREF_RE = re.compile(r"/products/([^/?#]+)", re.IGNORECASE)
_IGNORED_HANDLES = {"gift-card", "giftcard"}


def extract_ranked_product_handles(html: str, limit: int = 50) -> list[str]:
    """Extract ordered, deduplicated product handles from a collection listing HTML."""
    soup = BeautifulSoup(html, "lxml")
    container = soup.find("main") or soup.find(attrs={"role": "main"}) or soup

    handles: list[str] = []
    seen: set[str] = set()
    for anchor in container.find_all("a", href=True):
        href = str(anchor["href"]).split("?", 1)[0].split("#", 1)[0]
        match = _PRODUCT_HREF_RE.search(href)
        if not match:
            continue
        handle = match.group(1).strip().rstrip("/")
        key = handle.lower()
        if not handle or key in seen or key in _IGNORED_HANDLES:
            continue
        seen.add(key)
        handles.append(handle)
        if len(handles) >= limit:
            break
    return handles
