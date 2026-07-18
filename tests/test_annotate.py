import hashlib
import json
from pathlib import Path

from moodboard import llm
from moodboard.annotate import FALLBACK_HOOK, annotate
from moodboard.expand import load_brief
from moodboard.schema import HOOK_TAXONOMY, Metrics, Reference

REPO_ROOT = Path(__file__).parent.parent
BRIEF = load_brief(REPO_ROOT / "briefs" / "shoes.yaml")


def make_kept(n: int) -> list[Reference]:
    refs = []
    for i in range(n):
        url = f"https://example.test/{i}"
        refs.append(
            Reference(
                # realistic sha1 ids (distinct in the first 12 chars, as real ids are)
                id=hashlib.sha1(url.encode()).hexdigest(), platform="youtube",
                url=url, title=f"Ref {i}", metrics=Metrics(views=1000 * (i + 1)),
                relevance_score=90 - i, keep=True, score_reason=f"reason {i}",
            )
        )
    return refs


def good_annotation(short_id: str, i: int) -> dict:
    return {
        "id": short_id,
        "hook_type": HOOK_TAXONOMY[i % len(HOOK_TAXONOMY)],
        "format": "POV reel",
        "emotional_lever": "belonging",
        "why_it_performed": f"Piece {i} nails the raw street energy the brief wants",
        "steal_this": f"Open on a handheld street shot like ref {i}",
    }


def fake_llm(monkeypatch, responder):
    prompts = []

    def _fake(*, model, prompt, web_search=False, max_tokens=8000, system=None):
        prompts.append(prompt)
        return responder(prompt, len(prompts) - 1)

    monkeypatch.setattr(llm, "_message_text", _fake)
    return prompts


def batch_ids(prompt: str) -> list[str]:
    return [line.split("id=")[1].split(" ")[0] for line in prompt.splitlines() if line.startswith("id=")]


def test_every_kept_reference_fully_annotated(monkeypatch, tmp_path):
    refs = make_kept(12)

    def responder(prompt, call):
        ids = batch_ids(prompt)
        return json.dumps({"annotations": [good_annotation(sid, i) for i, sid in enumerate(ids)]})

    prompts = fake_llm(monkeypatch, responder)
    annotate(BRIEF, refs, tmp_path)
    assert len(prompts) == 2  # 12 kept -> batches of 10 -> 2 calls
    for ref in refs:
        for field in ("hook_type", "format", "emotional_lever", "why_it_performed", "steal_this"):
            value = getattr(ref, field)
            assert value and value.strip()
            assert value.strip().lower() != "n/a"
        assert ref.hook_type in HOOK_TAXONOMY
    assert (tmp_path / "annotated.json").exists()


def test_only_kept_refs_annotated(monkeypatch, tmp_path):
    refs = make_kept(3)
    refs[1].keep = False  # dropped ref must not be annotated

    def responder(prompt, call):
        ids = batch_ids(prompt)
        return json.dumps({"annotations": [good_annotation(sid, i) for i, sid in enumerate(ids)]})

    fake_llm(monkeypatch, responder)
    annotate(BRIEF, refs, tmp_path)
    assert refs[1].hook_type is None
    assert refs[0].hook_type and refs[2].hook_type


def test_out_of_taxonomy_hook_triggers_remap(monkeypatch, tmp_path):
    refs = make_kept(2)

    def responder(prompt, call):
        if "invalid_hook" in prompt:  # this is the remap call
            ids = batch_ids(prompt)
            return json.dumps({"mappings": [{"id": ids[0], "hook_type": "curiosity_gap"}]})
        ids = batch_ids(prompt)
        anns = [good_annotation(sid, i) for i, sid in enumerate(ids)]
        anns[0]["hook_type"] = "clickbait_shock"  # not in taxonomy
        return json.dumps({"annotations": anns})

    prompts = fake_llm(monkeypatch, responder)
    annotate(BRIEF, refs, tmp_path)
    assert any("invalid_hook" in p for p in prompts)  # remap happened
    assert refs[0].hook_type == "curiosity_gap"  # remapped into taxonomy
    assert refs[1].hook_type in HOOK_TAXONOMY


def test_unresolvable_hook_hard_assigned_pattern_interrupt(monkeypatch, tmp_path, caplog):
    refs = make_kept(1)

    def responder(prompt, call):
        if "invalid_hook" in prompt:  # remap ALSO returns junk
            ids = batch_ids(prompt)
            return json.dumps({"mappings": [{"id": ids[0], "hook_type": "still_not_valid"}]})
        ids = batch_ids(prompt)
        ann = good_annotation(ids[0], 0)
        ann["hook_type"] = "wildcard_hook"
        return json.dumps({"annotations": [ann]})

    fake_llm(monkeypatch, responder)
    with caplog.at_level("WARNING"):
        annotate(BRIEF, refs, tmp_path)
    assert refs[0].hook_type == FALLBACK_HOOK
    assert any("hard-assigning" in rec.message for rec in caplog.records)


def test_placeholder_field_triggers_retry(monkeypatch, tmp_path):
    refs = make_kept(1)

    def responder(prompt, call):
        ids = batch_ids(prompt)
        if call == 0:  # first attempt returns an "N/A" field -> must retry
            ann = good_annotation(ids[0], 0)
            ann["steal_this"] = "N/A"
            return json.dumps({"annotations": [ann]})
        return json.dumps({"annotations": [good_annotation(ids[0], 0)]})

    prompts = fake_llm(monkeypatch, responder)
    annotate(BRIEF, refs, tmp_path)
    assert len(prompts) == 2  # one retry
    assert refs[0].steal_this and refs[0].steal_this.lower() != "n/a"


def test_why_it_performed_capped_at_25_words(monkeypatch, tmp_path):
    refs = make_kept(1)
    long_reason = " ".join(f"word{i}" for i in range(40))

    def responder(prompt, call):
        ids = batch_ids(prompt)
        ann = good_annotation(ids[0], 0)
        ann["why_it_performed"] = long_reason
        return json.dumps({"annotations": [ann]})

    fake_llm(monkeypatch, responder)
    annotate(BRIEF, refs, tmp_path)
    assert len(refs[0].why_it_performed.split()) == 25


def test_two_refs_get_distinct_why_it_performed(monkeypatch, tmp_path):
    refs = make_kept(2)

    def responder(prompt, call):
        ids = batch_ids(prompt)
        return json.dumps({"annotations": [good_annotation(sid, i) for i, sid in enumerate(ids)]})

    fake_llm(monkeypatch, responder)
    annotate(BRIEF, refs, tmp_path)
    assert refs[0].why_it_performed != refs[1].why_it_performed
