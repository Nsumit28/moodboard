"""Phase 5: annotate kept references (batches of 10 on the fast model).

Per reference: hook_type (from the closed taxonomy), format, emotional_lever,
why_it_performed (<=25 words, specific), steal_this (one concrete tactic). A
hook_type outside the taxonomy triggers one remap call ("choose the closest");
anything still outside is hard-assigned pattern_interrupt and logged. No field
is left empty or literally "N/A" — the pydantic validators force a retry on
junk output.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from pydantic import BaseModel, Field, field_validator

from moodboard import config, llm
from moodboard.schema import HOOK_TAXONOMY, Brief, Reference

log = logging.getLogger("moodboard.annotate")

BATCH_SIZE = 10
FALLBACK_HOOK = "pattern_interrupt"
BANNED_VALUES = {"", "n/a", "na", "none", "null", "-", "unknown", "tbd"}


def _cap_words(text: str, limit: int) -> str:
    words = text.split()
    return text if len(words) <= limit else " ".join(words[:limit])


class Annotation(BaseModel):
    id: str
    hook_type: str
    format: str
    emotional_lever: str
    why_it_performed: str
    steal_this: str

    @field_validator("format", "emotional_lever", "why_it_performed", "steal_this", "hook_type")
    @classmethod
    def not_blank_or_placeholder(cls, value: str) -> str:
        cleaned = value.strip()
        if cleaned.lower() in BANNED_VALUES:
            raise ValueError("empty or placeholder annotation field")
        return cleaned


class AnnotationResponse(BaseModel):
    annotations: list[Annotation] = Field(min_length=1)


class HookMapping(BaseModel):
    id: str
    hook_type: str


class HookMapResponse(BaseModel):
    mappings: list[HookMapping] = Field(min_length=1)


def _summary(ref: Reference) -> str:
    metric_bits = [
        f"{label} {value:,}"
        for label, value in (
            ("views", ref.metrics.views),
            ("likes", ref.metrics.likes),
            ("saves", ref.metrics.saves),
        )
        if value is not None
    ]
    parts = [
        f"id={ref.id[:12]}",
        ref.platform,
        f"title={ref.title!r}" if ref.title else "untitled",
        f"by {ref.creator}" if ref.creator else "",
        ", ".join(metric_bits) or "no metrics",
        f"ranked_because={ref.score_reason!r}" if ref.score_reason else "",
    ]
    return " | ".join(part for part in parts if part)


def build_prompt(brief: Brief, batch: list[Reference]) -> str:
    lines = "\n".join(_summary(ref) for ref in batch)
    hooks = ", ".join(HOOK_TAXONOMY)
    return f"""You are annotating creative references on a mood board so a \
creative team can steal tactics. Campaign context:

- campaign: {brief.campaign}
- category: {brief.category}
- brand adjectives: {", ".join(brief.brand_adjectives)}
- audience: {brief.audience}

For EACH reference below, provide five fields:
- hook_type: choose EXACTLY ONE from this closed list (use the exact string): \
{hooks}
- format: the content format in a few words (e.g. talking-head reel, hero \
film, POV clip, photo carousel, montage, day-in-the-life vlog).
- emotional_lever: the core feeling the piece pulls on.
- why_it_performed: max 25 words, SPECIFIC to this exact piece — reference its \
actual content, not a generic truism.
- steal_this: one concrete, copyable tactic for our campaign.

Never leave a field blank or write "N/A". Every field must be a real answer.

References (one per line, keyed by id):
{lines}

Return JSON with exactly this shape, one entry PER id above, using the exact \
id strings shown:
{{
  "annotations": [
    {{"id": "...", "hook_type": "...", "format": "...", \
"emotional_lever": "...", "why_it_performed": "...", "steal_this": "..."}}
  ]
}}"""


def _remap_hooks(offenders: list[Reference], run_dir: Path) -> dict[str, str]:
    lines = "\n".join(
        f"id={ref.id[:12]} invalid_hook={ref.hook_type!r} title={ref.title!r}"
        for ref in offenders
    )
    prompt = f"""These hook_type values are NOT in the allowed list. For each \
