"""X/Twitter search via an Apify actor (pay-per-result).

The official X API search tier is paywalled, so this is the pipeline's only
X coverage. Query syntax is native Twitter search — `since:`/`until:` date
operators are embedded in the search term, so the same bilingual query
builders used for GDELT/YouTube work here (e.g. "বন্যা ফেনী").

Actor choice: apidojo/tweet-scraper is the best-known actor but blocks API
use on the free Apify plan (demo mode only). kaitoeasyapi's scraper uses the
same searchTerms syntax, runs on free-plan credits, and is cheaper
(~$0.18 per 1 000 tweets). Keep `limit` deliberate either way.
"""

from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from ._apify import run_actor_sync
from .base import SourceResult

_ACTOR = "kaitoeasyapi~twitter-x-data-tweet-scraper-pay-per-result-cheapest"
_CREATED_AT_FMT = "%a %b %d %H:%M:%S %z %Y"  # "Sat Jun 07 10:00:00 +0000 2025"


def _parse_created_at(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    for fmt in (_CREATED_AT_FMT, "%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            dt = datetime.strptime(value, fmt)
            # SourceResult timestamps are naive UTC across the pipeline.
            return dt.replace(tzinfo=None) if dt.tzinfo else dt
        except ValueError:
            continue
    return None


def search_twitter(
    query: str,
    *,
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
    limit: int = 25,
    sort: str = "Latest",
    token: Optional[str] = None,
    timeout: int = 330,
) -> List[SourceResult]:
    q = (query or "").strip()
    if not q:
        raise ValueError("Twitter search requires a non-empty query.")
    if since:
        q += f" since:{since:%Y-%m-%d}"
    if until:
        q += f" until:{until:%Y-%m-%d}"

    items = run_actor_sync(
        _ACTOR,
        {
            "searchTerms": [q],
            "maxItems": max(1, int(limit)),
            "queryType": sort,  # "Latest" | "Top"
        },
        token=token,
        timeout=timeout,
    )

    out: List[SourceResult] = []
    for item in items:
        # The actor emits notice objects alongside tweets: {"noResults": true}
        # markers, and filler rows ("From KaitoEasyAPI, a reminder: ...") that
        # carry text but no author/URL. A real tweet always has both.
        text = (item.get("text") or item.get("fullText") or "").strip()
        author = item.get("author") or {}
        url = item.get("url") or item.get("twitterUrl") or ""
        if not text or not url or not author.get("userName"):
            continue
        out.append(
            SourceResult(
                source="twitter",
                title=text[:120],
                url=url,
                snippet=text[:300],
                published_at=_parse_created_at(item.get("createdAt")),
                language=item.get("lang"),
                domain="x.com",
                raw={
                    "id": item.get("id"),
                    "author": author.get("userName"),
                    "authorName": author.get("name"),
                    "retweetCount": item.get("retweetCount"),
                    "likeCount": item.get("likeCount"),
                    "replyCount": item.get("replyCount"),
                    "viewCount": item.get("viewCount"),
                    "isRetweet": item.get("isRetweet"),
                },
            )
        )
    return out
