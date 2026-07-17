# Build prompt: Campaign Mood Board Pipeline

> Verbatim copy of the build spec supplied as the first message. This document is
> authoritative; deviations forced by reality are recorded in PROGRESS.md.

You are building a CLI tool called `moodboard`. Input: a campaign brief (YAML). Output: a populated Notion gallery of ranked, annotated creative references pulled from YouTube, Instagram, TikTok, the Meta Ad Library, and award/editorial sources, plus a synthesis page. The user is a solo operator. Optimize for reliability and debuggability, not elegance.

Read this whole document before writing any code. Then follow the working rules below exactly.

## Working rules

1. Build one phase at a time, in order. Do not start phase N+1 until phase N's tests pass or are explicitly marked pending due to a missing credential.
2. After each phase: run that phase's tests, show me the output, commit with message `phase N: <what>`.
3. Maintain `PROGRESS.md` with a table: phase, status (todo / building / tests-passing / pending-credential / done), blockers.
4. There are four STOP POINTS marked below. At each one, stop and wait for my input before continuing.
5. If a credential is missing: build the code, test against fixtures, mark the live test as pending in PROGRESS.md, and tell me exactly how to get the key. Never fake a passing live test.
6. If a real API contradicts this spec (renamed field, changed endpoint, different actor input format): trust reality, make it work, note the deviation in PROGRESS.md, and tell me.
7. Every external HTTP response gets cached raw to disk before any parsing. If parsing breaks, I want the evidence on disk.
8. Errors from one source must never kill the run. Degrade, log, continue.

## Locked decisions

* Python 3.11+, uv if available, else venv + pip
* Dependencies: httpx, pydantic (v2), pyyaml, anthropic, tenacity, python-dotenv, pytest. Nothing else without asking.
* Sync code. No async until the whole thing works.
* LLM calls: Anthropic API. Model `claude-sonnet-4-6` for query expansion, ranking, and synthesis. Model `claude-haiku-4-5-20251001` for annotation batches (cheaper, high volume). If the API rejects a model string, check https://docs.claude.com for current model names and update config.
* Web-search-backed steps use the Anthropic API server-side web search tool: `{"type": "web_search_20250305", "name": "web_search"}`. If the API rejects that type string, check https://docs.claude.com for the current version and update.
* Notion REST API directly, header `Notion-Version: 2022-06-28`.
* All LLM calls that expect structured output must instruct JSON-only, strip markdown fences before parsing, validate with pydantic, and retry exactly once with a stricter instruction on parse failure. Save the raw failing output to the run directory before giving up.

## Repo layout

```
moodboard/
  cli.py            # argparse entry points
  config.py         # env loading, limits, actor IDs
  schema.py         # pydantic models
  expand.py         # phase 1
  adapters/
    base.py         # adapter interface + registry
    youtube.py
    instagram.py
    tiktok.py
    meta_ads.py
    awards.py
  normalize.py      # phase 3
  rank.py           # phase 4
  annotate.py       # phase 5
  notion_out.py     # phase 6
  synthesis.py      # phase 6
  antipatterns.py   # phase 7
  report.py
briefs/shoes.yaml
tests/
  fixtures/         # recorded API responses, one per adapter
  test_*.py
runs/               # gitignored, one dir per run
.env.example
PROGRESS.md
README.md
```

Run directory structure: `runs/{run_id}/raw/`, `runs/{run_id}/errors/`, `runs/{run_id}/normalized.json`, `runs/{run_id}/ranked.json`, `runs/{run_id}/report.json`.

## Environment variables

```
ANTHROPIC_API_KEY=        # required
YOUTUBE_API_KEY=          # Google Cloud console, enable YouTube Data API v3, free
APIFY_TOKEN=              # apify.com console, pay per use
NOTION_TOKEN=             # notion.so/my-integrations, internal integration
NOTION_PARENT_PAGE_ID=    # a TEST page shared with the integration
NOTION_DATABASE_ID=       # optional, created under parent if absent
```

`moodboard validate-env` prints each key as FOUND or MISSING with a one-line instruction for getting the missing ones. Exit 0 always. No traceback ever.

## Data model (schema.py)

