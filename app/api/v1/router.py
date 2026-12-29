from fastapi import APIRouter

from app.api.v1.endpoints import collections, health, products, store

api_v1_router = APIRouter(prefix="/api/v1")
api_v1_router.include_router(health.router)
api_v1_router.include_router(store.router)
api_v1_router.include_router(products.router)
api_v1_router.include_router(collections.router)
