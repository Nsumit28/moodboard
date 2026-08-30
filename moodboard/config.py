"""Env loading, limits, model IDs, actor IDs, and logging setup."""

from __future__ import annotations

import datetime
import logging
import os
import secrets
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent
RUNS_DIR = REPO_ROOT / "runs"

# Load .env from the repo root first, then whatever the cwd offers.
load_dotenv(REPO_ROOT / ".env")
load_dotenv()

# --- env keys ---------------------------------------------------------------
# (name, required, one-line acquisition instruction)
ENV_KEYS: list[tuple[str, bool, str]] = [
    (
        "ANTHROPIC_API_KEY",
        True,
        "platform.claude.com console -> Settings -> API keys (paid; or set GEMINI_API_KEY instead — free)",
    ),
    (
        "GEMINI_API_KEY",
        False,
        "free — aistudio.google.com -> Get API key; works as an alternative to ANTHROPIC_API_KEY for every LLM step",
    ),
    (
        "YOUTUBE_API_KEY",
        True,
        "Google Cloud console -> enable 'YouTube Data API v3' -> Credentials -> Create API key (free)",
    ),
    (
        "APIFY_TOKEN",
        True,
        "apify.com console -> Settings -> API & Integrations -> Personal API token (pay per use)",
    ),
    (
        "IG_SESSION_USER",
        False,
        "optional — a burner Instagram username with a cached Instaloader session "
        "(`instaloader --login <user>`), for reliable hashtag reads (walled anonymously in 2026)",
    ),
    (
        "NOTION_TOKEN",
        True,
        "notion.so/my-integrations -> New integration (internal) -> copy the secret",
    ),
    (
        "NOTION_PARENT_PAGE_ID",
        True,
        "create a TEST Notion page, share it with the integration (page menu -> Connections), copy the 32-char id from the page URL",
    ),
    (
        "NOTION_DATABASE_ID",
        False,
        "optional — leave unset and moodboard will create a database under the parent page and print its id",
    ),
]


def env(name: str) -> str | None:
    """Return the env value, treating empty strings as missing."""
    value = os.environ.get(name)
    return value if value else None


def missing_keys(required_only: bool = True) -> list[str]:
    return [
        name
        for name, required, _ in ENV_KEYS
        if (required or not required_only) and env(name) is None
    ]


# --- models -----------------------------------------------------------------
SONNET_MODEL = "claude-sonnet-4-6"  # query expansion, ranking, synthesis, awards, anti-patterns
HAIKU_MODEL = "claude-haiku-4-5-20251001"  # annotation batches (cheaper, high volume)

# Server-side web search tool for the Anthropic API. Per SPEC.md this is the
# locked value; if the API rejects the type string, switch to
# "web_search_20260209" (the current variant for claude-sonnet-4-6, verified
# 2026-07-18) and record the deviation in PROGRESS.md.
WEB_SEARCH_TOOL = {"type": "web_search_20250305", "name": "web_search"}

# Gemini fallback (deviation, user-approved 2026-07-18 — see PROGRESS.md):
# used for every LLM step when ANTHROPIC_API_KEY is absent but GEMINI_API_KEY
# is set. gemini-2.5-* return 404 "no longer available to new users" on fresh
# keys (probed 2026-07-18), so defaults are the Gemini 3 stable IDs verified
# working with this account. Override via env without touching code.
GEMINI_STRONG_MODEL = os.environ.get("GEMINI_STRONG_MODEL", "gemini-3.5-flash")
GEMINI_FAST_MODEL = os.environ.get("GEMINI_FAST_MODEL", "gemini-3.1-flash-lite")
GEMINI_EQUIVALENTS = {
    SONNET_MODEL: GEMINI_STRONG_MODEL,  # expansion, ranking, synthesis, awards, anti-patterns
    HAIKU_MODEL: GEMINI_FAST_MODEL,  # annotation batches
}


def llm_provider() -> str | None:
    """Which LLM backend is usable right now: 'anthropic', 'gemini', or None."""
    if env("ANTHROPIC_API_KEY"):
        return "anthropic"
    if env("GEMINI_API_KEY"):
        return "gemini"
    return None

# --- limits and guardrails --------------------------------------------------
SOURCE_CAPS = {
    "youtube": 25,
    "instagram": 50,
    "tiktok": 50,
    "meta_ads": 30,
    "awards": 12,
    "pinterest": 25,  # user-approved addition 2026-07-18
}
YOUTUBE_MAX_SEARCH_CALLS = 5  # search costs 100 quota units; daily cap is 10,000
APIFY_COST_CEILING_USD = 2.00  # abort above this projection unless --force
APIFY_POLL_INTERVAL_SECONDS = 10
APIFY_POLL_CEILING_SECONDS = 300
HTTP_TIMEOUT_SECONDS = 30.0

# --- Apify actors -----------------------------------------------------------
# Actor IDs are pinned here (never hardcoded in adapters). Verified in the Apify
# store on 2026-07-18 (usage, success rate, FREE-tier pricing). Instagram moved
# OFF Apify to the free Instaloader adapter (see adapters/instagram.py); TikTok,
# Meta Ads, and Pinterest stay on Apify under the APIFY_COST_CEILING_USD guard —
# no reliable free path for those discovery-style scrapes in 2026.
APIFY_ACTORS: dict[str, str] = {
    # clockworks is still the dominant TikTok scraper; 220k users, 92% success
    "tiktok": "clockworks/tiktok-scraper",
    # most-used public Ad Library scraper; 34k users, 99.8% success
    "meta_ads": "curious_coder/facebook-ads-library-scraper",
    # 99.5% success, richest pin metadata; verified in store 2026-07-18.
    # CAUTION: its `limit` input is PER SEARCH QUERY (default 50000!) — the
    # adapter must always divide the total budget across queries.
    "pinterest": "fatihtahta/pinterest-scraper-search",
}
# FREE-tier store prices per dataset item (USD), used for the cost projection
# guard. Re-check in the store if a run's actual charge diverges.
APIFY_PRICES_USD = {
    "tiktok": 0.0037,
    "meta_ads": 0.00075,
    "pinterest": 0.00399,
}
APIFY_START_FEES_USD = {
    "tiktok": 0.001,
    "meta_ads": 0.0,
    "pinterest": 0.0,
}
META_ADS_COUNTRY = "IN"  # brief audience is Indian metros; Ad Library search is per-country


# --- run directories --------------------------------------------------------
def new_run_dir(runs_dir: Path | None = None) -> Path:
    """Create runs/{run_id}/ with raw/ and errors/ subdirs; return its path."""
    base = runs_dir or RUNS_DIR
    run_id = (
        datetime.datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2)
    )
    run_dir = base / run_id
    (run_dir / "raw").mkdir(parents=True)
    (run_dir / "errors").mkdir()
    return run_dir


# --- logging ----------------------------------------------------------------
class _RedactSecrets(logging.Filter):
    """Replace any configured secret value that leaks into a log line."""

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        for name, _, _ in ENV_KEYS:
            value = os.environ.get(name)
            if value and value in msg:
                msg = msg.replace(value, f"<{name} redacted>")
        record.msg = msg
        record.args = ()
        return True


def setup_logging(level: int = logging.INFO) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    )
    handler.addFilter(_RedactSecrets())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
