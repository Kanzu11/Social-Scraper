import threading
import time


class ProxyRotator:
    """Round-robin proxy pool with temporary cooldown for unhealthy proxies."""

    def __init__(self, proxies: list[str], cooldown_seconds: float = 60.0) -> None:
        deduped: list[str] = []
        seen: set[str] = set()
        for proxy in proxies:
            cleaned = proxy.strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                deduped.append(cleaned)
        self._proxies = deduped
        self._cooldown_seconds = cooldown_seconds
        self._unhealthy_until: dict[str, float] = {}
        self._cursor = 0
        self._lock = threading.Lock()

    @property
    def has_proxies(self) -> bool:
        return bool(self._proxies)

    def __len__(self) -> int:
        return len(self._proxies)

    def next_proxy(self) -> str | None:
        if not self._proxies:
            return None
        now = time.monotonic()
        with self._lock:
            total = len(self._proxies)
            for offset in range(total):
                idx = (self._cursor + offset) % total
                candidate = self._proxies[idx]
                if self._unhealthy_until.get(candidate, 0.0) <= now:
                    self._cursor = (idx + 1) % total
                    return candidate

            # All proxies are cooling down; pick the one expiring soonest.
            soonest = min(self._proxies, key=lambda p: self._unhealthy_until.get(p, 0.0))
            soonest_idx = self._proxies.index(soonest)
            self._cursor = (soonest_idx + 1) % total
            return soonest

    def mark_unhealthy(self, proxy: str | None) -> None:
        if not proxy or not self._proxies:
            return
        with self._lock:
            if proxy in self._proxies:
                self._unhealthy_until[proxy] = time.monotonic() + self._cooldown_seconds
