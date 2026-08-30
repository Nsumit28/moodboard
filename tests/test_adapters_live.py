"""Phase 2 live smokes.

- YouTube + awards run whenever their (free) credentials exist.
- Instagram is free (Instaloader) but walled anonymously, so its smoke runs only
  when IG_SESSION_USER points at a burner with a cached `instaloader --login` session.
- TikTok / Meta Ads / Pinterest smokes are PAID: they additionally require
  RUN_PAID_SMOKES=1, so they only run after the STOP POINT 2 cost confirmation:
      RUN_PAID_SMOKES=1 uv run pytest tests/test_adapters_live.py -q
"""

import os

import pytest

from moodboard.adapters.awards import AwardsAdapter
from moodboard.adapters.instagram import InstagramAdapter
from moodboard.adapters.meta_ads import MetaAdsAdapter
from moodboard.adapters.tiktok import TikTokAdapter
from moodboard.adapters.youtube import YouTubeAdapter
from moodboard.schema import QueryPlan

PAID = os.environ.get("RUN_PAID_SMOKES") == "1"


def make_plan(**overrides) -> QueryPlan:
    data = {
        "youtube_queries": ["nike running shoes ad", "adidas running film", "hoka running commercial"],
        "instagram_hashtags": ["mumbairunners", "runningindia", "runclub", "streetrunning", "nightrun"],
        "tiktok_keywords": ["city run aesthetic", "run club culture", "running shoes style"],
        "meta_ads_searches": ["nike", "adidas", "hoka"],
        "awards_search_phrases": [
            "cannes lions running shoe campaign",
            "d&ad sportswear film winner",
            "most famous running ad ever",
        ],
    }
    data.update(overrides)
    return QueryPlan.model_validate(data)


@pytest.fixture
def run_dir(tmp_path):
    (tmp_path / "raw").mkdir()
    (tmp_path / "errors").mkdir()
    return tmp_path


@pytest.mark.skipif(not os.environ.get("YOUTUBE_API_KEY"), reason="YOUTUBE_API_KEY not set")
def test_youtube_live_smoke(run_dir):
    plan = make_plan(youtube_queries=["nike running shoes ad", "adidas running ad", "hoka running ad"])
    items = YouTubeAdapter(run_dir).fetch(plan, 10)
    assert len(items) >= 8, f"expected 8+ items, got {len(items)}"
    for item in items:
        assert int(item["statistics"].get("viewCount", 0)) > 0


@pytest.mark.skipif(
    not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("GEMINI_API_KEY")),
    reason="no LLM key",
)
def test_awards_live_smoke(run_dir):
    items = AwardsAdapter(run_dir).fetch(make_plan(), 12)
    assert len(items) >= 4, f"expected 4+ alive award items, got {len(items)}"
    for item in items:
        assert item["url"].startswith("http")
        assert item["title"]


needs_paid = pytest.mark.skipif(
    not (PAID and os.environ.get("APIFY_TOKEN")),
    reason="paid Apify smoke: set RUN_PAID_SMOKES=1 (after STOP POINT 2 sign-off)",
)


@pytest.mark.skipif(
    not os.environ.get("IG_SESSION_USER"),
    reason="Instagram (free via Instaloader) needs IG_SESSION_USER with a cached session",
)
def test_instagram_live_smoke(run_dir):
    items = InstagramAdapter(run_dir).fetch(make_plan(), 10)
    assert items, "no instagram items"
    with_engagement = [
        i for i in items if i.get("likesCount") or i.get("commentsCount") or i.get("videoPlayCount")
    ]
    assert all("url" in item or "shortCode" in item for item in items)
    assert with_engagement, "no engagement numbers on any post"


@needs_paid
def test_tiktok_live_smoke(run_dir):
    items = TikTokAdapter(run_dir).fetch(make_plan(), 10)
    assert items, "no tiktok items"
    assert any(item.get("playCount") or item.get("diggCount") for item in items)


@needs_paid
def test_meta_ads_live_smoke(run_dir):
    items = MetaAdsAdapter(run_dir).fetch(make_plan(), 10)
    assert items, "no meta ads items"


@needs_paid
def test_pinterest_live_smoke(run_dir):
    from moodboard.adapters.pinterest import PinterestAdapter

    plan = make_plan(
        pinterest_search_queries=["urban running aesthetic", "street running photography"]
    )
    items = PinterestAdapter(run_dir).fetch(plan, 10)
    assert items, "no pinterest items"
