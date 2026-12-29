from pydantic import BaseModel, ConfigDict, Field


class NormalizedCollection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int | str | None = None
    title: str
    handle: str
    url: str
    description_text: str | None = None
    products_count: int | None = None
    image_url: str | None = None
    published_at: str | None = None
    updated_at: str | None = None


class PaginatedCollections(BaseModel):
    model_config = ConfigDict(extra="forbid")

    store_domain: str
    page: int
    limit: int
    count: int
    has_more: bool
    collections: list[NormalizedCollection] = Field(default_factory=list)