```python
class Metrics(BaseModel):
    views: int | None = None
    likes: int | None = None
    comments: int | None = None
    shares: int | None = None
    followers: int | None = None

class Reference(BaseModel):
    id: str                          # sha1 of canonical url
    platform: Literal["youtube", "instagram", "tiktok", "meta_ads", "awards"]
    url: str
    title: str | None = None
    creator: str | None = None
    published_at: str | None = None
    thumbnail_url: str | None = None
    metrics: Metrics = Metrics()
    engagement_rate: float | None = None
    platform_percentile: float | None = None   # within this run, 0 to 1
    relevance_score: int | None = None         # 0 to 100
    keep: bool | None = None
    score_reason: str | None = None
    hook_type: str | None = None
    format: str | None = None
    emotional_lever: str | None = None
    why_it_performed: str | None = None
    steal_this: str | None = None
    raw: dict = {}
```

Hook taxonomy (closed list, used in phases 4-6): `pattern_interrupt, bold_claim, question, relatable_pain, curiosity_gap, visual_spectacle, authority_or_celebrity, transformation, humor, controversy`.

## Brief format

`briefs/shoes.yaml` is the golden fixture. Create it exactly like this:

```yaml
campaign: "Runmix launch"
category: "running shoes"
brand_adjectives: [gritty, urban, anti-polish]
audience: "18-28 casual runners in Indian metros"
platforms: [youtube, instagram, tiktok, meta_ads, awards]
formats: [reels, hero_film]
competitors: [nike, adidas, hoka, on running, asics]
avoid: ["luxury positioning", "marathon elitism"]
references_wanted: 25
```

## CLI surface

```
moodboard validate-env
moodboard expand --brief briefs/shoes.yaml
moodboard fetch  --brief briefs/shoes.yaml --source youtube --limit 10
moodboard run    --brief briefs/shoes.yaml --dry-run
moodboard run    --brief briefs/shoes.yaml
moodboard run    --brief briefs/shoes.yaml --from-cache <run_id>   # reuse raw/, redo everything downstream
```

## Phases

### Phase 0: Scaffold

Build: repo layout above, config loading, logging (plain text, timestamps, tokens redacted), `.env.example`, `.gitignore` covering `.env` and `runs/`, `validate-env` command, pytest wired up with one trivial passing test.
Done when: `moodboard validate-env` runs clean and names every missing key; `pytest` passes.
Test: unset all env vars, run validate-env, confirm it lists all six as MISSING with acquisition instructions and exits without traceback.

### Phase 1: Brief intake and query expansion

Build: `expand.py`. Load brief YAML, validate with pydantic. One Sonnet call turns the brief into a `QueryPlan`:

```python
class QueryPlan(BaseModel):
    youtube_queries: list[str]        # 3 to 6
    instagram_hashtags: list[str]     # 5 to 10, no # prefix
    tiktok_keywords: list[str]        # 3 to 6
    meta_ads_searches: list[str]      # competitor names + 2-3 category terms
    awards_search_phrases: list[str]  # 3 to 5
```

The expansion prompt must use brand_adjectives, audience, and avoid list to make queries specific. Save the plan to the run directory.
Done when: plan for shoes.yaml validates and reads as genuinely specific.
Tests:

* Unit: fixture of a canned LLM response parses to QueryPlan.
* Unit: response wrapped in ```json fences parses anyway. Garbage response triggers exactly one retry then a clean failure with raw output saved.
* Live: run on shoes.yaml. Assert counts within bounds. Assert no query is literally just "running shoes" or "shoes". Assert at least 3 competitor names appear across the plan.

Failure modes: LLM ignores JSON instruction (handled by fence-strip plus retry). Empty arrays (assert and re-prompt once).

**STOP POINT 1**: show me the generated QueryPlan for shoes.yaml. I will eyeball query quality before you build adapters.

### Phase 2: Source adapters

Shared contract (`adapters/base.py`): every adapter implements `fetch(plan, limit) -> list[dict]`, never raises to the caller, writes raw responses to `runs/{id}/raw/{source}.json`, and on any failure writes `runs/{id}/errors/{source}.json` with `{status, message, hint}` and returns `[]`. Retries via tenacity: 3 attempts, exponential backoff, only on 429 / 5xx / timeouts. 30 second timeout on every HTTP call.

Testing pattern for every adapter: fixture tests using a recorded response in `tests/fixtures/`, plus a `--live` smoke test at limit 5-10 that you run once and record the result of.

**2a. YouTube** (build first, it is the easiest win)
`GET https://www.googleapis.com/youtube/v3/search` with `type=video, order=viewCount, maxResults=25`, one call per query, then `videos?part=statistics,snippet` for stats. Search costs 100 quota units, videos costs 1, daily cap 10,000. Budget: max 5 search calls per run.
Live test: "nike running shoes ad" returns 8+ items, each with view_count > 0. Failures: 403 quotaExceeded (error hint: "quota resets midnight Pacific"), 400 bad key.

