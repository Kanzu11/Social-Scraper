import threading
from collections import defaultdict


def _escape_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


class MetricsRegistry:
    """Thread-safe, dependency-free Prometheus metrics collector."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._http_requests: dict[tuple[str, str, int], int] = defaultdict(int)
        self._http_duration_ms_sum: dict[tuple[str, str], float] = defaultdict(float)
        self._http_duration_ms_count: dict[tuple[str, str], int] = defaultdict(int)
        self._cache_events: dict[str, int] = defaultdict(int)
        self._scrapes: dict[tuple[str, str], int] = defaultdict(int)

    def record_http_request(
        self,
        method: str,
        route: str,
        status_code: int,
        elapsed_ms: float,
    ) -> None:
        with self._lock:
            self._http_requests[(method.upper(), route, int(status_code))] += 1
            key = (method.upper(), route)
            self._http_duration_ms_sum[key] += max(0.0, float(elapsed_ms))
            self._http_duration_ms_count[key] += 1

    def record_cache_event(self, result: str) -> None:
        normalized = result.lower()
        if normalized not in {"hit", "miss"}:
            return
        with self._lock:
            self._cache_events[normalized] += 1

    def record_scrape(self, strategy: str, status_code: int) -> None:
        status_class = f"{status_code // 100}xx" if 100 <= status_code < 600 else "other"
        with self._lock:
            self._scrapes[(strategy, status_class)] += 1

    def render_prometheus(self) -> str:
        lines: list[str] = []
        with self._lock:
            lines.append("# HELP shopify_intel_http_requests_total Total HTTP requests handled.")
            lines.append("# TYPE shopify_intel_http_requests_total counter")
            for (method, route, status_code), count in sorted(self._http_requests.items()):
                lines.append(
                    f'shopify_intel_http_requests_total{{method="{_escape_label(method)}",'
                    f'route="{_escape_label(route)}",status="{status_code}"}} {count}'
                )

            lines.append("# HELP shopify_intel_http_request_duration_ms_sum Cumulative HTTP latency in ms.")
            lines.append("# TYPE shopify_intel_http_request_duration_ms_sum counter")
            for (method, route), total in sorted(self._http_duration_ms_sum.items()):
                lines.append(
                    f'shopify_intel_http_request_duration_ms_sum{{method="{_escape_label(method)}",'
                    f'route="{_escape_label(route)}"}} {total:.2f}'
                )

            lines.append("# HELP shopify_intel_http_request_duration_ms_count Total timed HTTP requests.")
            lines.append("# TYPE shopify_intel_http_request_duration_ms_count counter")
            for (method, route), count in sorted(self._http_duration_ms_count.items()):
                lines.append(
                    f'shopify_intel_http_request_duration_ms_count{{method="{_escape_label(method)}",'
                    f'route="{_escape_label(route)}"}} {count}'
                )

            lines.append("# HELP shopify_intel_cache_events_total Cache hit/miss events.")
            lines.append("# TYPE shopify_intel_cache_events_total counter")
            for result, count in sorted(self._cache_events.items()):
                lines.append(f'shopify_intel_cache_events_total{{result="{_escape_label(result)}"}} {count}')

            lines.append("# HELP shopify_intel_upstream_scrapes_total Upstream scrape attempts by strategy.")
            lines.append("# TYPE shopify_intel_upstream_scrapes_total counter")
            for (strategy, status_class), count in sorted(self._scrapes.items()):
                lines.append(
                    f'shopify_intel_upstream_scrapes_total{{strategy="{_escape_label(strategy)}",'
                    f'status_class="{_escape_label(status_class)}"}} {count}'
                )

        return "\n".join(lines) + "\n"
