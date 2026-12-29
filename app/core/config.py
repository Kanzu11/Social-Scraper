from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "Shopify Store Intelligence API"
    app_version: str = "1.0.0"
    app_env: str = "development"
    log_level: str = "INFO"
    cors_origins: str = "*"

    # Cache
    redis_url: str | None = None
    cache_ttl_store: int = Field(default=3600, ge=1)
    cache_ttl_products: int = Field(default=900, ge=1)
    cache_ttl_product: int = Field(default=600, ge=1)
    cache_ttl_collections: int = Field(default=1800, ge=1)
    cache_max_memory_items: int = Field(default=1024, ge=16)

    # Auth & rate limiting
    rapidapi_proxy_secret: str | None = None
    api_keys: str | None = None
    auth_required: bool = False
    rate_limit_requests: int = Field(default=60, ge=1)
    rate_limit_window_seconds: int = Field(default=60, ge=1)

    # Hybrid scraper
    scraper_timeout_seconds: float = Field(default=15.0, ge=1.0, le=120.0)
    scraper_max_retries: int = Field(default=2, ge=0, le=5)
    scraper_impersonate: str = "chrome"
    scraper_max_response_bytes: int = Field(default=10 * 1024 * 1024, ge=65536)
    proxy_url: str | None = None

    # Playwright fallback
    playwright_enabled: bool = True
    playwright_max_concurrency: int = Field(default=2, ge=1, le=16)
    playwright_timeout_ms: int = Field(default=25000, ge=1000, le=120000)

    # API limits
    batch_max_urls: int = Field(default=10, ge=1, le=25)

    @property
    def parsed_api_keys(self) -> set[str]:
        if not self.api_keys:
            return set()
        return {key.strip() for key in self.api_keys.split(",") if key.strip()}

    @property
    def parsed_cors_origins(self) -> list[str]:
        raw = self.cors_origins.strip()
        if not raw or raw == "*":
            return ["*"]
        return [origin.strip() for origin in raw.split(",") if origin.strip()]

    @property
    def is_auth_enabled(self) -> bool:
        return bool(
            self.auth_required
            or (self.rapidapi_proxy_secret and self.rapidapi_proxy_secret.strip())
            or self.parsed_api_keys
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
