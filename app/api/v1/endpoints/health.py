import time

from fastapi import APIRouter, Request

from app.api.deps import CacheDep, SettingsDep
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
