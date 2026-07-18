"""Phase 8: assemble runs/{id}/report.json — honest per-source accounting."""

from __future__ import annotations

import json
from pathlib import Path

from moodboard import config
from moodboard.schema import Brief, Reference


def build_report(
    run_dir: Path,
    brief: Brief,
    fetched: dict[str, list[dict]],
    references: list[Reference],
    durations: dict[str, float],
    degraded: dict[str, dict],
    antipatterns: list[dict],
    notion_summary: dict,
    *,
    dry_run: bool,
    from_cache: str | None,
) -> dict:
    kept = [ref for ref in references if ref.keep]
    per_source = {}
    for source, items in fetched.items():
        fetched_n = len(items)
        kept_n = sum(1 for ref in kept if ref.platform == source)
        per_source[source] = {
            "fetched": fetched_n,
            "kept": kept_n,
            "failed": source in degraded,
            "est_cost_usd": round(
                config.APIFY_START_FEES_USD.get(source, 0.0)
                + fetched_n * config.APIFY_PRICES_USD.get(source, 0.0),
                4,
            ),
        }

    platforms_on_board = sorted({ref.platform for ref in kept})
    annotated = sum(
        1 for ref in kept if ref.hook_type and ref.why_it_performed and ref.steal_this
    )
    report = {
        "run_id": run_dir.name,
        "campaign": brief.campaign,
        "dry_run": dry_run,
        "from_cache": from_cache,
        "references_wanted": brief.references_wanted,
        "kept_total": len(kept),
        "platforms_on_board": platforms_on_board,
        "annotated_pct": round(100 * annotated / len(kept), 1) if kept else 0.0,
        "per_source": per_source,
        "degraded": degraded,
        "anti_patterns_found": len(antipatterns),
        "phase_durations_sec": {k: round(v, 2) for k, v in durations.items()},
        "wall_time_sec": round(sum(durations.values()), 2),
        "estimated_apify_cost_usd": round(
            sum(s["est_cost_usd"] for s in per_source.values()), 4
        ),
        "notion": notion_summary,
    }

    # Acceptance criterion 1: kept >= references_wanted, OR explain the shortfall.
    if len(kept) < brief.references_wanted:
        reasons = []
        for source, info in per_source.items():
            if info["failed"]:
                reasons.append(f"{source}: {degraded[source].get('status', 'failed')}")
            elif info["kept"] == 0 and info["fetched"] > 0:
                reasons.append(f"{source}: fetched {info['fetched']} but none scored >= 40")
            elif info["fetched"] == 0:
                reasons.append(f"{source}: fetched 0")
        report["shortfall"] = {
            "wanted": brief.references_wanted,
            "kept": len(kept),
            "per_source_reasons": reasons,
        }
    return report


def write_report(run_dir: Path, report: dict) -> Path:
    path = run_dir / "report.json"
    path.write_text(json.dumps(report, indent=2, default=str))
    return path
