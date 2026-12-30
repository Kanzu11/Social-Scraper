from fastapi import APIRouter, Query, Response

from app.api.deps import AuthDep, SettingsDep, ShopifyServiceDep
from app.core.exceptions import AppError
from app.core.security import enforce_refresh_permission, resolve_tier_batch_limit
from app.models.common import ApiResponse, ErrorResponse
from app.models.product import (
    BatchProductsData,
    BatchProductsRequest,
    NormalizedProduct,
    PaginatedProducts,
)

router = APIRouter(tags=["Products"])


@router.get(
    "/products",
    response_model=ApiResponse[PaginatedProducts],
    responses={
        400: {"model": ErrorResponse, "description": "Invalid or blocked URL"},
        403: {"model": ErrorResponse, "description": "Tier restriction"},
        404: {"model": ErrorResponse, "description": "Products feed not found"},
        429: {"model": ErrorResponse, "description": "Rate limit exceeded"},
    },
    summary="List store products",
    description="Returns paginated, normalized Shopify products with variants, pricing, discounts, and media.",
)
async def list_products(
    response: Response,
    auth: AuthDep,
    settings: SettingsDep,
    service: ShopifyServiceDep,
    url: str = Query(..., description="Shopify store URL or domain."),
    page: int = Query(1, ge=1, le=250, description="1-based page number."),
    limit: int = Query(50, ge=1, le=250, description="Items per page (max 250)."),
    collection: str | None = Query(None, description="Optional collection handle filter."),
    refresh: bool = Query(False, description="Bypass cache and re-scrape live data."),
) -> ApiResponse[PaginatedProducts]:
    enforce_refresh_permission(auth, refresh, settings)
    data, meta = await service.get_store_products(
        url,
        page=page,
        limit=limit,
        collection=collection,
        refresh=refresh,
    )
    response.headers["X-Cache"] = "HIT" if meta.cached else "MISS"
    return ApiResponse(success=True, meta=meta, data=data)


@router.get(
    "/product",
    response_model=ApiResponse[NormalizedProduct],
    responses={
        400: {"model": ErrorResponse, "description": "Invalid or blocked product URL"},
        403: {"model": ErrorResponse, "description": "Tier restriction"},
        404: {"model": ErrorResponse, "description": "Product not found"},
        429: {"model": ErrorResponse, "description": "Rate limit exceeded"},
    },
    summary="Scrape single Shopify product",
    description=(
        "Extracts complete product data by merging Shopify `.json` and Ajax `.js` endpoints "
        "for decimal pricing and live variant availability, with JSON-LD/DOM fallback."
    ),
)
async def get_product(
    response: Response,
    auth: AuthDep,
    settings: SettingsDep,
    service: ShopifyServiceDep,
    url: str = Query(..., description="Full Shopify product URL containing /products/<handle>."),
    refresh: bool = Query(False, description="Bypass cache and re-scrape live data."),
) -> ApiResponse[NormalizedProduct]:
    enforce_refresh_permission(auth, refresh, settings)
    product, meta = await service.get_single_product(url, refresh=refresh)
    response.headers["X-Cache"] = "HIT" if meta.cached else "MISS"
    return ApiResponse(success=True, meta=meta, data=product)


@router.post(
    "/batch/products",
    response_model=ApiResponse[BatchProductsData],
    responses={
        400: {"model": ErrorResponse, "description": "Batch size exceeded or invalid payload"},
        403: {"model": ErrorResponse, "description": "Tier restriction"},
        429: {"model": ErrorResponse, "description": "Rate limit exceeded"},
    },
    summary="Scrape multiple Shopify products in parallel",
    description="Concurrently extracts multiple product URLs (tier-limited up to 25) with per-item error isolation.",
)
async def batch_products(
    response: Response,
    payload: BatchProductsRequest,
    auth: AuthDep,
    settings: SettingsDep,
    service: ShopifyServiceDep,
) -> ApiResponse[BatchProductsData]:
    enforce_refresh_permission(auth, payload.refresh, settings)
    max_batch = resolve_tier_batch_limit(auth, settings)
    if len(payload.urls) > max_batch:
        raise AppError(
            code="BATCH_LIMIT_EXCEEDED",
            message=f"Maximum of {max_batch} URLs allowed per batch request on tier '{auth.tier}'.",
            status_code=400,
        )
    data, meta = await service.get_batch_products(payload.urls, refresh=payload.refresh)
    response.headers["X-Cache"] = "HIT" if meta.cached else "MISS"
    return ApiResponse(success=True, meta=meta, data=data)


@router.get(
    "/bestsellers",
    response_model=ApiResponse[PaginatedProducts],
    responses={
        400: {"model": ErrorResponse, "description": "Invalid or blocked URL"},
        403: {"model": ErrorResponse, "description": "Tier restriction"},
        429: {"model": ErrorResponse, "description": "Rate limit exceeded"},
    },
    summary="List best-selling products",
    description=(
        "Extracts products ranked strictly by Shopify's `?sort_by=best-selling` collection order, "
        "enriched with full JSON pricing and variant details."
    ),
)
async def get_bestsellers(
    response: Response,
    auth: AuthDep,
    settings: SettingsDep,
    service: ShopifyServiceDep,
    url: str = Query(..., description="Shopify store URL or domain."),
    limit: int = Query(20, ge=1, le=50, description="Max ranked products to return (max 50)."),
    collection: str = Query("all", description="Collection handle (defaults to 'all')."),
    refresh: bool = Query(False, description="Bypass cache and re-scrape live data."),
) -> ApiResponse[PaginatedProducts]:
    enforce_refresh_permission(auth, refresh, settings)
    data, meta = await service.get_best_sellers(
        url,
        limit=limit,
        collection=collection,
        refresh=refresh,
    )
    response.headers["X-Cache"] = "HIT" if meta.cached else "MISS"
    return ApiResponse(success=True, meta=meta, data=data)
