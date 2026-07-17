# Progress

| Phase | What | Status | Blockers |
|---|---|---|---|
| 0 | Scaffold, config, logging, validate-env, pytest | done | — |
| 1 | Brief intake + query expansion | pending-credential | unit tests pass (10); live expand + STOP POINT 1 eyeball need ANTHROPIC_API_KEY |
| 2 | Source adapters (YouTube, IG, TikTok, Meta ads, awards) | todo | live smokes need YOUTUBE_API_KEY / APIFY_TOKEN / ANTHROPIC_API_KEY |
| 3 | Normalization + dedup | todo | — |
| 4 | LLM ranking | todo | live tests need ANTHROPIC_API_KEY |
| 5 | Annotation | todo | needs ANTHROPIC_API_KEY |
| 6 | Notion output + synthesis | todo | live write needs NOTION_TOKEN + NOTION_PARENT_PAGE_ID |
| 7 | Anti-patterns | todo | needs ANTHROPIC_API_KEY |
| 8 | End-to-end acceptance + report | todo | — |

Statuses: todo / building / tests-passing / pending-credential / done

## Deviations from SPEC.md

- Repo lives at `~/Developer/moodboard/` (working directory was not an empty git
  repo as the spec assumed; it contains unrelated projects).
- (none yet against the API surface — model IDs `claude-sonnet-4-6` and
  `claude-haiku-4-5-20251001` verified valid against current Anthropic docs on
  2026-07-18; web-search tool type `web_search_20250305` will be tried first and
  switched to `web_search_20260209` only if the API rejects it.)

## Credential status (2026-07-18)

All six env keys are MISSING (no shell env, no `.env`). Run
`uv run moodboard validate-env` for per-key acquisition instructions. Live tests
are marked pending-credential until keys are provided; fixture tests run without
credentials.
