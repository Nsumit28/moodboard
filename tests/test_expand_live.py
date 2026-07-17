"""Phase 1 live test — runs when an LLM key (Anthropic or Gemini) is set."""

import os
from pathlib import Path

import pytest

from moodboard.expand import expand, load_brief

pytestmark = pytest.mark.skipif(
    not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("GEMINI_API_KEY")),
    reason="live test pending credential: no ANTHROPIC_API_KEY or GEMINI_API_KEY",
)

REPO_ROOT = Path(__file__).parent.parent


def test_live_expand_on_shoes_brief(tmp_path):
    brief = load_brief(REPO_ROOT / "briefs" / "shoes.yaml")
    plan = expand(brief, tmp_path)

    assert 3 <= len(plan.youtube_queries) <= 6
    assert 5 <= len(plan.instagram_hashtags) <= 10
    assert 3 <= len(plan.tiktok_keywords) <= 6
    assert len(plan.meta_ads_searches) >= 3
    assert 3 <= len(plan.awards_search_phrases) <= 5

    text_queries = (
        plan.youtube_queries
        + plan.tiktok_keywords
        + plan.meta_ads_searches
        + plan.awards_search_phrases
    )
    for query in text_queries:
        assert query.strip().lower() not in {"running shoes", "shoes"}, query

    joined = " ".join(text_queries + plan.instagram_hashtags).lower()
    competitor_hits = sum(1 for c in brief.competitors if c.lower() in joined)
    assert competitor_hits >= 3, f"only {competitor_hits} competitor names in plan"
