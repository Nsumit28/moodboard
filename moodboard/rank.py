"""Phase 4: LLM ranking of normalized references against the brief.

Batches of 20 per call (Sonnet-tier model — judgment matters). Per id the
model returns relevance_score 0-100, keep bool, score_reason (<=30 words).
Scores are clamped to [0, 100]; ids the model invents are dropped; ids it
misses score 0 with reason "unscored" (logged). Final keep = top
references_wanted by score with a minimum score of 40. Percentile is context
for the model, not a mechanical multiplier.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from pydantic import BaseModel, Field

from moodboard import config, llm
from moodboard.schema import Brief, Reference

log = logging.getLogger("moodboard.rank")

BATCH_SIZE = 20
MIN_SCORE = 40


class RankEntry(BaseModel):
    id: str
    relevance_score: int
    keep: bool = True
    score_reason: str = ""


class RankResponse(BaseModel):
    scores: list[RankEntry] = Field(min_length=1)


def _summarize(ref: Reference) -> str:
    metric_bits = []
    for label, value in (
        ("views", ref.metrics.views),
        ("likes", ref.metrics.likes),
        ("comments", ref.metrics.comments),
        ("saves", ref.metrics.saves),
    ):
        if value is not None:
            metric_bits.append(f"{label} {value:,}")
    percentile = (
        f"p{int(ref.platform_percentile * 100)}" if ref.platform_percentile is not None else "p?"
    )
    why = (ref.raw or {}).get("why_famous")
    parts = [
        f"id={ref.id[:12]}",
        ref.platform,
        f"title={ref.title!r}" if ref.title else "untitled",
        f"by {ref.creator}" if ref.creator else "",
        ", ".join(metric_bits) or "no metrics",
        percentile,
        f"famous_for={why!r}" if why else "",
    ]
    return " | ".join(part for part in parts if part)


def build_prompt(brief: Brief, batch: list[Reference]) -> str:
    lines = "\n".join(_summarize(ref) for ref in batch)
    return f"""You are ranking creative references for an ad-campaign mood \
board. Judge each reference's RELEVANCE as creative inspiration for this brief:

- campaign: {brief.campaign}
- category: {brief.category}
- brand adjectives: {", ".join(brief.brand_adjectives)}
- audience: {brief.audience}
- must avoid: {"; ".join(brief.avoid) if brief.avoid else "(none)"}

Scoring rules:
- relevance_score 0-100: does this piece teach this campaign something? \
Content unrelated to the category or audience scores under 30. Content that \
embodies the avoid list scores low. High performance in the metrics or \
percentile is context, not a multiplier — a hugely viral but irrelevant piece \
still scores low.
- keep: true when the piece belongs on the board.
- score_reason: max 30 words, specific to the piece.

References (one per line, keyed by id):
{lines}

Return JSON with exactly this shape, one entry PER id above, using the exact \
id strings shown:
{{
  "scores": [
    {{"id": "...", "relevance_score": 0, "keep": false, "score_reason": "..."}}
  ]
}}"""


def _clamp(score: int) -> int:
    return max(0, min(100, score))


def rank(brief: Brief, references: list[Reference], run_dir: Path) -> list[Reference]:
    """Scores every reference in place, sets keep flags, writes ranked.json."""
    by_short_id = {ref.id[:12]: ref for ref in references}
    for start in range(0, len(references), BATCH_SIZE):
        batch = references[start : start + BATCH_SIZE]
        response = llm.call_json(
            config.SONNET_MODEL,
            build_prompt(brief, batch),
            RankResponse,
            run_dir,
            f"rank_batch_{start // BATCH_SIZE}",
            max_tokens=8000,
        )
        batch_ids = {ref.id[:12] for ref in batch}
        seen_ids = set()
        for entry in response.scores:
            short_id = entry.id[:12]
            if short_id not in batch_ids:
                log.warning("rank: dropping unknown id %r from model output", entry.id)
                continue
            seen_ids.add(short_id)
            ref = by_short_id[short_id]
            ref.relevance_score = _clamp(entry.relevance_score)
            ref.keep = entry.keep
            ref.score_reason = entry.score_reason[:300]
        for ref in batch:
            if ref.id[:12] not in seen_ids:
                log.warning("rank: model omitted id %s — scoring 0 'unscored'", ref.id[:12])
                ref.relevance_score = 0
                ref.keep = False
                ref.score_reason = "unscored"

    # Final keep: top references_wanted by score, minimum score 40.
    eligible = [
        ref
        for ref in references
        if (ref.relevance_score or 0) >= MIN_SCORE and ref.keep is not False
    ]
    eligible.sort(key=lambda ref: ref.relevance_score or 0, reverse=True)
    kept_ids = {ref.id for ref in eligible[: brief.references_wanted]}
    for ref in references:
        ref.keep = ref.id in kept_ids

    ranked_path = run_dir / "ranked.json"
    ranked_path.write_text(
        json.dumps([ref.model_dump() for ref in references], indent=2, default=str)
    )
    log.info(
        "ranked %d references, kept %d (min score %d); saved to %s",
        len(references), len(kept_ids), MIN_SCORE, ranked_path,
    )
    return references
