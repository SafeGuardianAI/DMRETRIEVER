"""YouTube Data API v3 client — exact date + (optional) geo filtering.

Endpoint: https://www.googleapis.com/youtube/v3/search
Docs:     https://developers.google.com/youtube/v3/docs/search/list

Free quota: 10 000 units/day. Each search.list call costs 100 units → ~100
calls/day. One call per event in the batch loop is well within budget.

Geo filter caveat: `location` + `locationRadius` only matches videos whose
uploader supplied geotag metadata, which is rare. Default off; enable
explicitly via `location` kwarg when spatial precision matters more than recall.
"""

import os
import time
from datetime import datetime
from typing import List, Optional, Tuple

import requests

from .base import SourceResult

SEARCH_API = "https://www.googleapis.com/youtube/v3/search"
_USER_AGENT = "DMRetriever-spatiotemporal/0.1"
_RATE_LIMIT_BACKOFFS = (5, 15, 30)


def _fmt_rfc3339(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def search_youtube(
    query: str,
    *,
    published_after: Optional[datetime] = None,
    published_before: Optional[datetime] = None,
    location: Optional[Tuple[float, float]] = None,  # (lat, lon)
    location_radius_km: Optional[float] = None,
    region_code: Optional[str] = None,
    relevance_language: Optional[str] = None,
    limit: int = 25,
    api_key: Optional[str] = None,
    timeout: int = 30,
) -> List[SourceResult]:
    key = api_key or os.environ.get("YOUTUBE_API_KEY")
    if not key:
        raise RuntimeError(
            "YOUTUBE_API_KEY not set. Create a key at "
            "https://console.cloud.google.com (enable 'YouTube Data API v3')."
        )
    q = (query or "").strip()
    if not q:
        raise ValueError("YouTube search requires a non-empty query.")

    params: dict = {
        "part": "snippet",
        "type": "video",
        "q": q,
        "maxResults": str(max(1, min(50, int(limit)))),
        "key": key,
    }
    if published_after:
        params["publishedAfter"] = _fmt_rfc3339(published_after)
    if published_before:
        params["publishedBefore"] = _fmt_rfc3339(published_before)
    if location and location_radius_km:
        lat, lon = location
        params["location"] = f"{lat:.6f},{lon:.6f}"
        params["locationRadius"] = f"{location_radius_km:.0f}km"
    if region_code:
        params["regionCode"] = region_code
    if relevance_language:
        params["relevanceLanguage"] = relevance_language

    last_resp: Optional[requests.Response] = None
    for backoff in (*_RATE_LIMIT_BACKOFFS, None):
        # Connection resets (WinError 10054) and timeouts raise before any
        # status code exists — retry them on the same backoff schedule.
        try:
            last_resp = requests.get(
                SEARCH_API,
                params=params,
                headers={"User-Agent": _USER_AGENT},
                timeout=timeout,
            )
        except (requests.ConnectionError, requests.Timeout):
            if backoff is None:
                raise
            time.sleep(backoff)
            continue
        # 403 with quotaExceeded reason is fatal; only retry 429/5xx
        if last_resp.status_code != 429 and last_resp.status_code < 500:
            break
        if backoff is None:
            break
        time.sleep(backoff)
    resp = last_resp
    resp.raise_for_status()

    try:
        data = resp.json() if resp.text.strip() else {}
    except ValueError as e:
        raise RuntimeError(f"YouTube API returned non-JSON: {resp.text[:200]!r}") from e

    out: List[SourceResult] = []
    for item in data.get("items", []):
        vid_id = (item.get("id") or {}).get("videoId", "")
        snip = item.get("snippet") or {}
        published_at = None
        if snip.get("publishedAt"):
            try:
                published_at = datetime.strptime(
                    snip["publishedAt"], "%Y-%m-%dT%H:%M:%SZ"
                )
            except ValueError:
                published_at = None
        url = f"https://www.youtube.com/watch?v={vid_id}" if vid_id else ""
        out.append(
            SourceResult(
                source="youtube",
                title=snip.get("title", "") or "",
                url=url,
                snippet=(snip.get("description") or "")[:300],
                published_at=published_at,
                domain="youtube.com",
                raw={
                    "videoId": vid_id,
                    "channelId": snip.get("channelId"),
                    "channelTitle": snip.get("channelTitle"),
                    "publishedAt": snip.get("publishedAt"),
                    "thumbnails": (snip.get("thumbnails") or {}).get("default"),
                    "liveBroadcastContent": snip.get("liveBroadcastContent"),
                },
            )
        )
    return out