**2b. Instagram via Apify**
Actor IDs live in config, not hardcoded in the adapter. Before first use, search the Apify store for the current best-maintained Instagram hashtag scraper (apify/instagram-hashtag-scraper is the historical default, verify it still exists) and pin the ID in config with a comment. Run pattern: POST run, poll status every 10s, 5 minute ceiling, then GET dataset items. For small limits the run-sync-get-dataset-items endpoint is acceptable.
Live test: one hashtag from the plan, limit 10, returns posts with URL and some engagement numbers. Failures: run status FAILED or ABORTED (write error, try next hashtag once), empty dataset on a restricted hashtag (try next hashtag), poll timeout (abandon, degrade), HTTP 402 (error hint: "Apify credit exhausted, check console").

**2c. TikTok via Apify**
Same pattern. Search the store for a maintained TikTok keyword/search scraper (clockworks' scrapers are the historical default), pin in config.

**2d. Meta Ad Library via Apify**
The official Meta Ad Library API only serves political/issue ads at normal access levels, so use an Apify store scraper for the public Ad Library. Search per competitor name from the plan, cap 30 items total. Same run/poll/failure pattern.

**2e. Awards and classics via Anthropic web search**
One Sonnet call with the web search tool enabled. Prompt: find 8-12 canonical, widely celebrated campaigns in this category (Cannes Lions winners, D&AD, Ads of the World entries, famous hero films), return JSON items with url, title, brand, year, one line on why it is famous. Prefer YouTube and adsoftheworld.com links. Then HEAD-check every URL with httpx and drop dead ones. If fewer than 4 survive, retry once with the instruction to only return YouTube links.

Cost guardrail for the whole phase: hard caps per source (YouTube 25 items, IG 50, TikTok 50, Meta ads 30, awards 12). If any Apify run projects above $2 total, print the projection and abort unless `--force`.

**STOP POINT 2**: before the first paid Apify run, show me the actor IDs you pinned and the projected cost. I confirm, then you run the live smokes.

Done when: each adapter passes its fixture test, live smokes recorded or marked pending-credential, and `moodboard fetch --source X` works for every X.

### Phase 3: Normalization and dedup

Build: `normalize.py`. Map each adapter's raw items into `Reference`. Rules:

* id = sha1 of canonical URL (strip tracking params).
* Dedup across all sources by id.
* engagement_rate = (likes + comments) / views where all present, else None. Never invent numbers. Instagram frequently hides like counts; a Reference with metrics full of Nones is valid.
* platform_percentile: rank by views (fall back to likes) within each platform in this run, scaled 0 to 1. A platform with a single item gets 0.5.

Tests (all unit, using phase 2 fixtures):

* Each platform fixture produces valid References.
* Same URL from two sources collapses to one.
* An IG item with likes=None normalizes without crashing, engagement_rate is None.
* All percentiles in [0, 1]; single-item platform yields 0.5.

### Phase 4: LLM ranking

Build: `rank.py`. Batch references 20 per Haiku-or-Sonnet call (use Sonnet here, judgment matters). Each call gets the brief plus compact reference summaries, returns per id: `relevance_score` 0-100, `keep` bool, `score_reason` max 30 words. Keep the top `references_wanted` by score, minimum score 40. Percentile is context for the model, not a mechanical multiplier.
Tests:

* Fixture batch parses and clamps scores to [0, 100].
* Decoy test: inject `tests/fixtures/decoy.json` (a cooking tutorial reference) into a live ranking batch. It must score under 30 and get cut. This is the core sanity check that ranking actually reads the content.
* Distribution test: across a live batch of 20+, at least 4 distinct score values. Catches the model giving everything a 75.

Failure modes: model returns scores for ids not in the batch (drop them), missing ids (score those 0 with reason "unscored", log it).

**STOP POINT 3**: first live run, show me the ranked list (title, platform, score, reason) for shoes.yaml. I judge relevance quality before annotation burns tokens.

### Phase 5: Annotation

Build: `annotate.py`. For kept references only, batches of 10 on Haiku. Fields per reference: hook_type (from the closed taxonomy), format, emotional_lever, why_it_performed (max 25 words, specific to this piece, not generic), steal_this (one concrete tactic).
Tests:

* Every kept reference ends fully annotated, no empty strings, nothing literally "N/A".
* hook_type outside the taxonomy triggers one remap call ("choose the closest from this list"), then hard-assigns `pattern_interrupt` and logs it.
* Spot check: why_it_performed for two different references must not be identical strings.

### Phase 6: Notion output and synthesis

Build: `notion_out.py`, `synthesis.py`.
Database: if NOTION_DATABASE_ID unset, create a database under NOTION_PARENT_PAGE_ID with properties: Name (title), Platform (select), Link (url), Creator (rich_text), Score (number), Percentile (number), Hook (select), Format (select), Emotional Lever (select), Why It Works (rich_text), Steal This (rich_text), Campaign (select). Print the new ID and tell me to add it to .env.
Per reference: one page. Cover = external thumbnail_url, except Instagram: IG CDN URLs expire within days and will show as broken images in Notion, so skip covers for IG and instead put an embed block with the post URL in the page body. Every page body gets: embed of the URL, the score_reason, and steal_this.
Idempotency: before creating, query the database filtering Link equals url. Existing means skip and count it.
Synthesis page (created in the same parent, titled "{campaign} synthesis"): one paragraph on patterns across the top 10, hook_type distribution as plain counts, 5 steal-this bullets pulled from the highest scorers, and the anti-patterns section from phase 7.
`--dry-run`: print every payload, validate property names and types against a local schema map, POST nothing.
Tests:

* Dry-run on ranked fixture output validates clean.
* Live: write to the TEST parent page. Manually confirm gallery renders, covers load for non-IG, embeds work.
* Idempotency: immediately rerun the writer for the same run. It must create 0 pages and log "skipped N existing".
* Notion 400 handling: error output must name the offending property and value, not just the status code.

**STOP POINT 4**: before the first live Notion write, confirm with me that NOTION_PARENT_PAGE_ID points at a test page and the integration has been shared with it.

### Phase 7: Anti-patterns

Build: `antipatterns.py`. One Sonnet call with web search: 3-5 famous failed or backfired campaigns in this category, from postmortems and marketing press, each with url, brand, one line on why it failed. HEAD-check URLs. Output goes into the synthesis page only, under "What to avoid". Low engagement is not searchable; famous failure is. This module encodes that.
Test: for shoes.yaml, returns 3+ items with live URLs and non-generic failure reasons.

### Phase 8: End-to-end acceptance

Build: `report.py` plus wiring `run` to execute expand, fetch (all sources), normalize, rank, annotate, notion, synthesis, and write `report.json`: per source fetched/kept/failed counts, phase durations, estimated cost, degraded sources.

Acceptance criteria for `moodboard run --brief briefs/shoes.yaml`:

1. Kept references >= references_wanted, or the report explains the shortfall per source.
2. At least 3 platforms represented in the final board.
3. 100% of kept references annotated.
4. Synthesis page exists with all four sections.
5. Wall time under 15 minutes at default limits.
6. report.json is complete and honest about failures.

Degradation test (mandatory): unset APIFY_TOKEN, run end to end. The run must complete with YouTube and awards only, report must list instagram, tiktok, and meta_ads as "skipped: missing credential", and the board must still build.
Cache test: `--from-cache <run_id>` skips all fetching and reruns rank through Notion from `raw/`.

## Do not

* No headless browser scraping of Instagram or TikTok directly. Login walls and bans. Apify only.
* No video downloads. Links and thumbnails only.
* No UI, no database server, no Docker, no async, no queue.
* No sources beyond the five specified.
* Never invent metrics. Missing means None.
* Never commit .env or print tokens.
