"""Phase 4 live tests — real LLM ranking over the latest run's normalized data.

Needs an LLM key plus at least one `runs/{id}/normalized.json` produced by a
real collection run (no Apify spend here — refs are reused from disk).
"""

import json
import os
from pathlib import Path

import pytest

from moodboard import config
from moodboard.expand import load_brief
from moodboard.rank import rank
from moodboard.schema import Reference

REPO_ROOT = Path(__file__).parent.parent

pytestmark = pytest.mark.skipif(
    not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("GEMINI_API_KEY")),
    reason="live test: no LLM key",
)


def latest_normalized() -> list[Reference] | None:
    candidates = sorted(config.RUNS_DIR.glob("*/normalized.json"), reverse=True)
    if not candidates:
        return None
    data = json.loads(candidates[0].read_text())
    return [Reference.model_validate(item) for item in data]


@pytest.fixture
def refs():
    loaded = latest_normalized()
    if not loaded:
        pytest.skip("no runs/*/normalized.json yet — do a collection run first")
    return loaded[:24]


def test_decoy_scores_under_30_and_gets_cut(refs, tmp_path):
    brief = load_brief(REPO_ROOT / "briefs" / "shoes.yaml")
    decoy = Reference.model_validate(
        json.loads((Path(__file__).parent / "fixtures" / "decoy.json").read_text())
    )
    ranked = rank(brief, refs + [decoy], tmp_path)
    decoy_ranked = next(r for r in ranked if r.id == decoy.id)
    assert decoy_ranked.relevance_score < 30, (
        f"decoy scored {decoy_ranked.relevance_score}: ranking is not reading content"
    )
    assert decoy_ranked.keep is False


def test_score_distribution_has_four_distinct_values(refs, tmp_path):
    if len(refs) < 20:
        pytest.skip(f"only {len(refs)} refs in latest run — need 20+")
    brief = load_brief(REPO_ROOT / "briefs" / "shoes.yaml")
    ranked = rank(brief, refs, tmp_path)
    distinct = {r.relevance_score for r in ranked if r.relevance_score is not None}
    assert len(distinct) >= 4, f"only {len(distinct)} distinct scores — model is flat-scoring"
