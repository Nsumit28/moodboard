"""Phase 1: brief intake and query expansion (brief YAML -> QueryPlan)."""

from __future__ import annotations

import logging
from pathlib import Path

import yaml

from moodboard import config, llm
from moodboard.schema import Brief, QueryPlan

log = logging.getLogger("moodboard.expand")


def load_brief(path: str | Path) -> Brief:
    with open(path) as handle:
        data = yaml.safe_load(handle)
    return Brief.model_validate(data)


def build_prompt(brief: Brief) -> str:
    adjectives = ", ".join(brief.brand_adjectives)
    competitors = ", ".join(brief.competitors)
    avoid = "; ".join(brief.avoid) if brief.avoid else "(nothing listed)"
    formats = ", ".join(brief.formats)
    return f"""You are planning social-media research for an ad-campaign mood board. \
The goal is to surface HIGH-PERFORMING, creatively relevant reference content — \
ads, reels, and films a creative team would steal tactics from.

Campaign brief:
- campaign: {brief.campaign}
- category: {brief.category}
- brand adjectives: {adjectives}
- audience: {brief.audience}
- desired formats: {formats}
- competitors: {competitors}
- must avoid: {avoid}

Produce a query plan. Rules:
- Every query must be specific. Fold in the brand adjectives, the audience's \
world (their cities, slang, routines), or a competitor name. Never emit a bare \
category term like "{brief.category}" on its own.
- Honor the avoid list: no queries that would mostly surface {avoid}.
- youtube_queries: 3-6 queries aimed at ads, brand films, and viral spots.
- instagram_hashtags: 5-10 hashtags, lowercase, no spaces, NO "#" prefix.
- tiktok_keywords: 3-6 keyword phrases people actually type on TikTok.
- meta_ads_searches: one entry per competitor brand name ({competitors}), plus \
2-3 category search terms.
- awards_search_phrases: 3-5 phrases for finding award-winning / canonical \
campaigns in this category (Cannes Lions, D&AD, famous hero films).
- pinterest_search_queries: 3-6 visual/aesthetic searches for mood-board \
imagery (styles, scenes, photography looks — not product names).

Return JSON with exactly this shape:
{{
  "youtube_queries": ["...", "..."],
  "instagram_hashtags": ["...", "..."],
  "tiktok_keywords": ["...", "..."],
  "meta_ads_searches": ["...", "..."],
  "awards_search_phrases": ["...", "..."],
  "pinterest_search_queries": ["...", "..."]
}}"""


def expand(brief: Brief, run_dir: Path) -> QueryPlan:
    plan = llm.call_json(
        config.SONNET_MODEL,
        build_prompt(brief),
        QueryPlan,
        run_dir,
        "query_plan",
    )
    plan_path = run_dir / "query_plan.json"
    plan_path.write_text(plan.model_dump_json(indent=2))
    log.info("query plan saved to %s", plan_path)
    return plan


def load_plan(run_dir: Path) -> QueryPlan:
    return QueryPlan.model_validate_json((run_dir / "query_plan.json").read_text())
