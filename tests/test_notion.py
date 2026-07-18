import hashlib
from pathlib import Path

from moodboard import synthesis
from moodboard.expand import load_brief
from moodboard.notion_out import (
    SCHEMA_MAP,
    build_page_payload,
    build_properties,
    validate_properties,
    write_board,
)
from moodboard.schema import Metrics, Reference

REPO_ROOT = Path(__file__).parent.parent
BRIEF = load_brief(REPO_ROOT / "briefs" / "shoes.yaml")


def annotated_ref(i: int, platform: str = "youtube", keep: bool = True) -> Reference:
    url = f"https://example.test/{platform}/{i}"
    return Reference(
        id=hashlib.sha1(url.encode()).hexdigest(), platform=platform, url=url,
        title=f"Ref {i}", creator=f"Creator {i}", thumbnail_url=f"https://img.test/{i}.jpg",
        metrics=Metrics(views=1000 * (i + 1)),
        platform_percentile=0.5, relevance_score=90 - i, keep=keep,
        score_reason=f"reason {i}", hook_type="visual_spectacle", format="reel",
        emotional_lever="belonging", why_it_performed=f"why {i}", steal_this=f"steal {i}",
    )


def test_properties_match_schema_map():
    props = build_properties(annotated_ref(0), BRIEF.campaign)
    assert set(props) == set(SCHEMA_MAP)
    assert validate_properties(props) == []


def test_dry_run_validates_clean_and_posts_nothing():
    refs = [annotated_ref(i) for i in range(5)]
    summary = write_board(refs, BRIEF.campaign, dry_run=True)
    assert summary["kept"] == 5
    assert summary["created"] == 0
    assert summary["problems"] == []
    assert summary["database_id"] is None


def test_only_kept_refs_written():
    refs = [annotated_ref(0), annotated_ref(1, keep=False), annotated_ref(2)]
    summary = write_board(refs, BRIEF.campaign, dry_run=True)
    assert summary["kept"] == 2


def test_instagram_page_skips_cover():
    ig = annotated_ref(0, platform="instagram")
    yt = annotated_ref(1, platform="youtube")
    ig_payload = build_page_payload(ig, "db", BRIEF.campaign)
    yt_payload = build_page_payload(yt, "db", BRIEF.campaign)
    assert "cover" not in ig_payload  # IG CDN urls expire -> no cover
    assert yt_payload["cover"]["external"]["url"] == yt.thumbnail_url


def test_every_page_body_has_embed_reason_and_steal():
    payload = build_page_payload(annotated_ref(0), "db", BRIEF.campaign)
    kinds = [block["type"] for block in payload["children"]]
    assert kinds[0] == "embed"
    assert payload["children"][0]["embed"]["url"] == annotated_ref(0).url
    text = " ".join(
        b["paragraph"]["rich_text"][0]["text"]["content"]
        for b in payload["children"] if b["type"] == "paragraph"
    )
    assert "reason 0" in text and "steal 0" in text


def test_validator_flags_unknown_property_and_wrong_type():
    props = build_properties(annotated_ref(0), BRIEF.campaign)
    props["Bogus"] = {"select": {"name": "x"}}
    props["Score"] = {"rich_text": []}  # wrong type
    problems = validate_properties(props)
    assert any("Bogus" in p for p in problems)
    assert any("Score" in p and "number" in p for p in problems)


def test_select_names_strip_commas():
    ref = annotated_ref(0)
    ref.format = "talking-head, handheld reel"
    props = build_properties(ref, BRIEF.campaign)
    assert "," not in props["Format"]["select"]["name"]


def test_notion_400_names_offending_property(monkeypatch):
    import httpx

    from moodboard.notion_out import NotionClient, NotionError

    monkeypatch.setenv("NOTION_TOKEN", "test-token")
    client = NotionClient()
    request = httpx.Request("POST", "https://api.notion.com/v1/pages")
    bad_response = httpx.Response(
        400, request=request,
        json={"code": "validation_error", "message": "Score is expected to be number."},
    )

    def fake_post(url, json, headers, timeout):
        return bad_response

    monkeypatch.setattr(httpx, "post", fake_post)
    body = {"properties": {"Score": {"rich_text": []}, "Name": {"title": []}}}
    try:
        client._post("/pages", body)
        assert False, "should have raised"
    except NotionError as exc:
        message = str(exc)
        assert "400" in message
        assert "Score" in message  # names the offending property
        assert "rich_text" in message  # and its value


# --- synthesis --------------------------------------------------------------
def test_synthesis_blocks_have_all_four_sections(monkeypatch, tmp_path):
    from moodboard import llm

    monkeypatch.setattr(
        llm, "_message_text",
        lambda **kw: '{"paragraph": "The board favours raw, location-specific footage."}',
    )
    refs = [annotated_ref(i) for i in range(6)]
    antipatterns = [{"brand": "Reebok", "why_failed": "tone-deaf launch", "url": "https://x.test/a"}]
    blocks = synthesis.build_blocks(BRIEF, refs, antipatterns, tmp_path)
    headings = [
        b["heading_2"]["rich_text"][0]["text"]["content"]
        for b in blocks if b["type"] == "heading_2"
    ]
    assert headings == [
        "Patterns across the top 10",
        "Hook type distribution",
        "Steal these",
        "What to avoid",
    ]


def test_synthesis_hook_distribution_counts(tmp_path):
    refs = [annotated_ref(i) for i in range(3)]
    refs[0].hook_type = "humor"
    dist = synthesis.hook_distribution(refs)
    assert dist == {"visual_spectacle": 2, "humor": 1}


def test_synthesis_steal_bullets_from_top_scorers(tmp_path):
    refs = [annotated_ref(i) for i in range(7)]
    bullets = synthesis.steal_bullets(refs, n=5)
    assert len(bullets) == 5
    assert "steal 0" in bullets[0]  # highest score first


def test_synthesis_dry_run_posts_nothing(monkeypatch, tmp_path):
    from moodboard import llm

    monkeypatch.setattr(llm, "_message_text", lambda **kw: '{"paragraph": "x"}')
    summary = synthesis.write_synthesis(
        BRIEF, [annotated_ref(i) for i in range(3)], [], tmp_path, dry_run=True
    )
    assert summary["page_id"] is None
    assert summary["blocks"] > 0
