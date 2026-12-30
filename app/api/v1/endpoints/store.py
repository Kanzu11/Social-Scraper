from fastapi import APIRouter, Query, Response

from app.api.deps import AuthDep, SettingsDep, ShopifyServiceDep
from app.core.security import enforce_refresh_permission
from app.models.common import ApiResponse, ErrorResponse
from app.models.store import StoreProfile

router = APIRouter(tags=["Store Intelligence"])


@router.get(
    "/store",
    response_model=ApiResponse[StoreProfile],
    responses={
        400: {"model": ErrorResponse, "description": "Invalid or blocked URL"},
        401: {"model": ErrorResponse, "description": "Missing authentication"},
        403: {"model": ErrorResponse, "description": "Invalid authentication or tier restriction"},
        422: {"model": ErrorResponse, "description": "Target is not a Shopify store"},
        429: {"model": ErrorResponse, "description": "Rate limit exceeded"},
    },
    summary="Analyze Shopify store profile",
    description=(
        "Extracts normalized store identity, theme metadata, currency/locale, contact details, "
        "social profiles, detected apps and ad pixels, and catalog summary metrics."
    ),
)
async def get_store(
    response: Response,
    auth: AuthDep,
    settings: SettingsDep,
    service: ShopifyServiceDep,
    url: str = Query(..., description="Shopify store URL or bare domain (e.g. allbirds.com)."),
    refresh: bool = Query(False, description="Bypass cache and re-scrape live data."),
) -> ApiResponse[StoreProfile]:
    enforce_refresh_permission(auth, refresh, settings)
    profile, meta = await service.get_store_intelligence(url, refresh=refresh)
    response.headers["X-Cache"] = "HIT" if meta.cached else "MISS"
    return ApiResponse(success=True, meta=meta, data=profile)
