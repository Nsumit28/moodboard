"""Phase 8: pipeline orchestration, report, degradation, and cache — all with
mocked adapters and LLM so they run without credentials or spend."""

import json
from pathlib import Path

import pytest

from moodboard import pipeline
from moodboard.report import build_report
from moodboard.expand import load_brief
from moodboard.schema import Brief, Metrics, QueryPlan, Reference

REPO_ROOT = Path(__file__).parent.parent
BRIEF = load_brief(REPO_ROOT / "briefs" / "shoes.yaml")

FIXTURES = Path(__file__).parent / "fixtures"


def load(name):
    return json.loads((FIXTURES / name).read_text())


def fake_fetched():
    return {
        "youtube": load("youtube_videos.json")["items"],
        "instagram": load("instagram.json"),
        "tiktok": load("tiktok.json"),
        "meta_ads": load("meta_ads.json"),
        "pinterest": load("pinterest.json"),
    }


@pytest.fixture
def mock_pipeline(monkeypatch):
    """Stub expand, all adapters, LLM ranking/annotation, notion, anti-patterns."""
    from moodboard import annotate as annotate_mod
    from moodboard import antipatterns as ap_mod
    from moodboard import expand as expand_mod
    from moodboard import notion_out, synthesis

    plan = QueryPlan.model_validate(load("query_plan_response.json"))
    monkeypatch.setattr(expand_mod, "expand", lambda brief, run_dir: plan)
    monkeypatch.setattr(pipeline, "expand", lambda brief, run_dir: plan)

    def fake_collect(plan, brief, run_dir, force):
        fetched = fake_fetched()
        (run_dir / "fetched.json").write_text(json.dumps(fetched, default=str))
        return fetched, {}

    monkeypatch.setattr(pipeline, "_collect", fake_collect)

    # rank: keep everything with descending scores
    def fake_rank(brief, references, run_dir):
        for i, ref in enumerate(references):
            ref.relevance_score = 90 - i
            ref.keep = True
            ref.score_reason = f"reason {i}"
        (run_dir / "ranked.json").write_text("[]")
        return references

    monkeypatch.setattr(pipeline, "rank", fake_rank)

    def fake_annotate(brief, references, run_dir):
        for i, ref in enumerate(references):
            if ref.keep:
                ref.hook_type = "visual_spectacle"
                ref.format = "reel"
                ref.emotional_lever = "belonging"
                ref.why_it_performed = f"why {i}"
                ref.steal_this = f"steal {i}"
        (run_dir / "annotated.json").write_text("[]")
        return references

    monkeypatch.setattr(pipeline, "annotate", fake_annotate)
    monkeypatch.setattr(pipeline, "anti_patterns", lambda brief, run_dir: [
        {"url": "https://x.test/a", "brand": "Reebok", "why_failed": "tone-deaf slogan drew backlash"}
    ])
    monkeypatch.setattr(
        pipeline, "write_board",
        lambda refs, campaign, dry_run: {"kept": sum(r.keep for r in refs), "created": 0, "skipped_existing": 0, "database_id": None, "problems": []},
    )
    monkeypatch.setattr(
        pipeline, "write_synthesis",
        lambda brief, refs, aps, run_dir, dry_run: {"blocks": 16, "page_id": None},
    )
    return plan


def test_run_pipeline_produces_complete_report(mock_pipeline, monkeypatch, tmp_path):
    monkeypatch.setattr(pipeline.config, "RUNS_DIR", tmp_path)
    report = pipeline.run_pipeline(str(REPO_ROOT / "briefs" / "shoes.yaml"), dry_run=True)
    assert report["campaign"] == "Runmix launch"
    assert report["dry_run"] is True
    assert report["kept_total"] > 0
    assert len(report["platforms_on_board"]) >= 3
    assert report["annotated_pct"] == 100.0
    assert set(report["per_source"]) == {"youtube", "instagram", "tiktok", "meta_ads", "pinterest"}
    for info in report["per_source"].values():
        assert "fetched" in info and "kept" in info and "est_cost_usd" in info
    assert "expand" in report["phase_durations_sec"]
    assert report["wall_time_sec"] >= 0
    # report.json persisted
    run_id = report["run_id"]
    assert (tmp_path / run_id / "report.json").exists()


