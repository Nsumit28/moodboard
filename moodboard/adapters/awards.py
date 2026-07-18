"""Phase 2e: awards and classic campaigns.

Two paths, chosen by LLM provider:

- anthropic: the SPEC.md flow — one web-search-backed call returns campaigns
  as JSON, then every URL is HEAD-checked and dead ones dropped; <4 survivors
  triggers one YouTube-only retry.
- gemini (free tier): Google Search grounding has ZERO free-tier quota (every
  grounded call 429s — verified 2026-07-18), so the call runs ungrounded on
  the model's knowledge of famous campaigns, and each campaign is resolved to
  a real URL via the (free) YouTube Data API. Falls back to HEAD-checking the
  model's own URLs if YOUTUBE_API_KEY is missing. Deviation in PROGRESS.md.
"""

from __future__ import annotations

import logging

import httpx
from pydantic import BaseModel, Field

from moodboard import config, llm
from moodboard.adapters.base import AdapterError, BaseAdapter, http_get_json
from moodboard.adapters.youtube import SEARCH_URL
from moodboard.schema import QueryPlan

log = logging.getLogger("moodboard.adapters.awards")


class AwardItem(BaseModel):
    url: str | None = None
    title: str
    brand: str | None = None
    year: int | str | None = None
    why_famous: str | None = None


class AwardsResponse(BaseModel):
    items: list[AwardItem] = Field(min_length=1)


def build_prompt(plan: QueryPlan, grounded: bool) -> str:
    phrases = "; ".join(plan.awards_search_phrases)
    action = (
        "Search the web for" if grounded else "From your knowledge, list"
    )
    return f"""{action} canonical, widely celebrated ad campaigns matching \
these research phrases: {phrases}.

Return 8-12 REAL campaigns: Cannes Lions winners, D&AD winners, Ads of the \
World entries, and famous hero films. Only include campaigns you are certain \
exist. For each: title (the campaign's official name), brand, year, and \
why_famous (one line). Include the campaign film's URL as "url" when you are \
confident of the exact address (prefer youtube.com and adsoftheworld.com); \
omit "url" if unsure.

Return JSON with exactly this shape:
{{
  "items": [
    {{"url": "...", "title": "...", "brand": "...", "year": 2019, "why_famous": "one line"}}
  ]
}}"""


YOUTUBE_ONLY = (
    "\n\nIMPORTANT: only return youtube.com/watch or youtu.be links — no other domains."
)


class AwardsAdapter(BaseAdapter):
    name = "awards"

    def _fetch(self, plan: QueryPlan, limit: int) -> list[dict]:
        provider = config.llm_provider()
        if provider is None:
            raise AdapterError(
                "no LLM key set",
                status="missing_credential",
                hint="set ANTHROPIC_API_KEY or GEMINI_API_KEY",
            )
        if provider == "anthropic":
            return self._fetch_grounded(plan, limit)
        return self._fetch_knowledge(plan, limit)

    # --- anthropic: web-search-backed (original spec flow) -------------------
    def _fetch_grounded(self, plan: QueryPlan, limit: int) -> list[dict]:
        prompt = build_prompt(plan, grounded=True)
        response = llm.call_json(
            config.SONNET_MODEL, prompt, AwardsResponse, self.run_dir, "awards",
            web_search=True, max_tokens=4000,
        )
        self.record_raw("llm_items", [item.model_dump() for item in response.items])
        alive = self._filter_alive(response.items)
        if len(alive) < 4:
            log.info("only %d awards URLs alive — retrying YouTube-only", len(alive))
            retry_response = llm.call_json(
                config.SONNET_MODEL, prompt + YOUTUBE_ONLY, AwardsResponse,
                self.run_dir, "awards_retry", web_search=True, max_tokens=4000,
            )
            self.record_raw("llm_items_retry", [i.model_dump() for i in retry_response.items])
            alive = self._filter_alive(retry_response.items) or alive
        return [item.model_dump() for item in alive[:limit]]

    # --- gemini free tier: knowledge + YouTube API URL resolution -------------
    def _fetch_knowledge(self, plan: QueryPlan, limit: int) -> list[dict]:
        prompt = build_prompt(plan, grounded=False)
        response = llm.call_json(
            config.SONNET_MODEL, prompt, AwardsResponse, self.run_dir, "awards",
            max_tokens=4000,
        )
        self.record_raw("llm_items", [item.model_dump() for item in response.items])

        youtube_key = config.env("YOUTUBE_API_KEY")
        if not youtube_key:
            log.info("no YOUTUBE_API_KEY — falling back to HEAD-checking model URLs")
            alive = self._filter_alive(response.items)
            return [item.model_dump() for item in alive[:limit]]

        resolved: list[dict] = []
        seen_video_ids: set[str] = set()
        for item in response.items[:limit]:
            query = " ".join(part for part in (item.brand, item.title, "ad") if part)
            data = http_get_json(
                SEARCH_URL,
                params={
                    "part": "snippet",
                    "q": query,
                    "type": "video",
                    "maxResults": 1,
                    "key": youtube_key,
                },
            )
            self.record_raw(f"yt_resolve:{query}", data)
            hits = data.get("items") or []
            if not hits:
                continue
            video_id = (hits[0].get("id") or {}).get("videoId")
            if not video_id or video_id in seen_video_ids:
                continue
            seen_video_ids.add(video_id)
            resolved.append(
                {
                    **item.model_dump(),
                    "url": f"https://www.youtube.com/watch?v={video_id}",
                    "videoId": video_id,
                    "yt_snippet": hits[0].get("snippet", {}),
                }
            )
        return resolved

    # --- shared helpers -------------------------------------------------------
    def _filter_alive(self, items: list[AwardItem]) -> list[AwardItem]:
        alive, results = [], {}
        for item in items:
            if not item.url:
                continue
            ok = self.url_alive(item.url)
            results[item.url] = ok
            if ok:
                alive.append(item)
        self.record_raw("head_check", results)
        return alive

    def url_alive(self, url: str) -> bool:
        try:
            response = httpx.head(url, follow_redirects=True, timeout=10)
        except httpx.HTTPError:
            return False
        # Many ad-industry sites reject HEAD or block bots with 403/405 while
        # the page itself is fine in a browser — treat those as alive.
        return response.status_code < 400 or response.status_code in (403, 405)
