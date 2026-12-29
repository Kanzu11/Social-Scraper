import asyncio
import json
import math
import time
from typing import Any

from cachetools import TTLCache


class MemoryCache:
    """Async-safe in-memory TTL cache supporting per-key expiration."""

    backend_name: str = "memory"

    def __init__(self, max_items: int = 1024, default_ttl: int = 3600) -> None:
        self._store: TTLCache[str, tuple[float, str]] = TTLCache(
            maxsize=max_items,
            ttl=default_ttl,
        )
        self._counters: TTLCache[str, tuple[int, float]] = TTLCache(
            maxsize=max_items * 4,
            ttl=default_ttl,
        )
        self._lock = asyncio.Lock()

    async def get_json(self, key: str) -> Any | None:
        now = time.monotonic()
        async with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return None
            expires_at, serialized = entry
            if now >= expires_at:
                self._store.pop(key, None)
                return None
            return json.loads(serialized)

    async def set_json(self, key: str, value: Any, ttl_seconds: int) -> None:
        if ttl_seconds <= 0:
            return
        serialized = json.dumps(value, separators=(",", ":"), ensure_ascii=False)
        expires_at = time.monotonic() + ttl_seconds
        async with self._lock:
            self._store[key] = (expires_at, serialized)

    async def delete(self, key: str) -> None:
        async with self._lock:
            self._store.pop(key, None)

    async def increment_window(self, key: str, window_seconds: int) -> tuple[int, int]:
        now = time.monotonic()
        async with self._lock:
            entry = self._counters.get(key)
            if entry is None or now >= entry[1]:
                expires_at = now + window_seconds
                count = 1
            else:
                count = entry[0] + 1
                expires_at = entry[1]
            self._counters[key] = (count, expires_at)
            remaining = max(1, math.ceil(expires_at - now))
            return count, remaining

    async def ping(self) -> bool:
        return True

    async def close(self) -> None:
        async with self._lock:
            self._store.clear()
            self._counters.clear()
