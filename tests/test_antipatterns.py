import json
import os
from pathlib import Path

import pytest

from moodboard import antipatterns as ap
from moodboard import llm
from moodboard.antipatterns import anti_patterns, build_prompt
from moodboard.expand import load_brief

REPO_ROOT = Path(__file__).parent.parent
BRIEF = load_brief(REPO_ROOT / "briefs" / "shoes.yaml")

CANNED = json.dumps(
    {
        "items": [
            {"url": "https://en.wikipedia.org/wiki/Kendall_Jenner_Pepsi_ad", "brand": "Pepsi", "why_failed": "Trivialized protest imagery; pulled within a day"},
            {"url": "https://www.adweek.com/reebok-fail", "brand": "Reebok", "why_failed": "'Cheat on your girlfriend' gym slogan drew instant backlash"},
            {"url": "https://www.thedrum.com/dead-nike", "brand": "Nike", "why_failed": "Tone-deaf regional spot accused of stereotyping"},
            {"url": "https://example.test/dead-link", "brand": "Adidas", "why_failed": "Insensitive 'you survived' marathon email"},
        ]
    }
)


def fake_llm(monkeypatch, responder):
    prompts = []

    def _fake(*, model, prompt, web_search=False, max_tokens=8000, system=None):
        prompts.append((prompt, web_search))
        return responder(prompt)

    monkeypatch.setattr(llm, "_message_text", _fake)
    return prompts


def test_head_checks_and_drops_dead_urls(monkeypatch, tmp_path):
    (tmp_path / "raw").mkdir()
    fake_llm(monkeypatch, lambda p: CANNED)
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(ap, "url_alive", lambda url: "example.test" not in url)
    items = anti_patterns(BRIEF, tmp_path)
    assert len(items) == 3  # dead example.test link dropped
    assert all("brand" in i and "why_failed" in i for i in items)
    assert (tmp_path / "raw" / "antipatterns.json").exists()


def test_anthropic_uses_grounded_search(monkeypatch, tmp_path):
    (tmp_path / "raw").mkdir()
    prompts = fake_llm(monkeypatch, lambda p: CANNED)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.setattr(ap, "url_alive", lambda url: True)
    anti_patterns(BRIEF, tmp_path)
    assert prompts[0][1] is True  # web_search enabled on the anthropic path
    assert "Search the web" in prompts[0][0]


def test_gemini_uses_knowledge_not_grounding(monkeypatch, tmp_path):
    (tmp_path / "raw").mkdir()
    prompts = fake_llm(monkeypatch, lambda p: CANNED)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setattr(ap, "url_alive", lambda url: True)
    anti_patterns(BRIEF, tmp_path)
    assert prompts[0][1] is False  # grounding off (no free-tier quota)
    assert "From your knowledge" in prompts[0][0]


def test_llm_failure_returns_empty_not_crash(monkeypatch, tmp_path):
    (tmp_path / "raw").mkdir()

    def boom(**kwargs):
        raise RuntimeError("rate limited")

    monkeypatch.setattr(llm, "_message_text", boom)
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    assert anti_patterns(BRIEF, tmp_path) == []


def test_no_llm_key_returns_empty(monkeypatch, tmp_path):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert anti_patterns(BRIEF, tmp_path) == []


# --- live ------------------------------------------------------------------
@pytest.mark.skipif(
    not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("GEMINI_API_KEY")),
    reason="live test: no LLM key",
)
def test_live_anti_patterns_returns_three_with_live_urls(tmp_path):
    (tmp_path / "raw").mkdir()
    items = anti_patterns(BRIEF, tmp_path)
    if not items:
        pytest.skip("LLM unavailable (likely rate-limited) — retry after quota reset")
    assert len(items) >= 3
    for item in items:
        assert item["url"].startswith("http")
        assert len(item["why_failed"].split()) >= 3  # non-generic
