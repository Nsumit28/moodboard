"""Phase 2d: public Meta Ad Library via the pinned Apify actor.

The official Ad Library API only serves political/issue ads at normal access
levels, so this drives the pinned store scraper with Ad Library search URLs —
one per search term from the plan.
"""

from __future__ import annotations

import math
from urllib.parse import quote

from moodboard import config
from moodboard.adapters.base import ApifyAdapter
from moodboard.schema import QueryPlan


def ad_library_url(term: str, country: str | None = None) -> str:
    country = country or config.META_ADS_COUNTRY
    return (
        "https://www.facebook.com/ads/library/?active_status=active&ad_type=all"
        f"&country={country}&q={quote(term)}&search_type=keyword_unordered&media_type=all"
    )


class MetaAdsAdapter(ApifyAdapter):
    name = "meta_ads"
    actor_key = "meta_ads"

    def _fetch(self, plan: QueryPlan, limit: int) -> list[dict]:
        self.token()
        self.guard_cost(limit)
        terms = plan.meta_ads_searches[:8]
        per_source = max(2, math.ceil(limit / max(len(terms), 1)))
        items = self.run_actor(
            {
                "urls": [{"url": ad_library_url(term)} for term in terms],
                "count": limit,
                "limitPerSource": per_source,
                "scrapeAdDetails": False,
            }
        )
        return items
