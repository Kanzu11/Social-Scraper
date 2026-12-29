from typing import Annotated

from fastapi import Depends, Request, Response

from app.cache.base import CacheBackend
from app.core.config import Settings
from app.core.security import AuthContext, enforce_rate_limit, verify_client_auth
from app.services.shopify_service import ShopifyIntelligenceService


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_cache(request: Request) -> CacheBackend:
    return request.app.state.cache


def get_shopify_service(request: Request) -> ShopifyIntelligenceService:
    return request.app.state.shopify_service


async def require_auth_and_rate_limit(
    request: Request,
    response: Response,
    settings: Annotated[Settings, Depends(get_app_settings)],
    cache: Annotated[CacheBackend, Depends(get_cache)],
) -> AuthContext:
    auth = verify_client_auth(request, settings)
    await enforce_rate_limit(response, auth, cache, settings)
    return auth


SettingsDep = Annotated[Settings, Depends(get_app_settings)]
CacheDep = Annotated[CacheBackend, Depends(get_cache)]
ShopifyServiceDep = Annotated[ShopifyIntelligenceService, Depends(get_shopify_service)]
AuthDep = Annotated[AuthContext, Depends(require_auth_and_rate_limit)]
