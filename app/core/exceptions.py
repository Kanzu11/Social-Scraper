from typing import Any


class AppError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 500,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details
        self.headers = headers or {}


class InvalidUrlError(AppError):
    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            code="INVALID_URL",
            message=message,
            status_code=400,
            details=details,
        )


class SSRFBlockedError(AppError):
    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            code="SSRF_BLOCKED",
            message=message,
            status_code=400,
            details=details,
        )


class AuthenticationError(AppError):
    def __init__(
        self,
        message: str = "Authentication required.",
        status_code: int = 401,
        code: str = "UNAUTHORIZED",
    ) -> None:
        super().__init__(code=code, message=message, status_code=status_code)


class RateLimitExceededError(AppError):
    def __init__(
        self,
        limit: int,
        window_seconds: int,
        retry_after: int,
    ) -> None:
        super().__init__(
            code="RATE_LIMIT_EXCEEDED",
            message=f"Rate limit exceeded ({limit} requests per {window_seconds}s).",
            status_code=429,
            details={
                "limit": limit,
                "window_seconds": window_seconds,
                "retry_after_seconds": retry_after,
            },
            headers={
                "Retry-After": str(retry_after),
                "X-RateLimit-Limit": str(limit),
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": str(retry_after),
            },
        )


class NotShopifyStoreError(AppError):
    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            code="NOT_SHOPIFY_STORE",
            message=message,
            status_code=422,
            details=details,
        )


class ResourceNotFoundError(AppError):
    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            code="RESOURCE_NOT_FOUND",
            message=message,
            status_code=404,
            details=details,
        )


class UpstreamScrapeError(AppError):
    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            code="UPSTREAM_SCRAPE_ERROR",
            message=message,
            status_code=502,
            details=details,
        )


class UpstreamTimeoutError(AppError):
    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            code="UPSTREAM_TIMEOUT",
            message=message,
            status_code=504,
            details=details,
        )
