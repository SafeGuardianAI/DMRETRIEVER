"""Facebook public-group posts via the Apify actor apify/facebook-groups-scraper.

The Graph API cannot reach groups (Groups API retired), so this is the only
programmatic route to the district Helpline groups documented in
docs/community-sources/helpline-groups.md — the highest-density char-level
signal source during active events.

No keyword search: the actor walks a group's feed newest-first. Relevance
filtering happens downstream (is_flood_relevant), same as the Telegram path.

Cost caveat: pay-per-result actor. Keep `limit_per_group` deliberate.
PII caveat: Helpline posts carry personal phone numbers — redact before any
externally-shared output (see helpline-groups.md).
"""

from __future__ import annotations

from datetime import datetime
from typing import Iterable, List, Optional

from ._apify import run_actor_sync
from .base import SourceResult

_ACTOR = "apify~facebook-groups-scraper"


def _parse_time(item: dict) -> Optional[datetime]:
    # The actor has emitted both ISO strings ("time") and epoch seconds
    # ("timestamp") across versions; accept either.
    value = item.get("time") or item.get("date")
    if isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return dt.replace(tzinfo=None) if dt.tzinfo else dt
        except ValueError:
            pass
    epoch = item.get("timestamp")
    if isinstance(epoch, (int, float)) and epoch > 0:
        try:
            return datetime.utcfromtimestamp(epoch)
        except (OverflowError, OSError, ValueError):
            pass
    return None


def fetch_group_posts(
    group_urls: Iterable[str],
    *,
    limit_per_group: int = 20,
    token: Optional[str] = None,
    timeout: int = 330,
) -> List[SourceResult]:
    urls = [u.strip() for u in group_urls if u and u.strip()]
    if not urls:
        raise ValueError("facebook_groups requires at least one group URL.")

    items = run_actor_sync(
        _ACTOR,
        {
            "startUrls": [{"url": u} for u in urls],
            "resultsLimit": max(1, int(limit_per_group)),
        },
        token=token,
        timeout=timeout,
    )

    out: List[SourceResult] = []
    for item in items:
        text = (item.get("text") or item.get("message") or "").strip()
        url = item.get("url") or item.get("postUrl") or item.get("topLevelUrl") or ""
        if not text and not url:
            continue  # error/notice rows
        user = item.get("user") or {}
        out.append(
            SourceResult(
                source="facebook_group",
                title=text[:120],
                url=url,
                snippet=text[:300],
                published_at=_parse_time(item),
                domain="facebook.com",
                raw={
                    "id": item.get("id") or item.get("postId"),
                    "groupUrl": item.get("facebookUrl") or item.get("groupUrl"),
                    "groupTitle": item.get("groupTitle"),
                    "authorName": user.get("name") if isinstance(user, dict) else None,
                    "likesCount": item.get("likesCount") or item.get("likes"),
                    "commentsCount": item.get("commentsCount") or item.get("comments"),
                    "sharesCount": item.get("sharesCount") or item.get("shares"),
                    "attachments": item.get("attachments"),
                },
            )
        )
    return out
