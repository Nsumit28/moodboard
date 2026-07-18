# Progress

| Phase | What | Status | Blockers |
|---|---|---|---|
| 0 | Scaffold, config, logging, validate-env, pytest | done | — |
| 1 | Brief intake + query expansion | done | live test passed via Gemini 2026-07-18; QueryPlan shown at STOP POINT 1 |
| 2 | Source adapters (YouTube, IG, TikTok, Meta ads, awards, Pinterest) | done | all live smokes passed 2026-07-18 (YouTube, awards free; IG/TikTok/MetaAds/Pinterest paid, ~$0.13 total); CLI `fetch` verified live via Pinterest |
| 3 | Normalization + dedup | done | 11 unit tests pass; verified live on real run data (82 refs normalized) |
| 4 | LLM ranking | tests-passing | 5 unit tests pass; live board built for STOP POINT 3 (decoy scored 5/cut, 26 distinct scores, 18 kept across 4 platforms) — awaiting relevance sign-off |
| 5 | Annotation | done | 7 unit tests pass; live-verified on 18 kept refs (all annotated, all hooks in-taxonomy, 18/18 distinct why_it_performed) |
| 6 | Notion output + synthesis | done | 12 unit tests pass; LIVE WRITE confirmed 2026-07-19 — 18 pages + synthesis in db 3a1dbe0b…, covers render, IG cover-skipped, idempotency rerun created=0/skipped=18, 400-handling names offending property |
| 7 | Anti-patterns | tests-passing | 5 unit tests pass; live returns 0 gracefully while Gemini daily quota is exhausted — live check pending quota reset (midnight Pacific) |
| 8 | End-to-end acceptance + report | tests-passing | report.py + pipeline.py + `run` wiring built; 4 unit tests pass (report structure, mocked degradation, mocked from-cache, shortfall). LIVE acceptance/degradation/cache runs pending Gemini daily-quota reset (all constituent phases already ran live individually) |

Statuses: todo / building / tests-passing / pending-credential / done

## Deviations from SPEC.md

- **Gemini fallback provider (user-approved 2026-07-18).** The spec locks LLM
  calls to the Anthropic API, but the user has no Anthropic key (paid) and asked
  whether a Gemini key would work. `llm.py` now dispatches: Anthropic when
  ANTHROPIC_API_KEY is set, else Gemini REST (`generateContent` via httpx — no
  new dependency) when GEMINI_API_KEY is set. Role mapping:
  claude-sonnet-4-6 -> gemini-2.5-flash, claude-haiku-4-5-20251001 ->
  gemini-2.5-flash-lite (both free-tier; overridable via GEMINI_STRONG_MODEL /
  GEMINI_FAST_MODEL). Web-search steps use Gemini google_search grounding
  instead of Anthropic's web_search tool. validate-env now reports 7 keys
  (GEMINI_API_KEY added as the free LLM alternative).
- **Gemini 2.5 models gated for new accounts (found 2026-07-18).** They appear
  in the models list but 404 on generateContent ("no longer available to new
  users"). Defaults re-pinned to verified-working `gemini-3.5-flash` (strong)
  and `gemini-3.1-flash-lite` (fast) after probing the account's key.
- **Google Search grounding has ZERO free-tier quota (verified 2026-07-18):**
  every `google_search`-grounded call returns 429 RESOURCE_EXHAUSTED on all
  models while plain calls succeed. The web-search-backed steps therefore
  branch: with ANTHROPIC_API_KEY the spec's grounded flow runs; on Gemini the
  awards adapter asks the model for famous campaigns from knowledge and
  resolves each to a real URL via the free YouTube Data API (~100 quota units
  per item, ≤12 per run). Same branch will apply to phase 7 anti-patterns.
- **Pinterest added as a sixth source (user-approved 2026-07-18, STOP POINT 2).**
  Actor `fatihtahta/pinterest-scraper-search` ($0.00399/pin, cap 25 ≈ $0.10/run).
  Its `limit` input is PER SEARCH QUERY (default 50000!) — the adapter always
  divides the total budget across queries. QueryPlan gained optional
  `pinterest_search_queries`; platform enum/caps/brief updated. Metrics will
  gain a `saves` field in phase 3 (Pinterest's engagement signal).
- **YouTube `order=viewCount` returns 0 items for narrow queries (2026-07-19).**
  Verified: "gritty street running ad Mumbai" gives 0 items under viewCount
  despite totalResults=1611, but 25 under relevance. The adapter now tries
  viewCount first (spec intent: surface high-view content) and falls back to
  relevance per query when viewCount yields nothing.
- **Meta Ad Library per-ad URL fix (2026-07-19).** The actor's item `url` field
  is the shared per-query SEARCH url, not the per-ad address — using it as the
  dedup key collapsed distinct ads into one. Normalizer now keys off
  `ad_library_url` (per ad), and skips `{error, errorCode}` "ads not found"
  items the actor returns for zero-hit queries.
- **Gemini free-tier daily quota (2026-07-19).** After a day of expand/rank/
  annotate/synthesis calls the account hit persistent 429s on non-grounded
  gemini-3.5-flash (free RPD is ~250/day). The synthesis paragraph now degrades
  to a mechanical summary on ANY llm failure (not just parse errors), so a rate
  limit never crashes a run — verified live. Quota resets midnight Pacific.
  Same consideration applies to phase 7 anti-patterns.
- **Live Notion database:** 3a1dbe0b-8e07-8199-a638-d881d1114f3d (under the
  "Moodboard" test page). Add as NOTION_DATABASE_ID to reuse instead of
  creating a new database each run.

## Credential status (2026-07-18, pre-flighted with read-only calls)

- GEMINI_API_KEY: valid (LLM provider)
- YOUTUBE_API_KEY: valid
- NOTION_TOKEN: valid (bot "Moodboard"); NOTION_PARENT_PAGE_ID: valid (page "Moodboard")
- ANTHROPIC_API_KEY: was invalid (401) — blanked in .env so Gemini is selected
- APIFY_TOKEN: **invalid (401)** — re-copy from apify.com console before phase 2b
- NOTION_DATABASE_ID: unset (tool will create the database and print its id)

- Repo lives at `~/Developer/moodboard/` (working directory was not an empty git
  repo as the spec assumed; it contains unrelated projects).
- (none yet against the API surface — model IDs `claude-sonnet-4-6` and
  `claude-haiku-4-5-20251001` verified valid against current Anthropic docs on
  2026-07-18; web-search tool type `web_search_20250305` will be tried first and
  switched to `web_search_20260209` only if the API rejects it.)

