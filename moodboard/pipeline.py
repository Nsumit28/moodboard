"""Phase 8: the full `run` pipeline — expand -> fetch -> normalize -> rank ->
annotate -> anti-patterns -> notion -> synthesis -> report.json.

Errors from one source never kill the run (working rule 8): each adapter
degrades to [] and is recorded in the report. --dry-run POSTs nothing to
Notion; --from-cache reuses a prior run's fetched items and redoes everything
downstream.
"""

from __future__ import annotations

import json
import logging
import time
from contextlib import contextmanager
from pathlib import Path

from moodboard import config
from moodboard.adapters import REGISTRY
from moodboard.annotate import annotate
from moodboard.antipatterns import anti_patterns
from moodboard.expand import expand, load_brief, load_plan
from moodboard.normalize import normalize
from moodboard.notion_out import write_board
from moodboard.rank import rank
from moodboard.report import build_report, write_report
from moodboard.schema import Brief, QueryPlan
from moodboard.synthesis import write_synthesis

log = logging.getLogger("moodboard.pipeline")


def _sources_for(brief: Brief) -> list[str]:
    return [p for p in brief.platforms if p in REGISTRY]


def _collect(
    plan: QueryPlan, brief: Brief, run_dir: Path, force: bool
) -> tuple[dict[str, list[dict]], dict[str, dict]]:
    fetched: dict[str, list[dict]] = {}
    degraded: dict[str, dict] = {}
    for source in _sources_for(brief):
        adapter = REGISTRY[source](run_dir, force=force)
        fetched[source] = adapter.fetch(plan, None)
        error_file = run_dir / "errors" / f"{source}.json"
        if error_file.exists():
            degraded[source] = json.loads(error_file.read_text())
    (run_dir / "fetched.json").write_text(json.dumps(fetched, indent=2, default=str))
    return fetched, degraded


def _load_cached(cache_run_dir: Path, brief: Brief) -> tuple[dict[str, list[dict]], dict[str, dict]]:
    fetched_path = cache_run_dir / "fetched.json"
    if not fetched_path.exists():
        raise FileNotFoundError(f"no fetched.json in {cache_run_dir} — cannot use --from-cache")
    fetched = json.loads(fetched_path.read_text())
    degraded = {}
    errors_dir = cache_run_dir / "errors"
    if errors_dir.exists():
        for error_file in errors_dir.glob("*.json"):
            degraded[error_file.stem] = json.loads(error_file.read_text())
    return fetched, degraded


def run_pipeline(
    brief_path: str, *, dry_run: bool = False, from_cache: str | None = None, force: bool = False
) -> dict:
    brief = load_brief(brief_path)
    durations: dict[str, float] = {}

    @contextmanager
    def phase(name: str):
        start = time.monotonic()
        try:
            yield
        finally:
            durations[name] = durations.get(name, 0.0) + (time.monotonic() - start)

    if from_cache:
        run_dir = config.RUNS_DIR / from_cache
        if not run_dir.exists():
            raise FileNotFoundError(f"run {from_cache} not found under {config.RUNS_DIR}")
        plan = load_plan(run_dir)
        with phase("fetch"):
            fetched, degraded = _load_cached(run_dir, brief)
        log.info("from-cache %s: reusing %d sources", from_cache, len(fetched))
    else:
        run_dir = config.new_run_dir()
        with phase("expand"):
            plan = expand(brief, run_dir)
        with phase("fetch"):
            fetched, degraded = _collect(plan, brief, run_dir, force)

    with phase("normalize"):
        references = normalize(fetched)
        (run_dir / "normalized.json").write_text(
            json.dumps([r.model_dump() for r in references], indent=2, default=str)
        )
    with phase("rank"):
        rank(brief, references, run_dir)
    with phase("annotate"):
        annotate(brief, references, run_dir)
    with phase("antipatterns"):
        antipatterns = anti_patterns(brief, run_dir)
    with phase("notion"):
        board_summary = write_board(references, brief.campaign, dry_run=dry_run)
    with phase("synthesis"):
        synth_summary = write_synthesis(
            brief, references, antipatterns, run_dir, dry_run=dry_run
        )

    notion_summary = {"board": board_summary, "synthesis": synth_summary}
    report = build_report(
        run_dir, brief, fetched, references, durations, degraded, antipatterns,
        notion_summary, dry_run=dry_run, from_cache=from_cache,
    )
    write_report(run_dir, report)
    log.info("report written to %s", run_dir / "report.json")
    return report
