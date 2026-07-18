"""Phase 2b: Instagram via the pinned Apify hashtag-scraper actor.

One run per hashtag so a FAILED/empty hashtag degrades to the next one
(SPEC.md failure modes) instead of sinking the whole source.
"""

from __future__ import annotations

import logging

from moodboard.adapters.base import AdapterError, ApifyAdapter
from moodboard.schema import QueryPlan

log = logging.getLogger("moodboard.adapters.instagram")


class InstagramAdapter(ApifyAdapter):
    name = "instagram"
    actor_key = "instagram"

    def _fetch(self, plan: QueryPlan, limit: int) -> list[dict]:
        self.token()  # missing-credential check before any cost math
        self.guard_cost(limit)
        collected: list[dict] = []
        for hashtag in plan.instagram_hashtags:
            if len(collected) >= limit:
                break
            remaining = limit - len(collected)
            try:
                items = self.run_actor(
                    {"hashtags": [hashtag], "resultsLimit": remaining, "resultsType": "posts"}
                )
            except AdapterError as exc:
                if exc.status in ("FAILED", "ABORTED"):
                    log.warning("hashtag #%s run %s — trying next hashtag", hashtag, exc.status)
                    continue
                if collected:  # keep partial results, note the degradation
                    self.write_error(exc.status, str(exc), exc.hint)
                    break
                raise
            if not items:  # restricted/empty hashtag — try the next one
                log.info("hashtag #%s returned no items — trying next hashtag", hashtag)
                continue
            collected.extend(items)
        return collected
