from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field

T = TypeVar("T")


class ScrapeMeta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_url: str
    normalized_domain: str
    cached: bool = False
    cache_ttl_seconds: int = 0
    scrape_strategy: Literal["curl_cffi", "playwright", "cache"]
    elapsed_ms: int = Field(ge=0)


class ApiResponse(BaseModel, Generic[T]):
    model_config = ConfigDict(extra="forbid")

    success: bool = True
    meta: ScrapeMeta
    data: T


class ErrorDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    details: dict[str, Any] | None = None


class ErrorResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    success: bool = False
    error: ErrorDetail


class HealthResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"] = "ok"
    service: str
    version: str
    environment: str
    uptime_seconds: float
    cache_backend: str
    playwright_enabled: bool
