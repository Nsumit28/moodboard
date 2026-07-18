import json
from pathlib import Path

from moodboard import llm
from moodboard.expand import load_brief
from moodboard.normalize import normalize
from moodboard.rank import MIN_SCORE, rank

FIXTURES = Path(__file__).parent / "fixtures"
REPO_ROOT = Path(__file__).parent.parent
BRIEF = load_brief(REPO_ROOT / "briefs" / "shoes.yaml")


def load(name: str):
    return json.loads((FIXTURES / name).read_text())


def make_refs():
    return normalize(
        {
            "youtube": load("youtube_videos.json")["items"],
            "instagram": load("instagram.json"),
            "tiktok": load("tiktok.json"),
        }
    )


def fake_llm(monkeypatch, responder):
    prompts = []

    def _fake(*, model, prompt, web_search=False, max_tokens=8000, system=None):
        prompts.append(prompt)
        return responder(prompt)

    monkeypatch.setattr(llm, "_message_text", _fake)
    return prompts


def ids_in_prompt(prompt):
    return [line.split("id=")[1].split(" ")[0] for line in prompt.splitlines() if line.startswith("id=")]


def test_fixture_batch_parses_and_clamps(monkeypatch, tmp_path):
    def responder(prompt):
        ids = ids_in_prompt(prompt)
        scores = [
            {"id": ids[0], "relevance_score": 150, "keep": True, "score_reason": "over the top"},
            {"id": ids[1], "relevance_score": -20, "keep": False, "score_reason": "negative"},
            {"id": "not-a-real-id", "relevance_score": 90, "keep": True, "score_reason": "invented"},
        ] + [
            {"id": i, "relevance_score": 55, "keep": True, "score_reason": "fine"}
            for i in ids[2:]
        ]
        return json.dumps({"scores": scores})

    fake_llm(monkeypatch, responder)
    refs = make_refs()
    ranked = rank(BRIEF, refs, tmp_path)
    by_short = {r.id[:12]: r for r in ranked}
    prompt_ids = [r.id[:12] for r in refs]
    assert by_short[prompt_ids[0]].relevance_score == 100  # clamped down
    assert by_short[prompt_ids[1]].relevance_score == 0  # clamped up
    assert all(r.relevance_score is not None for r in ranked)  # invented id dropped harmlessly
    assert (tmp_path / "ranked.json").exists()


def test_missing_ids_scored_zero_unscored(monkeypatch, tmp_path):
    def responder(prompt):
        ids = ids_in_prompt(prompt)
        return json.dumps(
            {"scores": [{"id": ids[0], "relevance_score": 80, "keep": True, "score_reason": "good"}]}
        )

    fake_llm(monkeypatch, responder)
    ranked = rank(BRIEF, make_refs(), tmp_path)
    unscored = [r for r in ranked if r.score_reason == "unscored"]
    assert len(unscored) == len(ranked) - 1
    assert all(r.relevance_score == 0 and r.keep is False for r in unscored)


def test_keep_respects_min_score_and_references_wanted(monkeypatch, tmp_path):
    def responder(prompt):
        ids = ids_in_prompt(prompt)
        # alternate high / below-threshold scores
        return json.dumps(
            {
                "scores": [
                    {
                        "id": ref_id,
                        "relevance_score": 90 if index % 2 == 0 else MIN_SCORE - 5,
                        "keep": True,
                        "score_reason": "alternating",
                    }
                    for index, ref_id in enumerate(ids)
                ]
            }
        )

    fake_llm(monkeypatch, responder)
    ranked = rank(BRIEF, make_refs(), tmp_path)
    kept = [r for r in ranked if r.keep]
    assert kept, "nothing kept"
    assert all(r.relevance_score >= MIN_SCORE for r in kept)
    assert len(kept) <= BRIEF.references_wanted


def test_batching_splits_over_twenty(monkeypatch, tmp_path):
    def responder(prompt):
        ids = ids_in_prompt(prompt)
        assert len(ids) <= 20
        return json.dumps(
            {
                "scores": [
                    {"id": i, "relevance_score": 50, "keep": True, "score_reason": "ok"}
                    for i in ids
                ]
            }
        )

    prompts = fake_llm(monkeypatch, responder)
    refs = make_refs()
    # inflate to 25 unique refs by cloning with distinct ids
    import copy

    while len(refs) < 25:
        clone = copy.deepcopy(refs[len(refs) % 8])
        clone.id = f"{len(refs):040d}"
        refs.append(clone)
    rank(BRIEF, refs, tmp_path)
    assert len(prompts) == 2
