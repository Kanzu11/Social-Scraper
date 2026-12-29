import hashlib
from typing import Any, Protocol


class CacheBackend(Protocol):
    backend_name: str

    async def get_json(self, key: str) -> Any | None: ...

    async def set_json(self, key: str, value: Any, ttl_seconds: int) -> None: ...

    async def delete(self, key: str) -> None: ...

    async def increment_window(self, key: str, window_seconds: int) -> tuple[int, int]:
        """Increment a fixed-window counter and return (count, ttl_remaining_seconds)."""
        ...

    async def ping(self) -> bool: ...

    async def close(self) -> None: ...


def build_cache_key(namespace: str, *parts: str) -> str:
    joined = "|".join(part.strip().lower() for part in parts)
    digest = hashlib.sha256(joined.encode("utf-8")).hexdigest()[:24]
    return f"shopify_intel:{namespace}:{digest}"
