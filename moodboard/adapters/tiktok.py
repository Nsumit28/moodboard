"""Phase 2c: TikTok via the pinned clockworks Apify actor (keyword search)."""

from __future__ import annotations

import math

from moodboard.adapters.base import ApifyAdapter
from moodboard.schema import QueryPlan


class TikTokAdapter(ApifyAdapter):
    name = "tiktok"
    actor_key = "tiktok"

    def _fetch(self, plan: QueryPlan, limit: int) -> list[dict]:
        self.token()
        self.guard_cost(limit)
        queries = plan.tiktok_keywords
        per_query = max(1, math.ceil(limit / max(len(queries), 1)))
        items = self.run_actor(
            {
                "searchQueries": queries,
                "resultsPerPage": per_query,
                "searchSection": "/video",
            }
        )
        return items
