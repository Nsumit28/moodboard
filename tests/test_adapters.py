import datetime
import json
from pathlib import Path

import httpx
import pytest

from moodboard import config, llm
from moodboard.adapters import REGISTRY, base as base_mod, instagram as ig_mod, youtube as yt_mod
from moodboard.adapters.awards import AwardsAdapter
from moodboard.adapters.base import AdapterError
from moodboard.adapters.instagram import InstagramAdapter
from moodboard.adapters.meta_ads import MetaAdsAdapter, ad_library_url
from moodboard.adapters.tiktok import TikTokAdapter
from moodboard.adapters.youtube import YouTubeAdapter
from moodboard.schema import QueryPlan

FIXTURES = Path(__file__).parent / "fixtures"
PLAN = QueryPlan.model_validate_json((FIXTURES / "query_plan_response.json").read_text())


def load(name: str):
    return json.loads((FIXTURES / name).read_text())


def http_error(status: int, body: str = "") -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "https://example.test/")
    response = httpx.Response(status, request=request, text=body)
    return httpx.HTTPStatusError(f"status {status}", request=request, response=response)


@pytest.fixture
def run_dir(tmp_path):
    (tmp_path / "raw").mkdir()
    (tmp_path / "errors").mkdir()
    return tmp_path


def test_registry_covers_all_sources():
    assert sorted(REGISTRY) == [
        "awards", "instagram", "meta_ads", "pinterest", "tiktok", "youtube",
    ]


# --- YouTube ----------------------------------------------------------------
def fake_youtube_http(monkeypatch):
    def _fake(url, *, params=None, headers=None):
        if url == yt_mod.SEARCH_URL:
            return load("youtube_search.json")
        if url == yt_mod.VIDEOS_URL:
            return load("youtube_videos.json")
        raise AssertionError(f"unexpected url {url}")

    monkeypatch.setattr(yt_mod, "http_get_json", _fake)


def test_youtube_fixture_returns_items_with_stats(monkeypatch, run_dir):
    monkeypatch.setenv("YOUTUBE_API_KEY", "test-key")
    fake_youtube_http(monkeypatch)
    items = YouTubeAdapter(run_dir).fetch(PLAN, 10)
    assert len(items) == 3
    assert all("statistics" in item for item in items)
    raw = json.loads((run_dir / "raw" / "youtube.json").read_text())
    assert any(entry["label"].startswith("search:") for entry in raw)
    assert any(entry["label"] == "videos" for entry in raw)


def test_youtube_quota_exceeded_writes_hint(monkeypatch, run_dir):
    monkeypatch.setenv("YOUTUBE_API_KEY", "test-key")
    monkeypatch.setattr(
        yt_mod,
        "http_get_json",
        lambda *a, **k: (_ for _ in ()).throw(http_error(403, '{"reason": "quotaExceeded"}')),
    )
    assert YouTubeAdapter(run_dir).fetch(PLAN, 10) == []
    error = json.loads((run_dir / "errors" / "youtube.json").read_text())
    assert error["status"] == "quota_exceeded"
    assert "midnight Pacific" in error["hint"]


def test_youtube_missing_key_degrades(monkeypatch, run_dir):
    monkeypatch.delenv("YOUTUBE_API_KEY", raising=False)
    assert YouTubeAdapter(run_dir).fetch(PLAN, 10) == []
    error = json.loads((run_dir / "errors" / "youtube.json").read_text())
    assert error["status"] == "missing_credential"


# --- Apify adapters ---------------------------------------------------------
def fake_run_actor(monkeypatch, adapter_cls, responses):
    """responses: list of list[dict] | AdapterError, consumed once per call.

    Exhausted responses yield [] — mirrors hashtags that return nothing, so
    adapters that keep trying more inputs terminate deterministically.
    """
    calls = []

    def _fake(self, run_input):
        calls.append(run_input)
        result = responses[len(calls) - 1] if len(calls) <= len(responses) else []
        if isinstance(result, AdapterError):
            raise result
        self.record_raw("dataset_items", result)
        return result

    monkeypatch.setattr(adapter_cls, "run_actor", _fake)
    return calls


# --- Instagram (Instaloader, free) ------------------------------------------
class FakePost:
    """Minimal stand-in for an Instaloader Post."""

    def __init__(self, shortcode, likes=10, comments=2, is_video=True, views=1000,
                 typename="GraphVideo", caption="cap #run", owner="brand",
                 hashtags=("run",)):
        self.shortcode = shortcode
        self.likes = likes
        self.comments = comments
        self.is_video = is_video
        self.video_view_count = views
        self.typename = typename
        self.caption = caption
        self.owner_username = owner
        self.caption_hashtags = list(hashtags)
        self.url = f"https://scontent.example/{shortcode}.jpg"
        self.date_utc = datetime.datetime(2026, 7, 1, 12, 0, 0)