def test_degradation_missing_apify_completes_with_youtube_and_awards(monkeypatch, tmp_path):
    """Mandatory degradation test: no APIFY_TOKEN -> the Apify sources (tiktok,
    meta_ads, pinterest) skip, but the run still completes on the free sources
    (youtube, awards, instagram); report lists the skips."""
    monkeypatch.setattr(pipeline.config, "RUNS_DIR", tmp_path)
    monkeypatch.delenv("APIFY_TOKEN", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "k")

    from moodboard import expand as expand_mod

    plan = QueryPlan.model_validate(load("query_plan_response.json"))
    monkeypatch.setattr(pipeline, "expand", lambda brief, run_dir: plan)

    # real adapters run: youtube (mock http -> items), awards (mock llm),
    # instagram (free — stubbed to avoid a live Instaloader call), apify sources
    # degrade on the missing token.
    from moodboard.adapters import youtube as yt_mod
    monkeypatch.setattr(yt_mod, "http_get_json", lambda url, **k: (
        load("youtube_search.json") if url == yt_mod.SEARCH_URL else load("youtube_videos.json")
    ))
    monkeypatch.setenv("YOUTUBE_API_KEY", "k")

    from moodboard.adapters.awards import AwardsAdapter
    monkeypatch.setattr(AwardsAdapter, "_fetch", lambda self, plan, limit: [
        {"url": "https://youtube.com/watch?v=x", "title": "Famous Ad", "brand": "Nike", "videoId": "x"}
    ])

    from moodboard.adapters.instagram import InstagramAdapter
    monkeypatch.setattr(InstagramAdapter, "_fetch", lambda self, plan, limit: [
        {"url": "https://www.instagram.com/p/abc/", "shortCode": "abc",
         "ownerUsername": "brand", "timestamp": "2026-07-01T12:00:00+00:00",
         "caption": "c", "likesCount": 10, "commentsCount": 2,
         "videoPlayCount": 100, "displayUrl": "https://img.test/a.jpg"}
    ])
    # stub downstream llm-bound phases
    monkeypatch.setattr(pipeline, "rank", lambda b, refs, rd: [
        setattr(r, "keep", True) or setattr(r, "relevance_score", 80) or setattr(r, "score_reason", "ok") or r for r in refs
    ])
    monkeypatch.setattr(pipeline, "annotate", lambda b, refs, rd: [
        (setattr(r, "hook_type", "humor"), setattr(r, "why_it_performed", "w"), setattr(r, "steal_this", "s")) and r if r.keep else r for r in refs
    ])
    monkeypatch.setattr(pipeline, "anti_patterns", lambda b, rd: [])
    monkeypatch.setattr(pipeline, "write_board", lambda refs, c, dry_run: {"kept": 1})
    monkeypatch.setattr(pipeline, "write_synthesis", lambda b, refs, ap, rd, dry_run: {"blocks": 1})

    report = pipeline.run_pipeline(str(REPO_ROOT / "briefs" / "shoes.yaml"), dry_run=True)

    for source in ("tiktok", "meta_ads", "pinterest"):
        assert source in report["degraded"], f"{source} should be degraded"
        assert report["degraded"][source]["status"] == "missing_credential"
    # instagram is free now (Instaloader) — losing Apify must NOT degrade it
    assert "instagram" not in report["degraded"]
    # board still built from the free sources
    assert report["per_source"]["youtube"]["fetched"] > 0
    assert report["per_source"]["instagram"]["fetched"] > 0
    assert report["kept_total"] > 0


def test_from_cache_skips_fetch(monkeypatch, tmp_path):
    monkeypatch.setattr(pipeline.config, "RUNS_DIR", tmp_path)
    cache_dir = tmp_path / "cached-run"
    (cache_dir / "raw").mkdir(parents=True)
    (cache_dir / "errors").mkdir()
    plan = QueryPlan.model_validate(load("query_plan_response.json"))
    (cache_dir / "query_plan.json").write_text(plan.model_dump_json())
    (cache_dir / "fetched.json").write_text(json.dumps(fake_fetched(), default=str))

    collect_called = []
    monkeypatch.setattr(pipeline, "_collect", lambda *a: collect_called.append(1) or ({}, {}))
    monkeypatch.setattr(pipeline, "rank", lambda b, refs, rd: [
        setattr(r, "keep", True) or setattr(r, "relevance_score", 70) or setattr(r, "score_reason", "c") or r for r in refs
    ])
    monkeypatch.setattr(pipeline, "annotate", lambda b, refs, rd: [
        (setattr(r, "hook_type", "humor"), setattr(r, "why_it_performed", "w"), setattr(r, "steal_this", "s")) and r if r.keep else r for r in refs
    ])
    monkeypatch.setattr(pipeline, "anti_patterns", lambda b, rd: [])
    monkeypatch.setattr(pipeline, "write_board", lambda refs, c, dry_run: {"kept": 1})
    monkeypatch.setattr(pipeline, "write_synthesis", lambda b, refs, ap, rd, dry_run: {"blocks": 1})

    report = pipeline.run_pipeline(
        str(REPO_ROOT / "briefs" / "shoes.yaml"), dry_run=True, from_cache="cached-run"
    )
    assert collect_called == []  # fetch was skipped
    assert report["from_cache"] == "cached-run"
    assert report["kept_total"] > 0


def test_report_shortfall_explained(tmp_path):
    (tmp_path / "raw").mkdir(parents=True)
    refs = [
        Reference(id=f"{i:040d}", platform="youtube", url=f"https://x/{i}", keep=(i == 0),
                  relevance_score=80 if i == 0 else 10, hook_type="humor",
                  why_it_performed="w", steal_this="s")
        for i in range(3)
    ]
    report = build_report(
        tmp_path, BRIEF, {"youtube": [1, 2, 3], "instagram": []}, refs,
        {"rank": 1.0}, {"instagram": {"status": "missing_credential"}}, [],
        {"board": {}}, dry_run=True, from_cache=None,
    )
    assert report["kept_total"] == 1
    assert "shortfall" in report  # 1 < 25 wanted
    reasons = " ".join(report["shortfall"]["per_source_reasons"])
    # instagram (missing) is flagged as a shortfall reason; youtube kept 1 so it
    # is a contributor, visible in per_source rather than the reasons list
    assert "instagram" in reasons and "missing_credential" in reasons
    assert report["per_source"]["youtube"]["kept"] == 1
