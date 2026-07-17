import pytest

from moodboard import config, llm


def _clear_llm_keys(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)


def test_provider_selection_prefers_anthropic(monkeypatch):
    _clear_llm_keys(monkeypatch)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a-key")
    monkeypatch.setenv("GEMINI_API_KEY", "g-key")
    assert config.llm_provider() == "anthropic"


def test_provider_selection_falls_back_to_gemini(monkeypatch):
    _clear_llm_keys(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "g-key")
    assert config.llm_provider() == "gemini"


def test_provider_selection_none(monkeypatch):
    _clear_llm_keys(monkeypatch)
    assert config.llm_provider() is None


def test_no_provider_raises_clean_error(monkeypatch):
    _clear_llm_keys(monkeypatch)
    with pytest.raises(llm.LLMJsonError, match="no LLM provider"):
        llm._message_text(model="claude-sonnet-4-6", prompt="hello")


def test_gemini_payload_json_mode():
    payload = llm._gemini_payload(prompt="hi", web_search=False, max_tokens=100, system=None)
    assert payload["generationConfig"]["responseMimeType"] == "application/json"
    assert "tools" not in payload
    assert "systemInstruction" not in payload


def test_gemini_payload_web_search_mode():
    payload = llm._gemini_payload(prompt="hi", web_search=True, max_tokens=100, system="sys")
    assert payload["tools"] == [{"google_search": {}}]
    # grounding is incompatible with JSON response mode — must not be set
    assert "responseMimeType" not in payload["generationConfig"]
    assert payload["systemInstruction"]["parts"][0]["text"] == "sys"


def test_gemini_model_mapping():
    assert config.GEMINI_EQUIVALENTS[config.SONNET_MODEL] == config.GEMINI_STRONG_MODEL
    assert config.GEMINI_EQUIVALENTS[config.HAIKU_MODEL] == config.GEMINI_FAST_MODEL