def fake_instaloader(monkeypatch, posts_by_hashtag):
    """posts_by_hashtag: {tag: list[FakePost] | Exception}. Patches the two seams."""
    monkeypatch.setattr(ig_mod, "_make_context", lambda session_user: object())
    seen = []

    def _iter(context, hashtag):
        seen.append(hashtag)
        result = posts_by_hashtag.get(hashtag, [])
        if isinstance(result, Exception):
            raise result
        return iter(result)

    monkeypatch.setattr(ig_mod, "_iter_hashtag_posts", _iter)
    return seen


def test_instagram_collects_and_caps(monkeypatch, run_dir):
    tags = PLAN.instagram_hashtags
    fake_instaloader(monkeypatch, {tags[0]: [FakePost(f"p{i}") for i in range(5)]})
    items = InstagramAdapter(run_dir).fetch(PLAN, 2)
    assert len(items) == 2
    # fields match the old Apify shape so normalize.norm_instagram is unchanged
    assert items[0]["url"].startswith("https://www.instagram.com/p/")
    assert items[0]["likesCount"] == 10 and items[0]["videoPlayCount"] == 1000
    assert (run_dir / "raw" / "instagram.json").exists()


def test_instagram_empty_hashtag_tries_next(monkeypatch, run_dir):
    tags = PLAN.instagram_hashtags
    seen = fake_instaloader(
        monkeypatch, {tags[0]: [], tags[1]: [FakePost("a"), FakePost("b")]}
    )
    items = InstagramAdapter(run_dir).fetch(PLAN, 10)
    assert len(items) == 2
    assert seen[:2] == [tags[0], tags[1]]  # moved past the empty tag


def test_instagram_nonwall_error_tries_next(monkeypatch, run_dir):
    tags = PLAN.instagram_hashtags
    fake_instaloader(
        monkeypatch,
        {tags[0]: ValueError("transient parse glitch"), tags[1]: [FakePost("a")]},
    )
    items = InstagramAdapter(run_dir).fetch(PLAN, 10)
    assert len(items) == 1  # skipped the broken tag, kept going


def test_instagram_walled_anonymous_degrades(monkeypatch, run_dir):
    monkeypatch.delenv("IG_SESSION_USER", raising=False)
    tags = PLAN.instagram_hashtags
    wall = RuntimeError("401 Unauthorized: JSON Query to graphql/query")
    fake_instaloader(monkeypatch, {t: wall for t in tags})
    assert InstagramAdapter(run_dir).fetch(PLAN, 5) == []
    error = json.loads((run_dir / "errors" / "instagram.json").read_text())
    assert error["status"] == "walled"


def test_instagram_partial_wall_keeps_results(monkeypatch, run_dir):
    tags = PLAN.instagram_hashtags
    wall = RuntimeError("429 Too Many Requests")
    fake_instaloader(
        monkeypatch, {tags[0]: [FakePost("a"), FakePost("b")], tags[1]: wall}
    )
    items = InstagramAdapter(run_dir).fetch(PLAN, 10)
    assert len(items) == 2  # kept the first tag's posts despite the later wall
    error = json.loads((run_dir / "errors" / "instagram.json").read_text())
    assert error["status"] == "walled"


def test_instagram_missing_session_degrades(monkeypatch, run_dir):
    monkeypatch.setenv("IG_SESSION_USER", "burner")

    def _no_session(session_user):
        raise FileNotFoundError("no cached session")

    monkeypatch.setattr(ig_mod, "_make_context", _no_session)
    assert InstagramAdapter(run_dir).fetch(PLAN, 5) == []
    error = json.loads((run_dir / "errors" / "instagram.json").read_text())
    assert error["status"] == "missing_credential"


# --- generic ApifyAdapter behaviour (exercised via a still-Apify source) -----
def test_apify_cost_guard_blocks_without_force(monkeypatch, run_dir):
    monkeypatch.setenv("APIFY_TOKEN", "test-token")
    monkeypatch.setitem(config.APIFY_PRICES_USD, "tiktok", 1.0)  # $50 projection
    calls = fake_run_actor(monkeypatch, TikTokAdapter, [load("tiktok.json")])
    assert TikTokAdapter(run_dir, force=False).fetch(PLAN, 50) == []
    assert calls == []  # never started a run
    error = json.loads((run_dir / "errors" / "tiktok.json").read_text())
    assert error["status"] == "cost_guard"


def test_apify_cost_guard_respects_force(monkeypatch, run_dir):
    monkeypatch.setenv("APIFY_TOKEN", "test-token")
    monkeypatch.setitem(config.APIFY_PRICES_USD, "tiktok", 1.0)
    fake_run_actor(monkeypatch, TikTokAdapter, [load("tiktok.json")])
    assert len(TikTokAdapter(run_dir, force=True).fetch(PLAN, 50)) == 2


def test_apify_402_translates_to_credit_hint(monkeypatch, run_dir):
    monkeypatch.setenv("APIFY_TOKEN", "test-token")
    monkeypatch.setattr(
        base_mod,
        "http_post_json",
        lambda *a, **k: (_ for _ in ()).throw(http_error(402)),
    )
    assert TikTokAdapter(run_dir).fetch(PLAN, 5) == []
    error = json.loads((run_dir / "errors" / "tiktok.json").read_text())
    assert error["status"] == "payment_required"
    assert "credit exhausted" in error["hint"]


