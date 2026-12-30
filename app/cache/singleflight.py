import asyncio
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

T = TypeVar("T")


class SingleFlight:
    """Coalesce concurrent async calls sharing the same key into one execution."""

    def __init__(self) -> None:
        self._inflight: dict[str, asyncio.Task[Any]] = {}
        self._lock = asyncio.Lock()

    async def do(self, key: str, fn: Callable[[], Awaitable[T]]) -> T:
        async with self._lock:
            existing = self._inflight.get(key)
            if existing is None:
                task: asyncio.Task[Any] = asyncio.create_task(fn())
                self._inflight[key] = task
                is_owner = True
            else:
                task = existing
                is_owner = False

        if is_owner:
            try:
                return await task
            finally:
                async with self._lock:
                    if self._inflight.get(key) is task:
                        self._inflight.pop(key, None)

        return await asyncio.shield(task)
