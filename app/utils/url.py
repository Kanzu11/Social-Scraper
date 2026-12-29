import asyncio
import ipaddress
import re
import socket
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from app.core.exceptions import InvalidUrlError, SSRFBlockedError

_BLOCKED_HOSTNAME_SUFFIXES = (".local", ".internal", ".localhost", ".arpa")
_BLOCKED_HOSTNAMES = {"localhost", "metadata.google.internal", "metadata"}

_TRACKING_PARAM_PREFIXES = ("utm_",)
_TRACKING_PARAMS = {
    "fbclid",
    "gclid",
    "msclkid",
    "twclid",
    "ttclid",
    "yclid",
    "_pos",
    "_sid",
    "_ss",
    "_psq",
    "_v",
    "mc_cid",
    "mc_eid",
    "srsltid",
}

_PRODUCT_PATH_RE = re.compile(r"/products/([^/?#]+)", re.IGNORECASE)
_COLLECTION_PATH_RE = re.compile(r"/collections/([^/?#]+)", re.IGNORECASE)


def _ensure_scheme(raw_url: str) -> str:
    cleaned = raw_url.strip()
    if not cleaned:
        raise InvalidUrlError("URL cannot be empty.")
    if "://" not in cleaned:
        if cleaned.startswith("//"):
            return f"https:{cleaned}"
        return f"https://{cleaned}"
    return cleaned


def _parse_and_validate_syntax(raw_url: str) -> tuple[str, str, int | None, str, str]:
    candidate = _ensure_scheme(raw_url)
    parsed = urlparse(candidate)

    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        raise InvalidUrlError(
            f"Unsupported URL scheme '{scheme}'. Only http and https are allowed."
        )
    if parsed.username or parsed.password:
        raise InvalidUrlError("Embedded credentials in URLs are not allowed.")
    if not parsed.hostname:
        raise InvalidUrlError("URL must include a valid hostname.")

    try:
        hostname = parsed.hostname.encode("idna").decode("ascii").lower().rstrip(".")
    except UnicodeError as exc:
        raise InvalidUrlError("Invalid internationalized hostname.") from exc

    if not hostname:
        raise InvalidUrlError("URL must include a valid hostname.")

    try:
        port = parsed.port
    except ValueError as exc:
        raise InvalidUrlError("Invalid port in URL.") from exc

    return scheme, hostname, port, parsed.path, parsed.query


def _format_origin(scheme: str, hostname: str, port: int | None) -> str:
    host_display = f"[{hostname}]" if ":" in hostname else hostname
    if port is None or (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        return f"{scheme}://{host_display}"
    return f"{scheme}://{host_display}:{port}"


def normalize_store_url(raw_url: str) -> str:
    """Return canonical scheme://host origin for a Shopify store URL or bare domain."""
    scheme, hostname, port, _, _ = _parse_and_validate_syntax(raw_url)
    return _format_origin(scheme, hostname, port)


def extract_domain(url: str) -> str:
    _, hostname, _, _, _ = _parse_and_validate_syntax(url)
    return hostname


def extract_product_target(raw_url: str) -> tuple[str, str]:
    """Extract (store_base_url, product_handle) from any Shopify product URL."""
    scheme, hostname, port, path, _ = _parse_and_validate_syntax(raw_url)
    match = _PRODUCT_PATH_RE.search(path)
    if not match:
        raise InvalidUrlError(
            "URL does not contain a valid Shopify product path (/products/<handle>)."
        )
    handle = match.group(1).strip().rstrip("/")
    if not handle or handle.lower() in {".json", ".js"}:
        raise InvalidUrlError("Product handle could not be extracted from URL.")
    handle = re.sub(r"\.(json|js)$", "", handle, flags=re.IGNORECASE)
    if not handle:
        raise InvalidUrlError("Product handle could not be extracted from URL.")
    return _format_origin(scheme, hostname, port), handle


def extract_collection_handle(raw_url: str) -> str | None:
    """Extract collection handle from a URL containing /collections/<handle>."""
    _, _, _, path, _ = _parse_and_validate_syntax(raw_url)
    match = _COLLECTION_PATH_RE.search(path)
    if not match:
        return None
    handle = match.group(1).strip().rstrip("/")
    handle = re.sub(r"\.(json|js)$", "", handle, flags=re.IGNORECASE)
    return handle or None


def sanitize_url(raw_url: str, keep_variant: bool = False) -> str:
    """Strip common tracking query parameters and URL fragments."""
    candidate = _ensure_scheme(raw_url)
    parsed = urlparse(candidate)
    if not parsed.query:
        return urlunparse(parsed._replace(fragment=""))

    filtered: list[tuple[str, str]] = []
    for key, value in parse_qsl(parsed.query, keep_blank_values=False):
        lower = key.lower()
        if lower in _TRACKING_PARAMS or lower.startswith(_TRACKING_PARAM_PREFIXES):
            continue
        if lower == "variant" and not keep_variant:
            continue
        filtered.append((key, value))

    return urlunparse(parsed._replace(query=urlencode(filtered), fragment=""))


def normalize_media_url(raw_url: str | None) -> str | None:
    if not raw_url:
        return None
    cleaned = raw_url.strip()
    if not cleaned:
        return None
    if cleaned.startswith("//"):
        return f"https:{cleaned}"
    return cleaned


def _is_non_public_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped:
        ip_obj = ip_obj.ipv4_mapped
    return (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
        or not ip_obj.is_global
    )


async def validate_public_hostname(url_or_host: str) -> str:
    """Resolve hostname and reject loopback, private, link-local, and reserved IPs."""
    if "://" in url_or_host or "/" in url_or_host:
        _, hostname, _, _, _ = _parse_and_validate_syntax(url_or_host)
    else:
        hostname = url_or_host.strip().strip("[]").lower().rstrip(".")

    if not hostname:
        raise InvalidUrlError("Hostname cannot be empty.")

    if hostname in _BLOCKED_HOSTNAMES or hostname.endswith(_BLOCKED_HOSTNAME_SUFFIXES):
        raise SSRFBlockedError(f"Requests to internal hostname '{hostname}' are blocked.")

    try:
        literal_ip = ipaddress.ip_address(hostname)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        if _is_non_public_ip(literal_ip):
            raise SSRFBlockedError(f"Requests to non-public IP '{hostname}' are blocked.")
        return hostname

    try:
        addr_info = await asyncio.to_thread(
            socket.getaddrinfo,
            hostname,
            None,
            type=socket.SOCK_STREAM,
        )
    except socket.gaierror as exc:
        raise InvalidUrlError(f"Could not resolve hostname '{hostname}'.") from exc

    if not addr_info:
        raise InvalidUrlError(f"Hostname '{hostname}' returned no DNS records.")

    for entry in addr_info:
        raw_ip = entry[4][0]
        try:
            resolved_ip = ipaddress.ip_address(raw_ip)
        except ValueError:
            continue
        if _is_non_public_ip(resolved_ip):
            raise SSRFBlockedError(
                f"Hostname '{hostname}' resolves to non-public IP '{raw_ip}'."
            )

    return hostname
