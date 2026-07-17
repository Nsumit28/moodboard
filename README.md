# moodboard

CLI that turns a campaign brief (YAML) into a populated Notion gallery of ranked,
annotated creative references pulled from YouTube, Instagram, TikTok, the Meta Ad
Library, and award/editorial sources, plus a synthesis page.

Full build spec: [SPEC.md](SPEC.md). Build status: [PROGRESS.md](PROGRESS.md).

## Setup

```sh
uv sync
cp .env.example .env   # fill in keys
uv run moodboard validate-env
```

## CLI

```
moodboard validate-env
moodboard expand --brief briefs/shoes.yaml
moodboard fetch  --brief briefs/shoes.yaml --source youtube --limit 10
moodboard run    --brief briefs/shoes.yaml --dry-run
moodboard run    --brief briefs/shoes.yaml
moodboard run    --brief briefs/shoes.yaml --from-cache <run_id>
```

Every run writes to `runs/{run_id}/`: raw API responses under `raw/`, per-source
failures under `errors/`, plus `normalized.json`, `ranked.json`, `report.json`.
Errors from one source never kill a run — the pipeline degrades and reports.
