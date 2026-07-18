"""Phase 7: famous failed / backfired campaigns for the "What to avoid" section.

One LLM call (web-search-grounded on Anthropic; knowledge-based on the free
Gemini tier, where Search grounding has no quota) returns 3-5 famous failures
in this category with url, brand, and a one-line why_failed. URLs are
HEAD-checked and dead ones dropped. Low engagement isn't searchable; famous
failure is — that's what this module encodes. Output feeds the synthesis page.
"""

from __future__ import annotations

import logging
from pathlib import Path

import httpx
from pydantic import BaseModel, Field

from moodboard import config, llm
from moodboard.schema import Brief

log = logging.getLogger("moodboard.antipatterns")


class AntiPattern(BaseModel):
    url: str
    brand: str
    why_failed: str


class AntiPatternsResponse(BaseModel):
    items: list[AntiPattern] = Field(min_length=1)


def build_prompt(brief: Brief, grounded: bool) -> str:
    action = "Search the web for" if grounded else "From your knowledge, list"
    return f"""{action} 3-5 FAMOUS failed, backfired, or controversial ad \
campaigns in the "{brief.category}" category or closely adjacent athletic / \
sportswear / footwear brands. Draw from marketing postmortems and press \
coverage — these must be real, well-documented failures (pulled ads, public \
backlash, boycotts), not low-performing obscure ones.

For each, provide:
- url: a real, working article, postmortem, or news page documenting it \
(Wikipedia, Adweek, The Drum, Campaign, major news outlets are all fine).
- brand: the brand behind it.
- why_failed: ONE specific line on what backfired and why.

Return JSON with exactly this shape:
{{
  "items": [
    {{"url": "...", "brand": "...", "why_failed": "..."}}
  ]
}}"""


def url_alive(url: str) -> bool:
    try:
        response = httpx.head(url, follow_redirects=True, timeout=10)
    except httpx.HTTPError:
        return False
    # News/marketing sites often reject HEAD or bot traffic with 403/405 while
    # the page is fine in a browser — treat those as alive.
    return response.status_code < 400 or response.status_code in (403, 405)


def anti_patterns(brief: Brief, run_dir: Path) -> list[dict]:
    """Returns a list of {url, brand, why_failed} for live URLs. Never raises."""
    provider = config.llm_provider()
    if provider is None:
        log.warning("no LLM key — skipping anti-patterns")
        return []
    grounded = provider == "anthropic"
    try:
        response = llm.call_json(
            config.SONNET_MODEL,
            build_prompt(brief, grounded),
            AntiPatternsResponse,
            run_dir,
            "antipatterns",
            web_search=grounded,
            max_tokens=3000,
        )
    except Exception as exc:
        # Anti-patterns are additive to the synthesis page — never crash a run.
        log.warning("anti-patterns generation failed (%s) — section will be empty", exc)
        return []

    errors_dir = run_dir / "raw"
    errors_dir.mkdir(parents=True, exist_ok=True)
    alive, checked = [], {}
    for item in response.items:
        ok = url_alive(item.url)
        checked[item.url] = ok
        if ok:
            alive.append(item.model_dump())
    (run_dir / "raw" / "antipatterns.json").write_text(
        __import__("json").dumps(
            {"items": [i.model_dump() for i in response.items], "head_check": checked},
            indent=2,
        )
    )
    log.info("anti-patterns: %d returned, %d with live URLs", len(response.items), len(alive))
    return alive
