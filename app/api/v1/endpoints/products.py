from fastapi import APIRouter, Query, Response

from app.api.deps import AuthDep, SettingsDep, ShopifyServiceDep
from app.core.exceptions import AppError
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
        404: {"model": ErrorResponse, "description": "Products feed not found"},
        429: {"model": ErrorResponse, "description": "Rate limit exceeded"},
    },
    summary="List store products",
    description="Returns paginated, normalized Shopify products with variants, pricing, discounts, and media.",
)
async def list_products(
    response: Response,
    _auth: AuthDep,
    service: ShopifyServiceDep,
    url: str = Query(..., description="Shopify store URL or domain."),
    page: int = Query(1, ge=1, le=250, description="1-based page number."),
    limit: int = Query(50, ge=1, le=250, description="Items per page (max 250)."),
    collection: str | None = Query(None, description="Optional collection handle filter."),
    refresh: bool = Query(False, description="Bypass cache and re-scrape live data."),
) -> ApiResponse[PaginatedProducts]:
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
    _auth: AuthDep,
    service: ShopifyServiceDep,
    url: str = Query(..., description="Full Shopify product URL containing /products/<handle>."),
    refresh: bool = Query(False, description="Bypass cache and re-scrape live data."),
) -> ApiResponse[NormalizedProduct]:
    product, meta = await service.get_single_product(url, refresh=refresh)
    response.headers["X-Cache"] = "HIT" if meta.cached else "MISS"
    return ApiResponse(success=True, meta=meta, data=product)


@router.post(
    "/batch/products",
    response_model=ApiResponse[BatchProductsData],
    responses={
        400: {"model": ErrorResponse, "description": "Batch size exceeded or invalid payload"},
        429: {"model": ErrorResponse, "description": "Rate limit exceeded"},
    },
    summary="Scrape multiple Shopify products in parallel",
    description="Concurrently extracts up to 10 product URLs with per-item error isolation.",
)
async def batch_products(
    response: Response,
    payload: BatchProductsRequest,
    _auth: AuthDep,
    settings: SettingsDep,
    service: ShopifyServiceDep,
) -> ApiResponse[BatchProductsData]:
    if len(payload.urls) > settings.batch_max_urls:
        raise AppError(
            code="BATCH_LIMIT_EXCEEDED",
            message=f"Maximum of {settings.batch_max_urls} URLs allowed per batch request.",
            status_code=400,
        )
    data, meta = await service.get_batch_products(payload.urls, refresh=payload.refresh)
    response.headers["X-Cache"] = "HIT" if meta.cached else "MISS"
    return ApiResponse(success=True, meta=meta, data=data)
