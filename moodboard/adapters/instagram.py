"""Phase 2b: Instagram via Instaloader (free — replaced the paid Apify hashtag actor).

One hashtag at a time so a restricted/empty tag degrades to the next one instead
of sinking the whole source. Instagram walls anonymous hashtag reads in 2026, so
a cached session (env `IG_SESSION_USER` + a `instaloader --login <user>` session
file) is loaded when configured; a missing session or a wall degrades through the
BaseAdapter error contract rather than raising.

Emits dicts whose keys match the old Apify reel-actor shape (`url`, `shortCode`,
`ownerUsername`, `timestamp`, `caption`, `likesCount`, `commentsCount`,
`videoPlayCount`, `displayUrl`, ...), so `normalize.norm_instagram` is unchanged.
"""

from __future__ import annotations

import datetime
import logging

from moodboard import config
from moodboard.adapters.base import AdapterError, BaseAdapter
from moodboard.schema import QueryPlan

log = logging.getLogger("moodboard.adapters.instagram")

_TYPEMAP = {"GraphImage": "image", "GraphVideo": "reel", "GraphSidecar": "sidecar"}
# Substrings that mark an anonymous rate-limit / login wall rather than a genuine
# "this hashtag is empty" result.
_WALL_SIGNS = ("Login", "401", "403", "429", "TooMany", "Forbidden", "GraphQL", "JSON Query")


def _make_context(session_user: str | None):
    """Build an Instaloader context (offline), loading a cached session if set."""
    import instaloader  # lazy: the dep is only needed at runtime

    loader = instaloader.Instaloader(
        quiet=True, download_pictures=False, download_videos=False,
        download_video_thumbnails=False, download_geotags=False,
        download_comments=False, save_metadata=False, compress_json=False,
    )
    if session_user:
        loader.load_session_from_file(session_user)  # FileNotFoundError if absent
    return loader.context


def _iter_hashtag_posts(context, hashtag: str):
    """Yield Instaloader Post objects for a hashtag — the one networked seam."""
    import instaloader

    return instaloader.Hashtag.from_name(context, hashtag).get_posts()


def _post_to_item(post) -> dict:
    is_video = bool(post.is_video)
    views = post.video_view_count if is_video else None
    dt = post.date_utc
    ts = dt.replace(tzinfo=datetime.timezone.utc).isoformat() if dt else None
    return {
        "url": f"https://www.instagram.com/p/{post.shortcode}/",
        "shortCode": post.shortcode,
        "ownerUsername": post.owner_username,
        "timestamp": ts,
        "caption": post.caption or "",
        "hashtags": list(post.caption_hashtags or []),
        "likesCount": post.likes,
        "commentsCount": post.comments,
        "videoPlayCount": views,
        "videoViewCount": views,
        "isVideo": is_video,
        "type": _TYPEMAP.get(post.typename, post.typename),
        "displayUrl": post.url,
    }


class InstagramAdapter(BaseAdapter):
    """Instagram hashtag discovery via Instaloader (no Apify, no cost guard)."""

    name = "instagram"

    def _fetch(self, plan: QueryPlan, limit: int) -> list[dict]:
        try:
            import instaloader  # noqa: F401 — fail fast with a clear hint
        except ImportError as exc:
            raise AdapterError(
                "instaloader not installed",
                status="missing_dependency",
                hint="pip install instaloader",
            ) from exc

        session_user = config.env("IG_SESSION_USER")
        try:
            context = _make_context(session_user)
        except FileNotFoundError as exc:
            raise AdapterError(
                f"no cached Instaloader session for {session_user!r}",
                status="missing_credential",
                hint=f"run `instaloader --login {session_user}` once to cache a session",
            ) from exc

        collected: list[dict] = []
        for hashtag in plan.instagram_hashtags:
            if len(collected) >= limit:
                break
            tag = hashtag.lstrip("#")
            try:
                for post in _iter_hashtag_posts(context, tag):
                    collected.append(_post_to_item(post))
                    if len(collected) >= limit:
                        break
            except Exception as exc:
                blob = f"{type(exc).__name__} {exc}"
                if any(sign in blob for sign in _WALL_SIGNS):
                    hint = ("Instagram walls anonymous hashtag reads in 2026 — set "
                            "IG_SESSION_USER to a burner with a cached "
                            "`instaloader --login <user>` session")
                    if collected:  # keep partial results, note the degradation
                        self.record_raw("instaloader_hashtags", collected)
                        self.write_error("walled", str(exc), hint)
                        return collected
                    raise AdapterError(
                        f"Instagram walled the hashtag read ({type(exc).__name__})",
                        status="walled",
                        hint=hint,
                    ) from exc
                log.warning("hashtag #%s failed (%s) — trying next", tag, type(exc).__name__)
                continue
        self.record_raw("instaloader_hashtags", collected)
        return collected
