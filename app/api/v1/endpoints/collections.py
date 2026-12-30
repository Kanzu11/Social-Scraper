from fastapi import APIRouter, Query, Response

from app.api.deps import AuthDep, SettingsDep, ShopifyServiceDep
from app.core.security import enforce_refresh_permission
from app.models.collection import PaginatedCollections
from app.models.common import ApiResponse, ErrorResponse

router = APIRouter(tags=["Collections"])


@router.get(
    "/collections",
    response_model=ApiResponse[PaginatedCollections],
    responses={
        400: {"model": ErrorResponse, "description": "Invalid or blocked URL"},
        403: {"model": ErrorResponse, "description": "Tier restriction"},
        429: {"model": ErrorResponse, "description": "Rate limit exceeded"},
    },
    summary="List store collections",
    description="Returns normalized Shopify collections with HTML navigation fallback when collections.json is disabled.",
)
async def list_collections(
    response: Response,
    auth: AuthDep,
    settings: SettingsDep,
    service: ShopifyServiceDep,
    url: str = Query(..., description="Shopify store URL or domain."),
    page: int = Query(1, ge=1, le=250, description="1-based page number."),
    limit: int = Query(50, ge=1, le=250, description="Items per page (max 250)."),
    refresh: bool = Query(False, description="Bypass cache and re-scrape live data."),
) -> ApiResponse[PaginatedCollections]:
    enforce_refresh_permission(auth, refresh, settings)
    data, meta = await service.get_store_collections(
        url,
        page=page,
        limit=limit,
        refresh=refresh,
    )
    response.headers["X-Cache"] = "HIT" if meta.cached else "MISS"
    return ApiResponse(success=True, meta=meta, data=data)
