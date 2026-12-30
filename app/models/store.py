from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ThemeInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    id: int | str | None = None
    theme_store_id: int | None = None
    role: str | None = None


class SocialLinks(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instagram: str | None = None
    tiktok: str | None = None
    twitter: str | None = None
    facebook: str | None = None
    youtube: str | None = None
    pinterest: str | None = None
    linkedin: str | None = None


class DetectedApp(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    slug: str
    category: Literal[
        "email_sms",
        "reviews",
        "analytics_pixel",
        "subscriptions",
        "customer_support",
        "loyalty_referrals",
        "page_builder",
        "upsell_conversion",
        "payments_bnpl",
        "storefront_framework",
    ]
    confidence: Literal["high", "medium"]
    evidence: str


class PriceRange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min: float | None = None
    max: float | None = None
    currency: str | None = None


class ProductPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int | str | None = None
    title: str
    handle: str
    url: str
    price: float | None = None
    currency: str | None = None
    available: bool | None = None
    featured_image: str | None = None


class CatalogSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sampled_products_count: int = 0
    total_products_count: int | None = None
    collections_count: int | None = None
    in_stock_ratio: float | None = None
    price_range: PriceRange = Field(default_factory=PriceRange)
    vendors: list[str] = Field(default_factory=list)
    product_types: list[str] = Field(default_factory=list)
    featured_products: list[ProductPreview] = Field(default_factory=list)


class StoreProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    domain: str
    url: str
    is_shopify: bool
    shop_id: int | str | None = None
    myshopify_domain: str | None = None
    name: str | None = None
    title: str | None = None
    description: str | None = None
    country: str | None = None
    currency: str | None = None
    locale: str | None = None
    password_protected: bool = False
    logo_url: str | None = None
    favicon_url: str | None = None
    theme: ThemeInfo = Field(default_factory=ThemeInfo)
    contact_emails: list[str] = Field(default_factory=list)
    phone_numbers: list[str] = Field(default_factory=list)
    social_links: SocialLinks = Field(default_factory=SocialLinks)
    policy_urls: dict[str, str] = Field(default_factory=dict)
    detected_apps: list[DetectedApp] = Field(default_factory=list)
    catalog: CatalogSummary = Field(default_factory=CatalogSummary)
