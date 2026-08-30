from moodboard import config
from moodboard.cli import main

ALL_KEYS = [
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "YOUTUBE_API_KEY",
    "APIFY_TOKEN",
    "IG_SESSION_USER",
    "NOTION_TOKEN",
    "NOTION_PARENT_PAGE_ID",
    "NOTION_DATABASE_ID",
]


def test_env_keys_cover_all_keys():
    assert [name for name, _, _ in config.ENV_KEYS] == ALL_KEYS


def test_validate_env_lists_all_missing_and_exits_zero(monkeypatch, capsys):
    for name in ALL_KEYS:
        monkeypatch.delenv(name, raising=False)
    assert main(["validate-env"]) == 0
    out = capsys.readouterr().out
    assert out.count("MISSING") == len(ALL_KEYS)
    for name in ALL_KEYS:
        assert name in out