def test_missing_apify_token_degrades(monkeypatch, run_dir):
    monkeypatch.delenv("APIFY_TOKEN", raising=False)
    assert TikTokAdapter(run_dir).fetch(PLAN, 10) == []
    error = json.loads((run_dir / "errors" / "tiktok.json").read_text())
    assert error["status"] == "missing_credential"


def test_tiktok_fixture_passes_search_queries(monkeypatch, run_dir):
    monkeypatch.setenv("APIFY_TOKEN", "test-token")
    calls = fake_run_actor(monkeypatch, TikTokAdapter, [load("tiktok.json")])
    items = TikTokAdapter(run_dir).fetch(PLAN, 10)
    assert len(items) == 2
    assert calls[0]["searchQueries"] == PLAN.tiktok_keywords


def test_meta_ads_fixture_builds_library_urls(monkeypatch, run_dir):
    monkeypatch.setenv("APIFY_TOKEN", "test-token")
    fixture = load("meta_ads.json")
    calls = fake_run_actor(monkeypatch, MetaAdsAdapter, [fixture])
    items = MetaAdsAdapter(run_dir).fetch(PLAN, 10)
    # adapter returns raw items verbatim (error object included) — normalize filters
    assert len(items) == len(fixture)
    urls = [entry["url"] for entry in calls[0]["urls"]]
    assert any("q=nike" in url for url in urls)
    assert all("facebook.com/ads/library" in url for url in urls)


def test_ad_library_url_encodes_spaces():
    assert "q=on%20running" in ad_library_url("on running")


def test_pinterest_fixture_divides_limit_across_queries(monkeypatch, run_dir):
    from moodboard.adapters.pinterest import PinterestAdapter

    monkeypatch.setenv("APIFY_TOKEN", "test-token")
    calls = fake_run_actor(monkeypatch, PinterestAdapter, [load("pinterest.json")])
    items = PinterestAdapter(run_dir).fetch(PLAN, 24)
    assert len(items) == 2
    assert calls[0]["queries"] == PLAN.pinterest_search_queries
    # actor's `limit` is per query — must be total/len(queries), never the total
    assert calls[0]["limit"] == 8


# --- Awards -----------------------------------------------------------------
AWARDS_TEXT = (FIXTURES / "awards_response.txt").read_text()


def fake_llm(monkeypatch, responses):
    prompts = []

    def _fake(*, model, prompt, web_search=False, max_tokens=8000, system=None):
        prompts.append(prompt)
        return responses[min(len(prompts) - 1, len(responses) - 1)]

    monkeypatch.setattr(llm, "_message_text", _fake)
    return prompts


def test_awards_grounded_head_checks_and_returns(monkeypatch, run_dir):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")  # selects the grounded path
    prompts = fake_llm(monkeypatch, [AWARDS_TEXT])
    monkeypatch.setattr(AwardsAdapter, "url_alive", lambda self, url: "youtube.com" in url)
    items = AwardsAdapter(run_dir).fetch(PLAN, 12)
    assert len(items) == 4  # the 2 adsoftheworld urls were "dead"
    assert len(prompts) == 1  # >=4 alive, no retry needed
    assert all("youtube.com" in item["url"] for item in items)
    assert (run_dir / "raw" / "awards.json").exists()


def test_awards_grounded_retries_youtube_only_when_under_four(monkeypatch, run_dir):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    dead = json.dumps(
        {"items": [{"url": "https://example.com/gone", "title": "Dead Campaign"}]}
    )
    prompts = fake_llm(monkeypatch, [dead, AWARDS_TEXT])
    monkeypatch.setattr(AwardsAdapter, "url_alive", lambda self, url: "youtube.com" in url)
    items = AwardsAdapter(run_dir).fetch(PLAN, 12)
    assert len(prompts) == 2
    assert "only return youtube.com" in prompts[1]
    assert len(items) == 4


def test_awards_gemini_path_resolves_urls_via_youtube_api(monkeypatch, run_dir):
    from moodboard.adapters import awards as awards_mod

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)  # selects the knowledge path
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("YOUTUBE_API_KEY", "test-key")
    knowledge = json.dumps(
        {
            "items": [
                {"title": "Dream Crazy", "brand": "Nike", "year": 2018, "why_famous": "Kaepernick spot"},
                {"title": "Break Free", "brand": "adidas", "year": 2017, "why_famous": "Viral spec film"},
            ]
        }
    )
    fake_llm(monkeypatch, [knowledge])
    queries = []

    def fake_search(url, *, params=None, headers=None):
        queries.append(params["q"])
        vid = f"vid{len(queries):07d}"
        return {"items": [{"id": {"videoId": vid}, "snippet": {"title": params["q"]}}]}

    monkeypatch.setattr(awards_mod, "http_get_json", fake_search)
    items = AwardsAdapter(run_dir).fetch(PLAN, 12)
    assert len(items) == 2
    assert queries == ["Nike Dream Crazy ad", "adidas Break Free ad"]
    assert all(item["url"].startswith("https://www.youtube.com/watch?v=") for item in items)
    assert all(item["why_famous"] for item in items)