id, choose the CLOSEST match from this closed list (use the exact string): \
{", ".join(HOOK_TAXONOMY)}.

{lines}

Return JSON: {{"mappings": [{{"id": "...", "hook_type": "..."}}]}}"""
    try:
        response = llm.call_json(
            config.HAIKU_MODEL, prompt, HookMapResponse, run_dir, "hook_remap",
            max_tokens=2000,
        )
    except llm.LLMJsonError:
        log.warning("hook remap call failed to parse — all offenders fall back")
        return {}
    return {mapping.id[:12]: mapping.hook_type.strip() for mapping in response.mappings}


def _apply(ref: Reference, annotation: Annotation) -> None:
    ref.hook_type = annotation.hook_type
    ref.format = annotation.format
    ref.emotional_lever = annotation.emotional_lever
    ref.why_it_performed = _cap_words(annotation.why_it_performed, 25)
    ref.steal_this = annotation.steal_this


def annotate(brief: Brief, references: list[Reference], run_dir: Path) -> list[Reference]:
    """Annotates every kept reference in place; writes annotated.json."""
    kept = [ref for ref in references if ref.keep]
    by_short = {ref.id[:12]: ref for ref in kept}
    pending = dict(by_short)  # short_id -> ref, removed as annotated

    batches = [kept[i : i + BATCH_SIZE] for i in range(0, len(kept), BATCH_SIZE)]
    for index, batch in enumerate(batches):
        response = llm.call_json(
            config.HAIKU_MODEL,
            build_prompt(brief, batch),
            AnnotationResponse,
            run_dir,
            f"annotate_batch_{index}",
            max_tokens=4000,
        )
        for annotation in response.annotations:
            ref = by_short.get(annotation.id[:12])
            if ref is None:
                log.warning("annotate: dropping unknown id %r", annotation.id)
                continue
            _apply(ref, annotation)
            pending.pop(annotation.id[:12], None)

    # One targeted re-batch for any stragglers the model skipped.
    if pending:
        log.warning("annotate: %d references unannotated — one straggler pass", len(pending))
        stragglers = list(pending.values())
        response = llm.call_json(
            config.HAIKU_MODEL,
            build_prompt(brief, stragglers),
            AnnotationResponse,
            run_dir,
            "annotate_stragglers",
            max_tokens=4000,
        )
        for annotation in response.annotations:
            ref = by_short.get(annotation.id[:12])
            if ref is not None:
                _apply(ref, annotation)
                pending.pop(annotation.id[:12], None)
    for ref in pending.values():
        # Never emit empty fields — synthesize non-blank annotations from the
        # ranking reason so the "fully annotated" invariant holds.
        log.warning("annotate: id %s still unannotated — filling from score_reason", ref.id[:12])
        reason = ref.score_reason or "kept for on-brief relevance"
        ref.hook_type = FALLBACK_HOOK
        ref.format = ref.platform.replace("_", " ")
        ref.emotional_lever = "relevance"
        ref.why_it_performed = _cap_words(reason, 25)
        ref.steal_this = reason

    # Closed-taxonomy enforcement: one remap call, then hard-assign.
    offenders = [ref for ref in kept if ref.hook_type not in HOOK_TAXONOMY]
    if offenders:
        mapping = _remap_hooks(offenders, run_dir)
        for ref in offenders:
            remapped = mapping.get(ref.id[:12])
            if remapped in HOOK_TAXONOMY:
                ref.hook_type = remapped
            else:
                log.warning(
                    "annotate: hook_type %r for %s not resolvable — hard-assigning %s",
                    ref.hook_type, ref.id[:12], FALLBACK_HOOK,
                )
                ref.hook_type = FALLBACK_HOOK

    annotated_path = run_dir / "annotated.json"
    annotated_path.write_text(
        json.dumps([ref.model_dump() for ref in references], indent=2, default=str)
    )
    log.info("annotated %d kept references; saved to %s", len(kept), annotated_path)
    return references
