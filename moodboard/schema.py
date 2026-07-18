"""Pydantic models: brief, query plan, and the Reference data model."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

# Closed list used in phases 4-6. Anything outside it gets remapped once, then
# hard-assigned to pattern_interrupt.
HOOK_TAXONOMY = [
    "pattern_interrupt",
    "bold_claim",
    "question",
    "relatable_pain",
    "curiosity_gap",
    "visual_spectacle",
    "authority_or_celebrity",
    "transformation",
    "humor",
    "controversy",
]

# pinterest added 2026-07-18 (user-approved spec amendment — see PROGRESS.md)
PLATFORMS = ["youtube", "instagram", "tiktok", "meta_ads", "awards", "pinterest"]


class Metrics(BaseModel):
    views: int | None = None
    likes: int | None = None
    comments: int | None = None
    shares: int | None = None
    followers: int | None = None
    saves: int | None = None  # Pinterest's engagement signal (spec amendment)


class Reference(BaseModel):
    id: str  # sha1 of canonical url
    platform: Literal["youtube", "instagram", "tiktok", "meta_ads", "awards", "pinterest"]
    url: str
    title: str | None = None
    creator: str | None = None
    published_at: str | None = None
    thumbnail_url: str | None = None
    metrics: Metrics = Metrics()
    engagement_rate: float | None = None
    platform_percentile: float | None = None  # within this run, 0 to 1
    relevance_score: int | None = None  # 0 to 100
    keep: bool | None = None
    score_reason: str | None = None
    hook_type: str | None = None
    format: str | None = None
    emotional_lever: str | None = None
    why_it_performed: str | None = None
    steal_this: str | None = None
    raw: dict = {}


class Brief(BaseModel):
    campaign: str
    category: str
    brand_adjectives: list[str] = Field(min_length=1)
    audience: str
    platforms: list[str] = Field(min_length=1)
    formats: list[str] = Field(min_length=1)
    competitors: list[str] = Field(min_length=1)
    avoid: list[str] = []
    references_wanted: int = Field(gt=0)


class QueryPlan(BaseModel):
    youtube_queries: list[str] = Field(min_length=3, max_length=6)
    instagram_hashtags: list[str] = Field(min_length=5, max_length=10)  # no # prefix
    tiktok_keywords: list[str] = Field(min_length=3, max_length=6)
    meta_ads_searches: list[str] = Field(min_length=3)  # competitor names + 2-3 category terms
    awards_search_phrases: list[str] = Field(min_length=3, max_length=5)
    # optional so pre-amendment plans still validate; expansion prompt asks for 3-6
    pinterest_search_queries: list[str] = Field(default_factory=list, max_length=6)

    @field_validator("instagram_hashtags")
    @classmethod
    def strip_hash_prefix(cls, value: list[str]) -> list[str]:
        return [tag.lstrip("#").strip() for tag in value if tag.lstrip("#").strip()]

    @field_validator(
        "youtube_queries",
        "tiktok_keywords",
        "meta_ads_searches",
        "awards_search_phrases",
        "pinterest_search_queries",
    )
    @classmethod
    def strip_and_drop_empty(cls, value: list[str]) -> list[str]:
        return [item.strip() for item in value if item.strip()]
