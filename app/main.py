import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse

from app.api.v1.endpoints.health import router as health_router
from app.api.v1.router import api_v1_router
from app.cache import CacheBackend, create_cache_backend
from app.core.config import Settings, get_settings
from app.core.exceptions import AppError
from app.core.logging import configure_logging, request_id_var
from app.core.metrics import MetricsRegistry
from app.models.common import ErrorDetail, ErrorResponse, RootResponse
from app.scraping import HybridScraper
from app.services.shopify_service import ShopifyIntelligenceService

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    scraper: HybridScraper | None = None,
    cache: CacheBackend | None = None,
) -> FastAPI:
    app_settings = settings or get_settings()
    configure_logging(app_settings.log_level, app_settings.log_format)
    metrics = MetricsRegistry()

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        application.state.settings = app_settings
        application.state.started_at = time.monotonic()
        application.state.metrics = metrics

        owns_cache = cache is None
        owns_scraper = scraper is None

        active_cache = cache if cache is not None else await create_cache_backend(app_settings)
        active_scraper = (
            scraper if scraper is not None else HybridScraper(app_settings, metrics=metrics)
        )

        application.state.cache = active_cache
        application.state.scraper = active_scraper
        application.state.shopify_service = ShopifyIntelligenceService(
            settings=app_settings,
            scraper=active_scraper,
            cache=active_cache,
        )

        logger.info(
            "Started %s v%s (env=%s, cache=%s, playwright=%s, auth=%s, log_format=%s)",
            app_settings.app_name,
            app_settings.app_version,
            app_settings.app_env,
            active_cache.backend_name,
            app_settings.playwright_enabled,
            app_settings.is_auth_enabled,
            app_settings.log_format,
        )
        try:
            yield
        finally:
            if owns_scraper:
                await active_scraper.close()
            if owns_cache:
                await active_cache.close()
            logger.info("Shutdown complete.")

    application = FastAPI(
        title=app_settings.app_name,
        version=app_settings.app_version,
        description=(
            "Production-ready REST API returning clean, normalized JSON intelligence from any "
            "Shopify store or product URL. Powered by a hybrid curl_cffi TLS-impersonated "
            "fast path with automatic Playwright Chromium fallback."
        ),
        lifespan=lifespan,
        openapi_tags=[
            {"name": "Health", "description": "Service readiness and runtime metadata."},
            {"name": "Store Intelligence", "description": "Store metadata, theme, contacts, socials, apps, policies, and catalog KPIs."},
            {"name": "Products", "description": "Paginated catalogs, best sellers, single product extraction, and batch processing."},
            {"name": "Collections", "description": "Storefront collection discovery and metadata."},
        ],
    )

    def custom_openapi() -> dict[str, Any]:
        if application.openapi_schema:
            return application.openapi_schema
        schema = get_openapi(
            title=application.title,
            version=application.version,
            description=application.description,
            routes=application.routes,
            tags=application.openapi_tags,
        )
        components = schema.setdefault("components", {})
        components["securitySchemes"] = {
            "RapidAPIProxySecret": {
                "type": "apiKey",
                "in": "header",
                "name": "X-RapidAPI-Proxy-Secret",
                "description": "Shared secret injected by the RapidAPI gateway.",
            },
            "DirectAPIKey": {
                "type": "apiKey",
                "in": "header",
                "name": "X-API-Key",
                "description": "Direct client API key when bypassing RapidAPI.",
            },
        }
        security_req = [{"RapidAPIProxySecret": []}, {"DirectAPIKey": []}]
        for path, operations in schema.get("paths", {}).items():
            if path.startswith("/api/v1/") and path != "/api/v1/health":
                for op in operations.values():
                    if isinstance(op, dict):
                        op.setdefault("security", security_req)
        application.openapi_schema = schema
        return schema

    application.openapi = custom_openapi  # type: ignore[method-assign]

    application.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.parsed_cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
        expose_headers=[
            "X-Request-ID",
            "X-Response-Time-Ms",
            "X-Cache",
            "X-RateLimit-Tier",
            "X-RateLimit-Limit",
            "X-RateLimit-Remaining",
            "X-RateLimit-Reset",
        ],
    )

    @application.middleware("http")
    async def request_context_middleware(request: Request, call_next):
        req_id = request.headers.get("x-request-id") or str(uuid.uuid4())
        token = request_id_var.set(req_id)
        started = time.perf_counter()
        try:
            response = await call_next(request)
        finally:
            request_id_var.reset(token)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        response.headers["X-Request-ID"] = req_id
        response.headers["X-Response-Time-Ms"] = str(int(elapsed_ms))

        route = request.scope.get("route")
        raw_route_path = getattr(route, "path", "") if route is not None else ""
        if raw_route_path:
            if raw_route_path.startswith("/api/v1/") or raw_route_path in {"/", "/health", "/metrics"}:
                route_path = raw_route_path
            elif request.url.path.startswith("/api/v1/"):
                route_path = f"/api/v1{raw_route_path}"
            else:
                route_path = raw_route_path
        else:
            route_path = "unmatched"
        if route_path != "/metrics":
            metrics.record_http_request(request.method, route_path, response.status_code, elapsed_ms)
        cache_header = response.headers.get("x-cache")
        if cache_header:
            metrics.record_cache_event(cache_header)
        return response

    @application.exception_handler(AppError)
    async def app_error_handler(_request: Request, exc: AppError) -> JSONResponse:
        body = ErrorResponse(
            success=False,
            error=ErrorDetail(code=exc.code, message=exc.message, details=exc.details),
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=body.model_dump(mode="json"),
            headers=exc.headers,
        )

    @application.exception_handler(RequestValidationError)
    async def validation_error_handler(
        _request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        body = ErrorResponse(
            success=False,
            error=ErrorDetail(
                code="VALIDATION_ERROR",
                message="Invalid request parameters.",
                details={"errors": exc.errors()},
            ),
        )
        return JSONResponse(status_code=422, content=body.model_dump(mode="json"))

    @application.exception_handler(Exception)
    async def unhandled_error_handler(_request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled exception: %s", exc)
        body = ErrorResponse(
            success=False,
            error=ErrorDetail(
                code="INTERNAL_SERVER_ERROR",
                message="An unexpected error occurred.",
            ),
        )
        return JSONResponse(status_code=500, content=body.model_dump(mode="json"))

    @application.get(
        "/",
        response_model=RootResponse,
        tags=["Health"],
        summary="API discovery root",
    )
    async def root() -> RootResponse:
        return RootResponse(
            service=app_settings.app_name,
            version=app_settings.app_version,
            status="ok",
            docs_url="/docs",
            openapi_url="/openapi.json",
            health_url="/health",
            metrics_url="/metrics" if app_settings.metrics_enabled else None,
            endpoints=[
                "/api/v1/store",
                "/api/v1/products",
                "/api/v1/bestsellers",
                "/api/v1/product",
                "/api/v1/batch/products",
                "/api/v1/collections",
            ],
        )

    application.include_router(health_router)
    application.include_router(api_v1_router)
    return application


app = create_app()
