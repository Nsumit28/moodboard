"""Phase 3: map raw adapter items into Reference, dedup, percentiles.

Rules (SPEC.md): id = sha1 of canonical URL (tracking params stripped); dedup
across sources by id; engagement_rate = (likes + comments) / views only when
all three are present — never invent numbers; platform_percentile ranks by
views (falling back to likes, then saves) within each platform, 0..1, with a
single-item platform getting 0.5.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from moodboard.schema import Metrics, Reference

log = logging.getLogger("moodboard.normalize")

TRACKING_PARAM_PREFIXES = ("utm_", "mc_", "hsa_")
TRACKING_PARAMS = {
    "fbclid", "gclid", "dclid", "msclkid", "twclid", "igsh", "igshid",
    "si", "feature", "ref", "ref_src", "cmpid", "share_id", "s",
}


def canonical_url(url: str) -> str:
    scheme, netloc, path, query, _fragment = urlsplit(url.strip())
    kept = [
        (key, value)
        for key, value in parse_qsl(query, keep_blank_values=True)
        if key.lower() not in TRACKING_PARAMS
        and not key.lower().startswith(TRACKING_PARAM_PREFIXES)
    ]
    path = path.rstrip("/") or "/"
    return urlunsplit((scheme.lower(), netloc.lower(), path, urlencode(kept), ""))


def ref_id(url: str) -> str:
    return hashlib.sha1(canonical_url(url).encode()).hexdigest()


def _int(value) -> int | None:
    """Parse counts defensively; hidden counts (None / negative) stay None."""
    if value is None:
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def _epoch_iso(value) -> str | None:
    if value is None:
        return None
    try:
        return datetime.fromtimestamp(int(value), tz=timezone.utc).isoformat()
    except (TypeError, ValueError, OSError):
        return None


# --- per-platform mappers (each returns Reference or raises) -----------------
def norm_youtube(item: dict) -> Reference:
    video_id = item["id"] if isinstance(item.get("id"), str) else (item.get("id") or {}).get("videoId")
    if not video_id:
        raise ValueError("no videoId")
    url = f"https://www.youtube.com/watch?v={video_id}"
    snippet = item.get("snippet") or {}
    stats = item.get("statistics") or {}
    thumbs = snippet.get("thumbnails") or {}
    thumb = (thumbs.get("high") or thumbs.get("medium") or thumbs.get("default") or {}).get("url")
    return Reference(
        id=ref_id(url), platform="youtube", url=url,
        title=snippet.get("title"), creator=snippet.get("channelTitle"),
        published_at=snippet.get("publishedAt"), thumbnail_url=thumb,
        metrics=Metrics(
            views=_int(stats.get("viewCount")),
            likes=_int(stats.get("likeCount")),
            comments=_int(stats.get("commentCount")),
        ),
        raw=item,
    )


def norm_instagram(item: dict) -> Reference:
    url = item.get("url") or (
        f"https://www.instagram.com/p/{item['shortCode']}/" if item.get("shortCode") else None
    )
    if not url:
        raise ValueError("no url/shortCode")
    caption = item.get("caption") or ""
    return Reference(
        id=ref_id(url), platform="instagram", url=url,
        title=caption[:120] or None, creator=item.get("ownerUsername"),
        published_at=item.get("timestamp"), thumbnail_url=item.get("displayUrl"),
        metrics=Metrics(
            views=_int(item.get("videoPlayCount")),
            likes=_int(item.get("likesCount")),
            comments=_int(item.get("commentsCount")),
        ),
        raw=item,
    )


def norm_tiktok(item: dict) -> Reference:
    url = item.get("webVideoUrl")
    if not url:
        raise ValueError("no webVideoUrl")
    author = item.get("authorMeta") or {}
    video_meta = item.get("videoMeta") or {}
    return Reference(
        id=ref_id(url), platform="tiktok", url=url,
        title=(item.get("text") or "")[:120] or None, creator=author.get("name"),
        published_at=item.get("createTimeISO") or _epoch_iso(item.get("createTime")),
        thumbnail_url=video_meta.get("coverUrl") or (item.get("covers") or [None])[0],
        metrics=Metrics(
            views=_int(item.get("playCount")),
            likes=_int(item.get("diggCount")),
            comments=_int(item.get("commentCount")),
            shares=_int(item.get("shareCount")),
            followers=_int(author.get("fans")),
        ),
        raw=item,
    )


def norm_meta_ads(item: dict) -> Reference:
    if item.get("error") or item.get("errorCode"):
        raise ValueError(f"ad library error item: {item.get('errorCode')}")
    ad_id = item.get("ad_archive_id") or item.get("adArchiveID")
    # NB: item["url"] is the per-QUERY search URL (shared across every ad in a
    # search), so it must NOT be used as the id — that collapses distinct ads.
    # The per-ad address is ad_library_url, else built from the archive id.
    url = item.get("ad_library_url") or (
        f"https://www.facebook.com/ads/library/?id={ad_id}" if ad_id else None
    )
    if not url:
        raise ValueError("no ad_library_url/ad_archive_id")
    snapshot = item.get("snapshot") or {}
    body = (snapshot.get("body") or {}).get("text") or ""
    images = snapshot.get("images") or []
    videos = snapshot.get("videos") or []
    thumb = None
    if images:
        thumb = images[0].get("original_image_url") or images[0].get("resized_image_url")
    elif videos:
        thumb = videos[0].get("video_preview_image_url")
    return Reference(
        id=ref_id(url), platform="meta_ads", url=url,
        title=snapshot.get("title") or body[:120] or None,
        creator=item.get("page_name"),
        published_at=_epoch_iso(item.get("start_date")),
        thumbnail_url=thumb,
        metrics=Metrics(),  # Ad Library exposes no engagement counts — stays None
        raw=item,
    )


def norm_awards(item: dict) -> Reference:
    url = item.get("url")
    if not url:
        raise ValueError("no url")
    video_id = item.get("videoId")
    thumb = f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg" if video_id else None
    year = item.get("year")
    return Reference(
        id=ref_id(url), platform="awards", url=url,
        title=item.get("title"), creator=item.get("brand"),
        published_at=str(year) if year is not None else None,
        thumbnail_url=thumb,
        metrics=Metrics(),
        raw=item,
    )


def norm_pinterest(item: dict) -> Reference:
    url = item.get("pin_url") or item.get("url") or (
        f"https://www.pinterest.com/pin/{item['id']}/" if item.get("id") else None
    )
    if not url:
        raise ValueError("no pin url")
    pinner = item.get("pinner") or {}
    title = item.get("title") or (item.get("description") or "")[:120]
    return Reference(
        id=ref_id(url), platform="pinterest", url=url,
        title=title or None, creator=pinner.get("username"),
        published_at=item.get("created_at"),
        thumbnail_url=item.get("image_url"),
        metrics=Metrics(
            saves=_int(item.get("save_count")),
            comments=_int(item.get("comment_count")),
            followers=_int(pinner.get("follower_count")),
        ),
        raw=item,
    )


MAPPERS = {
    "youtube": norm_youtube,
    "instagram": norm_instagram,
    "tiktok": norm_tiktok,
    "meta_ads": norm_meta_ads,
    "awards": norm_awards,
    "pinterest": norm_pinterest,
}


def _engagement_rate(metrics: Metrics) -> float | None:
    if metrics.views and metrics.likes is not None and metrics.comments is not None:
        return (metrics.likes + metrics.comments) / metrics.views
    return None


def _apply_percentiles(references: list[Reference]) -> None:
    by_platform: dict[str, list[Reference]] = {}
    for ref in references:
        by_platform.setdefault(ref.platform, []).append(ref)
    for platform_refs in by_platform.values():
        for metric in ("views", "likes", "saves"):
            scored = [r for r in platform_refs if getattr(r.metrics, metric) is not None]
            if scored:
                break
        else:
            continue  # nothing rankable on this platform — percentiles stay None
        if len(scored) == 1:
            scored[0].platform_percentile = 0.5
            continue
        scored.sort(key=lambda r: getattr(r.metrics, metric))
        for index, ref in enumerate(scored):
            ref.platform_percentile = round(index / (len(scored) - 1), 4)


def normalize(fetched: dict[str, list[dict]]) -> list[Reference]:
    """fetched: {platform: raw items}. Returns deduped, percentiled References."""
    references: list[Reference] = []
    seen: set[str] = set()
    for platform, items in fetched.items():
        mapper = MAPPERS.get(platform)
        if mapper is None:
            log.warning("no mapper for platform %r — skipping %d items", platform, len(items))
            continue
        for item in items:
            try:
                ref = mapper(item)
            except Exception as exc:
                log.warning("%s: skipping unmappable item (%s)", platform, exc)
                continue
            if ref.id in seen:
                log.info("%s: duplicate of existing reference (%s)", platform, ref.url)
                continue
            seen.add(ref.id)
            ref.engagement_rate = _engagement_rate(ref.metrics)
            references.append(ref)
    _apply_percentiles(references)
    return references
