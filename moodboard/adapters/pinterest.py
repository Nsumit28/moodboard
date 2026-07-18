"""Pinterest via the pinned Apify actor (user-approved spec amendment).

The actor's `limit` input is PER SEARCH QUERY with a default of 50000, so the
total budget is always divided across the queries before the run starts.
"""

from __future__ import annotations

import math

from moodboard.adapters.base import ApifyAdapter
from moodboard.schema import QueryPlan


class PinterestAdapter(ApifyAdapter):
    name = "pinterest"
    actor_key = "pinterest"

    def _fetch(self, plan: QueryPlan, limit: int) -> list[dict]:
        self.token()
        self.guard_cost(limit)
        queries = plan.pinterest_search_queries or plan.tiktok_keywords
        per_query = max(1, math.ceil(limit / max(len(queries), 1)))
        items = self.run_actor(
            {
                "queries": queries,
                "type": "all-pins",
                "limit": per_query,  # PER QUERY — never pass the total here
            }
        )
        return items
