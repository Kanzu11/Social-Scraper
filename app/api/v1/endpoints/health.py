import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse

from app.api.deps import CacheDep, SettingsDep
from app.core.metrics import MetricsRegistry
from app.models.common import HealthResponse

router = APIRouter(tags=["Health"])


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Service health check",
    description="Returns service uptime, active cache backend, and Playwright fallback status.",
)
async def health_check(
    request: Request,
    settings: SettingsDep,
    cache: CacheDep,
) -> HealthResponse:
    started_at: float = getattr(request.app.state, "started_at", time.monotonic())
    uptime = round(max(0.0, time.monotonic() - started_at), 2)
    return HealthResponse(
        status="ok",
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.app_env,
        uptime_seconds=uptime,
        cache_backend=cache.backend_name,
        playwright_enabled=settings.playwright_enabled,
    )


@router.get(
    "/metrics",
    response_class=PlainTextResponse,
    summary="Prometheus metrics",
    description="Exposes HTTP request, cache hit/miss, and upstream scrape metrics in Prometheus text format.",
    include_in_schema=False,
)
async def prometheus_metrics(
    request: Request,
    settings: SettingsDep,
) -> PlainTextResponse:
    if not settings.metrics_enabled:
        raise HTTPException(status_code=404, detail="Metrics endpoint is disabled.")
    metrics: MetricsRegistry = request.app.state.metrics
    return PlainTextResponse(
        content=metrics.render_prometheus(),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )
