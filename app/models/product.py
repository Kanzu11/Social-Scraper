from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.common import ErrorDetail


class ProductOption(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    position: int | None = None
    values: list[str] = Field(default_factory=list)


class ProductMedia(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int | str | None = None
    src: str
    alt: str | None = None
    width: int | None = None
    height: int | None = None
    position: int | None = None


class ProductVariant(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int | str | None = None
    title: str
    sku: str | None = None
    barcode: str | None = None
    price: float
    compare_at_price: float | None = None
    discount_percent: float | None = None
    available: bool | None = None
    inventory_quantity: int | None = None
    requires_shipping: bool | None = None
    taxable: bool | None = None
    grams: int | None = None
    option1: str | None = None
    option2: str | None = None
    option3: str | None = None
    image_url: str | None = None


class NormalizedProduct(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int | str | None = None
    title: str
    handle: str
    url: str
    store_domain: str
    vendor: str | None = None
    product_type: str | None = None
    description_text: str | None = None
    description_html: str | None = None
    tags: list[str] = Field(default_factory=list)
    available: bool = False
    currency: str | None = None
    price_min: float | None = None
    price_max: float | None = None
    compare_at_price_min: float | None = None
    compare_at_price_max: float | None = None
    max_discount_percent: float | None = None
    options: list[ProductOption] = Field(default_factory=list)
    variants: list[ProductVariant] = Field(default_factory=list)
    featured_image: str | None = None
    images: list[ProductMedia] = Field(default_factory=list)
    published_at: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    extraction_source: Literal[
        "shopify_json",
        "shopify_ajax_js",
        "json_ld",
        "dom_fallback",
    ]


class PaginatedProducts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    store_domain: str
    page: int
    limit: int
    count: int
    has_more: bool
    collection: str | None = None
    currency: str | None = None
    products: list[NormalizedProduct] = Field(default_factory=list)


class BatchProductsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    urls: list[str] = Field(..., min_length=1, max_length=10)
    refresh: bool = False


class BatchProductItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str
    success: bool
    cached: bool = False
    product: NormalizedProduct | None = None
    error: ErrorDetail | None = None


class BatchProductsData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total: int
    succeeded: int
    failed: int
    results: list[BatchProductItem] = Field(default_factory=list)
