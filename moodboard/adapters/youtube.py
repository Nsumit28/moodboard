"""Phase 2a: YouTube Data API v3 adapter.

Quota: search costs 100 units, videos costs 1; daily cap 10,000. Budget is
config.YOUTUBE_MAX_SEARCH_CALLS searches per run.
"""

from __future__ import annotations

import httpx

from moodboard import config
from moodboard.adapters.base import AdapterError, BaseAdapter, http_get_json
from moodboard.schema import QueryPlan

SEARCH_URL = "https://www.googleapis.com/youtube/v3/search"
VIDEOS_URL = "https://www.googleapis.com/youtube/v3/videos"


class YouTubeAdapter(BaseAdapter):
    name = "youtube"

    def _fetch(self, plan: QueryPlan, limit: int) -> list[dict]:
        key = config.env("YOUTUBE_API_KEY")
        if not key:
            raise AdapterError(
                "YOUTUBE_API_KEY not set",
                status="missing_credential",
                hint="Google Cloud console -> enable YouTube Data API v3 -> create API key (free)",
            )

        video_ids: list[str] = []
        for query in plan.youtube_queries[: config.YOUTUBE_MAX_SEARCH_CALLS]:
            if len(video_ids) >= limit:
                break
            # order=viewCount silently returns 0 items for narrow queries even
            # when totalResults is large (sparse viewCount index — verified
            # 2026-07-18); fall back to relevance so niche queries aren't lost.
            for order in ("viewCount", "relevance"):
                data = self._get(
                    SEARCH_URL,
                    {
                        "part": "snippet",
                        "q": query,
                        "type": "video",
                        "order": order,
                        "maxResults": 25,
                        "key": key,
                    },
                )
                self.record_raw(f"search:{order}:{query}", data)
                if data.get("items"):
                    break
            for item in data.get("items", []):
                video_id = (item.get("id") or {}).get("videoId")
                if video_id and video_id not in video_ids:
                    video_ids.append(video_id)

        if not video_ids:
            return []

        stats = self._get(
            VIDEOS_URL,
            {
                "part": "snippet,statistics",
                "id": ",".join(video_ids[:50]),  # videos endpoint caps at 50 ids
                "key": key,
            },
        )
        self.record_raw("videos", stats)
        return stats.get("items", [])

    def _get(self, url: str, params: dict) -> dict:
        try:
            return http_get_json(url, params=params)
        except httpx.HTTPStatusError as exc:
            body = exc.response.text
            if exc.response.status_code == 403 and "quotaExceeded" in body:
                raise AdapterError(
                    "YouTube quota exceeded (403 quotaExceeded)",
                    status="quota_exceeded",
                    hint="quota resets midnight Pacific",
                ) from exc
            if exc.response.status_code == 400:
                raise AdapterError(
                    "YouTube rejected the request (400) — likely a bad API key",
                    status="bad_key",
                    hint="re-check YOUTUBE_API_KEY and that YouTube Data API v3 is enabled",
                ) from exc
            raise
