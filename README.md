# A tool that builds your creative moodboard for you — from a one-page brief

Built by Sumit Negi.

You write a short brief describing the campaign you are about to make. It goes and finds real creative work that has already been made for that kind of campaign — from YouTube, Instagram, TikTok, the Meta Ad Library, and award archives — ranks it, writes a note on each one explaining why it is there, and puts the whole thing into a Notion gallery you can send to a client or a creative team.

**It does not generate images.** Everything in the board is real work that real people made and published. The job here is finding and judging, not inventing.

---

## Who this is for, and why

**The audience: anyone who has to walk into a room with references.** Creative directors, brand and social teams, agency planners, founders briefing a freelancer.

The reference-gathering part of creative work is genuinely miserable. You know the feeling you want. You then spend a day and a half scrolling to find eleven examples of it, half of which you lose in a tab you closed. The judgement takes ten minutes. The fetching takes a day.

This does the fetching. You keep the judgement.

**Why it ranks instead of dumps.** Anyone can pull a hundred videos on a keyword. A board with a hundred things on it is not a board, it is homework. The ranking exists so that what survives is small enough to actually look at.

**The honest part:** the annotations are the weakest link. They tell you *why a reference is in the set*, which is useful for a shared vocabulary in a room. They are not a substitute for taste, and if you send the board out without reading it, it will show.

---

## What it actually does, in order

1. **Expand.** Reads your brief and works out what to search for. A brief about "shoes, energetic, night" becomes a real set of queries per platform, because what you type into YouTube and what you type into an ad library are not the same thing.
2. **Fetch.** Pulls from each source in parallel. If one source fails, the run keeps going and tells you which one broke. A dead API never kills the board.
3. **Normalise.** Turns five different response shapes into one shape.
4. **Rank.** Scores what came back and keeps the top of it.
5. **Annotate.** Writes a short note on each survivor saying what it is doing and why it earned its place.
6. **Anti-patterns.** Adds a "what to avoid" section built from campaigns that famously did not work, so the board argues both sides.
7. **Publish.** Writes a Notion gallery plus a synthesis page pulling out the themes across everything it kept.

Every run saves everything to `runs/{run_id}/` — the raw API responses, the failures, and the ranked output. You can re-run from the cache without spending another API call.

---

## Using it through Claude Code

You do not need to know Python. Open this folder in Claude Code and talk to it in English.

```sh
git clone https://github.com/Nsumit28/moodboard.git
cd moodboard
claude
```

Then say things like:

> Set this up for me. I have a YouTube key and an Anthropic key.

> Make a brief for a running-shoe campaign aimed at 20-somethings in Indian cities, energetic, shot at night. Then do a dry run.

> That board is too broad. Tighten it to fifteen references and lean harder on the night-shot ones.

> Push it to Notion.

Claude Code reads `SPEC.md` and this README, so it already knows how the pieces fit. Ask it what a flag does, or to change how the ranking works, and it will find the file.

If you would rather run it yourself:

```sh
uv sync
cp .env.example .env      # fill in your keys
uv run moodboard validate-env
uv run moodboard run --brief briefs/shoes.yaml --dry-run
uv run moodboard run --brief briefs/shoes.yaml
```

`--dry-run` does everything except write to Notion. Use it first, always.

---

## What you need

| Key | What it is for | Needed? |
|---|---|---|
| `ANTHROPIC_API_KEY` or `GEMINI_API_KEY` | Expanding the brief and writing the annotations | One of the two |
| `YOUTUBE_API_KEY` | YouTube references | Optional per source |
| `APIFY_TOKEN` | Instagram, TikTok, Meta Ad Library | Optional per source |
| `NOTION_TOKEN` + `NOTION_PARENT_PAGE_ID` | Where the board gets published | Only for the final step |

Sources are independent. With just a YouTube key you still get a board, it is just a YouTube board.

Full build spec: [SPEC.md](SPEC.md) · Build status: [PROGRESS.md](PROGRESS.md)

---

## Other things I have built

- [growth-pipeline](https://github.com/Nsumit28/growth-pipeline) — five agents that audit a company's distribution and write it a one-month acquisition plan.
- [doctask-Sumit-Negi](https://github.com/Nsumit28/doctask-Sumit-Negi/tree/main/task-1-machine) — a machine that finds developers publicly stuck on Word-document problems and drafts each of them a genuinely useful reply. It never sends anything.
