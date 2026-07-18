import json
from pathlib import Path

from moodboard.normalize import canonical_url, normalize, ref_id
from moodboard.schema import Reference

FIXTURES = Path(__file__).parent / "fixtures"


def load(name: str):
    return json.loads((FIXTURES / name).read_text())


def awards_items():
    # shape produced by the awards adapter (knowledge path adds videoId)
    items = load("awards_response.txt")["items"]
    items[0]["videoId"] = "WYP9AGtLvRg"
    return items


ALL_FETCHED = {
    "youtube": load("youtube_videos.json")["items"],
    "instagram": load("instagram.json"),
    "tiktok": load("tiktok.json"),
    "meta_ads": load("meta_ads.json"),
    "awards": awards_items(),
    "pinterest": load("pinterest.json"),
}


def test_every_platform_fixture_produces_valid_references():
    refs = normalize(ALL_FETCHED)
    platforms = {ref.platform for ref in refs}
    assert platforms == {"youtube", "instagram", "tiktok", "meta_ads", "awards", "pinterest"}
    for ref in refs:
        assert isinstance(ref, Reference)
        assert len(ref.id) == 40  # sha1 hex
        assert ref.url.startswith("http")
        assert ref.raw  # evidence retained


def test_canonical_url_strips_tracking_params():
    assert canonical_url(
        "https://www.YouTube.com/watch?v=abc123&utm_source=share&si=xyz&feature=youtu.be"
    ) == "https://www.youtube.com/watch?v=abc123"
    # non-tracking params survive
    assert "v=abc123" in canonical_url("https://youtube.com/watch?v=abc123&utm_campaign=x")


def test_same_url_from_two_sources_collapses_to_one():
    youtube_item = load("youtube_videos.json")["items"][0]  # vidAAA1111
    awards_item = {
        "url": "https://www.youtube.com/watch?v=vidAAA1111&utm_source=awards_list",
        "title": "Same film, awards source",
        "brand": "Nike",
    }
    refs = normalize({"youtube": [youtube_item], "awards": [awards_item]})
    assert len(refs) == 1
    assert refs[0].platform == "youtube"  # first occurrence wins


def test_instagram_hidden_likes_normalizes_without_crashing():
    refs = normalize({"instagram": load("instagram.json")})
    hidden = next(r for r in refs if r.raw["likesCount"] is None)
    assert hidden.metrics.likes is None
    assert hidden.engagement_rate is None


def test_engagement_rate_only_when_all_inputs_present():
    refs = normalize({"youtube": load("youtube_videos.json")["items"]})
    with_er = [r for r in refs if r.engagement_rate is not None]
    without_er = [r for r in refs if r.engagement_rate is None]
    assert with_er and without_er  # third fixture video has no commentCount
    for ref in with_er:
        expected = (ref.metrics.likes + ref.metrics.comments) / ref.metrics.views
        assert ref.engagement_rate == expected


def test_percentiles_bounded_and_single_item_platform_gets_half():
    refs = normalize(ALL_FETCHED)
    for ref in refs:
        if ref.platform_percentile is not None:
            assert 0.0 <= ref.platform_percentile <= 1.0
    single = normalize({"youtube": [load("youtube_videos.json")["items"][0]]})
    assert single[0].platform_percentile == 0.5


def test_pinterest_ranks_by_saves():
    refs = normalize({"pinterest": load("pinterest.json")})
    by_saves = sorted(refs, key=lambda r: r.metrics.saves)
    assert by_saves[0].platform_percentile == 0.0
    assert by_saves[-1].platform_percentile == 1.0


def test_meta_ads_metrics_stay_none():
    refs = normalize({"meta_ads": load("meta_ads.json")})
    for ref in refs:
        assert ref.metrics.views is None and ref.metrics.likes is None
        assert ref.engagement_rate is None


def test_meta_ads_skips_error_items_and_keeps_ads_distinct():
    fixture = load("meta_ads.json")  # 2 real ads (distinct ad_library_url) + 1 error
    refs = normalize({"meta_ads": fixture})
    # error item dropped; the two real ads must NOT collapse (per-ad url, not
    # the shared search url)
    assert len(refs) == 2
    assert len({ref.id for ref in refs}) == 2
    assert all("/ads/library/?id=" in ref.url for ref in refs)


def test_unmappable_item_skipped_not_fatal():
    refs = normalize({"tiktok": [{"garbage": True}, load("tiktok.json")[0]]})
    assert len(refs) == 1


def test_ref_id_stable_across_tracking_variants():
    a = ref_id("https://www.instagram.com/p/C8run1x/?igsh=tracker")
    b = ref_id("https://www.instagram.com/p/C8run1x/")
    assert a == b
