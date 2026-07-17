import json
from pathlib import Path

import pytest

from moodboard import llm
from moodboard.expand import build_prompt, expand, load_brief
from moodboard.llm import LLMJsonError
from moodboard.schema import QueryPlan

FIXTURES = Path(__file__).parent / "fixtures"
REPO_ROOT = Path(__file__).parent.parent
PLAIN = (FIXTURES / "query_plan_response.json").read_text()
FENCED = (FIXTURES / "query_plan_response_fenced.txt").read_text()


def fake_llm(monkeypatch, responses):
    """Replace the network call with canned responses; returns the prompt log."""
    prompts = []

    def _fake(*, model, prompt, web_search=False, max_tokens=8000, system=None):
        prompts.append(prompt)
        return responses[min(len(prompts) - 1, len(responses) - 1)]

    monkeypatch.setattr(llm, "_message_text", _fake)
    return prompts


def test_canned_response_parses_to_query_plan(monkeypatch):
    prompts = fake_llm(monkeypatch, [PLAIN])
    plan = llm.call_json("model-x", "prompt", QueryPlan, None, "query_plan")
    assert len(prompts) == 1
    assert 3 <= len(plan.youtube_queries) <= 6
    assert "nike" in plan.meta_ads_searches


def test_fenced_response_parses_anyway(monkeypatch):
    fake_llm(monkeypatch, [FENCED])
    plan = llm.call_json("model-x", "prompt", QueryPlan, None, "query_plan")
    assert plan.instagram_hashtags[0] == "gullyrunning"


def test_garbage_retries_exactly_once_then_fails_with_raw_saved(monkeypatch, tmp_path):
    prompts = fake_llm(monkeypatch, ["I cannot do that.", "Still refusing to emit JSON."])
    with pytest.raises(LLMJsonError):
        llm.call_json("model-x", "prompt", QueryPlan, tmp_path, "query_plan")
    assert len(prompts) == 2
    assert llm.STRICTER.split(".")[0] in prompts[1]  # retry used the stricter instruction
    raw = tmp_path / "errors" / "query_plan_raw.txt"
    assert raw.exists()
    assert raw.read_text() == "Still refusing to emit JSON."


def test_empty_arrays_trigger_one_reprompt(monkeypatch):
    empty = json.loads(PLAIN)
    empty["youtube_queries"] = []
    prompts = fake_llm(monkeypatch, [json.dumps(empty), PLAIN])
    plan = llm.call_json("model-x", "prompt", QueryPlan, None, "query_plan")
    assert len(prompts) == 2
    assert len(plan.youtube_queries) >= 3


def test_hashtag_hash_prefix_is_stripped():
    data = json.loads(PLAIN)
    data["instagram_hashtags"] = ["#gullyrunning", "#mumbairunners", "a", "b", "c"]
    plan = QueryPlan.model_validate(data)
    assert plan.instagram_hashtags[:2] == ["gullyrunning", "mumbairunners"]


def test_golden_brief_loads():
    brief = load_brief(REPO_ROOT / "briefs" / "shoes.yaml")
    assert brief.campaign == "Runmix launch"
    assert brief.references_wanted == 25
    assert "on running" in brief.competitors


def test_expand_saves_plan_to_run_dir(monkeypatch, tmp_path):
    fake_llm(monkeypatch, [PLAIN])
    brief = load_brief(REPO_ROOT / "briefs" / "shoes.yaml")
    plan = expand(brief, tmp_path)
    saved = QueryPlan.model_validate_json((tmp_path / "query_plan.json").read_text())
    assert saved == plan


def test_prompt_uses_adjectives_audience_and_avoid():
    brief = load_brief(REPO_ROOT / "briefs" / "shoes.yaml")
    prompt = build_prompt(brief)
    for needle in ["gritty", "urban", "anti-polish", "Indian metros", "luxury positioning", "marathon elitism"]:
        assert needle in prompt
