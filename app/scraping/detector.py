import re

_CHALLENGE_PATTERNS = (
    "just a moment...",
    "_cf_chl_opt",
    "/cdn-cgi/challenge-platform/",
    "attention required! | cloudflare",
    "cf-browser-verification",
    "verify you are human",
    "checking your browser before accessing",
    "enable javascript and cookies to continue",
    "px-captcha",
    "perimeterx",
    "datadome",
    "geo.captcha-delivery.com",
    "ddos-guard",
)

_EMPTY_BODY_RE = re.compile(r"<body[^>]*>(.*?)</body>", re.IGNORECASE | re.DOTALL)
_SCRIPT_STYLE_RE = re.compile(
    r"<(script|style|noscript|template)[^>]*>.*?</\1>",
    re.IGNORECASE | re.DOTALL,
)
_TAG_RE = re.compile(r"<[^>]+>")


def _has_challenge_signature(text: str, headers: dict[str, str] | None = None) -> bool:
    if headers:
        cf_mitigated = headers.get("cf-mitigated", "").lower()
        if "challenge" in cf_mitigated:
            return True
    sample = text[:32768].lower()
    return any(pattern in sample for pattern in _CHALLENGE_PATTERNS)


def _looks_like_html(content_type: str, text: str) -> bool:
    if "text/html" in content_type.lower() or "application/xhtml" in content_type.lower():
        return True
    prefix = text.lstrip()[:128].lower()
    return prefix.startswith("<!doctype html") or prefix.startswith("<html")


def _is_empty_or_shell_dom(text: str) -> bool:
    stripped = text.strip()
    if len(stripped) < 250:
        return True
    body_match = _EMPTY_BODY_RE.search(stripped)
    if not body_match:
        return False
    body_html = body_match.group(1)
    cleaned = _SCRIPT_STYLE_RE.sub(" ", body_html)
    visible_text = _TAG_RE.sub(" ", cleaned)
    visible_text = re.sub(r"\s+", " ", visible_text).strip()
    return len(visible_text) < 40 and "<shopify-" not in body_html.lower()


def should_fallback_to_browser(
    status_code: int,
    content_type: str,
    text: str,
    expect_json: bool = False,
    headers: dict[str, str] | None = None,
) -> tuple[bool, str | None]:
    """Decide whether a fast-path HTTP response warrants Playwright fallback."""
    if _has_challenge_signature(text, headers):
        return True, "cloudflare_challenge"

    if status_code in (403, 429, 503):
        if expect_json and status_code == 403 and not _looks_like_html(content_type, text):
            # Plain JSON 403 indicates endpoint disabled on storefront, not a JS challenge.
            return False, None
        return True, "bot_protection_status"

    if status_code != 200:
        return False, None

    if expect_json:
        if _looks_like_html(content_type, text):
            return True, "json_blocked_html_returned"
        return False, None

    if _is_empty_or_shell_dom(text):
        return True, "empty_or_shell_dom"

    return False, None
