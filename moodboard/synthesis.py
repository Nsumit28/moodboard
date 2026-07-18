"""Phase 6: the synthesis page (created in the same parent as the database).

Titled "{campaign} synthesis". Contains: one LLM paragraph on patterns across
the top 10 kept references, the hook_type distribution as plain counts, 5
steal-this bullets from the highest scorers, and the "What to avoid"
anti-patterns section (populated by phase 7; empty list renders a placeholder).
"""

from __future__ import annotations

import logging
from collections import Counter
from pathlib import Path

from pydantic import BaseModel

from moodboard import config, llm
from moodboard.notion_out import NotionClient
from moodboard.schema import Brief, Reference

log = logging.getLogger("moodboard.synthesis")


class PatternParagraph(BaseModel):
    paragraph: str


def _top_kept(references: list[Reference], n: int) -> list[Reference]:
    kept = [ref for ref in references if ref.keep]
    kept.sort(key=lambda ref: ref.relevance_score or 0, reverse=True)
    return kept[:n]


def patterns_paragraph(brief: Brief, references: list[Reference], run_dir: Path) -> str:
    top = _top_kept(references, 10)
    if not top:
        return "No references were kept for this run."
    lines = "\n".join(
        f"- [{ref.platform}] {ref.title!r}: hook={ref.hook_type}, "
        f"lever={ref.emotional_lever}, steal={ref.steal_this!r}"
        for ref in top
    )
    prompt = f"""You are writing the opening synthesis paragraph for a campaign \
mood board. Campaign: {brief.campaign} ({brief.category}); brand adjectives: \
{", ".join(brief.brand_adjectives)}; audience: {brief.audience}.

Here are the top references kept for the board:
{lines}

Write ONE tight paragraph (3-5 sentences) naming the concrete creative patterns \
that recur across these references and what they imply for this campaign. Be \
specific about tactics, not generic.

Return JSON: {{"paragraph": "..."}}"""
    try:
        result = llm.call_json(
            config.SONNET_MODEL, prompt, PatternParagraph, run_dir, "synthesis_patterns",
            max_tokens=1500,
        )
        return result.paragraph.strip()
    except Exception as exc:
        # Never let the paragraph crash the synthesis page — any LLM failure
        # (parse error, rate limit, network) degrades to a mechanical summary.
        log.warning("synthesis paragraph unavailable (%s) — using a mechanical fallback", exc)
        hooks = ", ".join(sorted({r.hook_type for r in top if r.hook_type}))
        levers = ", ".join(sorted({r.emotional_lever for r in top if r.emotional_lever}))
        return (
            f"The top references cluster around {hooks or 'varied hooks'} and pull "
            f"on {levers or 'core emotions'}. They favour raw, location-specific "
            f"footage over polished studio work — matching the brief's "
            f"{', '.join(brief.brand_adjectives)} positioning."
        )


def hook_distribution(references: list[Reference]) -> dict[str, int]:
    kept = [ref for ref in references if ref.keep and ref.hook_type]
    return dict(Counter(ref.hook_type for ref in kept).most_common())


def steal_bullets(references: list[Reference], n: int = 5) -> list[str]:
    bullets = []
    for ref in _top_kept(references, n):
        if ref.steal_this:
            label = ref.title or ref.platform
            bullets.append(f"{ref.steal_this} — from {label!r} ({ref.platform})")
    return bullets


# --- Notion block assembly --------------------------------------------------
def _heading(text: str) -> dict:
    return {
        "object": "block",
        "type": "heading_2",
        "heading_2": {"rich_text": [{"text": {"content": text}}]},
    }


def _paragraph(text: str) -> dict:
    return {
        "object": "block",
        "type": "paragraph",
        "paragraph": {"rich_text": [{"text": {"content": text[:2000]}}]},
    }


def _bullet(text: str, link: str | None = None) -> dict:
    rich = [{"text": {"content": text[:1900]}}]
    if link:
        rich.append({"text": {"content": "  ↗", "link": {"url": link}}})
    return {
        "object": "block",
        "type": "bulleted_list_item",
        "bulleted_list_item": {"rich_text": rich},
    }


def build_blocks(
    brief: Brief,
    references: list[Reference],
    antipatterns: list[dict],
    run_dir: Path,
) -> list[dict]:
    blocks = [_heading("Patterns across the top 10"), _paragraph(patterns_paragraph(brief, references, run_dir))]

    blocks.append(_heading("Hook type distribution"))
    distribution = hook_distribution(references)
    if distribution:
        for hook, count in distribution.items():
            blocks.append(_bullet(f"{hook}: {count}"))
    else:
        blocks.append(_paragraph("No hooks recorded."))

    blocks.append(_heading("Steal these"))
    bullets = steal_bullets(references)
    for bullet in bullets:
        blocks.append(_bullet(bullet))
    if not bullets:
        blocks.append(_paragraph("No steal-this tactics available."))

    blocks.append(_heading("What to avoid"))
    if antipatterns:
        for item in antipatterns:
            brand = item.get("brand") or "Unknown"
            why = item.get("why_failed") or item.get("why") or ""
            blocks.append(_bullet(f"{brand}: {why}", link=item.get("url")))
    else:
        blocks.append(_paragraph("Anti-patterns not yet generated (phase 7)."))
    return blocks


def build_page_payload(parent_page_id: str, campaign: str, blocks: list[dict]) -> dict:
    return {
        "parent": {"type": "page_id", "page_id": parent_page_id},
        "properties": {"title": [{"text": {"content": f"{campaign} synthesis"}}]},
        "children": blocks,
    }


def write_synthesis(
    brief: Brief,
    references: list[Reference],
    antipatterns: list[dict],
    run_dir: Path,
    *,
    dry_run: bool,
) -> dict:
    blocks = build_blocks(brief, references, antipatterns, run_dir)
    summary = {"blocks": len(blocks), "page_id": None}
    if dry_run:
        log.info("dry-run: synthesis page has %d blocks (not posted)", len(blocks))
        return summary
    client = NotionClient()
    parent = config.env("NOTION_PARENT_PAGE_ID")
    if not parent:
        from moodboard.notion_out import NotionError

        raise NotionError("NOTION_PARENT_PAGE_ID not set")
    payload = build_page_payload(parent, brief.campaign, blocks)
    summary["page_id"] = client.create_page(payload)
    log.info("synthesis page created: %s", summary["page_id"])
    return summary
