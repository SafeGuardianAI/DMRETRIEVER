#!/usr/bin/env python3
"""
app_helpers.py — integration helpers for the Bangladesh flood signal pipeline.

This module bundles the capabilities described in
``scripts/APP_INTEGRATION_GUIDE.md`` so that both ``app.py`` and
``bangladesh_flood_signal_pipeline.py`` can import them from one place:

  * Bengali / English keyword relevance filter   (§1)
  * Facebook Graph API page fetcher with header-driven back-off  (§3)
  * OpenStreetMap Overpass feature search + proximity filtering  (§4)
  * Bangladesh feature presets and district bounding boxes       (§4.2 / §4.3)
  * Watchlist -> Facebook Page-ID resolution                     (§6)

Authoritative wiki references:
  wiki/concepts/bengali-flood-keywords.md
  wiki/tools/facebook-graph-api.md
  wiki/sources/facebook-graph-api-rate-limits.md
  wiki/tools/bellingcat-osm-search.md
  wiki/datasets/openstreetmap.md

Nothing in this module performs network I/O at import time. The Facebook
fetcher degrades to an empty list when ``META_SYSTEM_USER_TOKEN`` is unset, so
the pipeline runs unchanged without Meta credentials.
"""

from __future__ import annotations

import json
import os
import re
import time
from math import atan2, cos, radians, sin, sqrt

import requests

from flood_keywords_bn import ALL

try:  # watchlist module is optional; FB resolver degrades gracefully without it
    from flood_channels_watchlist import load_watchlist
except Exception:  # pragma: no cover - defensive
    load_watchlist = None  # type: ignore[assignment]


# ---------------------------------------------------------------------------
# §1 — Bengali / English keyword relevance filter
# ---------------------------------------------------------------------------
# Precompiled once: faster than repeated substring scans, and picks up Bangla
# posts that monolingual "flood" in text.lower() checks silently drop.
KEYWORD_PATTERN = re.compile(
    "|".join(re.escape(k) for k in ALL),
    re.IGNORECASE,
)


def is_flood_relevant(text: str | None) -> bool:
    """True if *text* contains any tracked flood/monsoon term (Bangla or English)."""
    if not text:
        return False
    return KEYWORD_PATTERN.search(text) is not None


# ---------------------------------------------------------------------------
# §3 — Facebook Graph API
# ---------------------------------------------------------------------------
# Import-time snapshot used as a default only; fetch_page_posts re-reads the
# environment at call time so a token set after import (e.g. promoted from
# st.secrets mid-session) still enables the fetcher.
META_SYSTEM_USER_TOKEN = os.getenv("META_SYSTEM_USER_TOKEN")  # required for Pages
META_APP_ID = os.getenv("META_APP_ID")
META_APP_SECRET = os.getenv("META_APP_SECRET")
GRAPH_API_VERSION = os.getenv("GRAPH_API_VERSION", "v25.0")

GRAPH = f"https://graph.facebook.com/{GRAPH_API_VERSION}"

# Throttle-related error codes from wiki/sources/facebook-graph-api-rate-limits.md.
THROTTLE_CODES = {
    4, 17, 32, 613,
    80000, 80001, 80002, 80003, 80004, 80005, 80006, 80008, 80009, 80014,
}


def is_throttle_error(response_json: dict) -> bool:
    """True if the Graph API error payload is a rate-limit code (not a perm/schema error)."""
    return response_json.get("error", {}).get("code") in THROTTLE_CODES


def _check_throttle(response: requests.Response) -> float:
    """Return seconds to sleep if approaching a rate limit, else 0.

    Reads Meta's two usage headers:
      x-app-usage                  — Platform Rate Limit (percentage of quota)
      x-business-use-case-usage    — BUC limit (Pages); may carry an explicit
                                     estimated_time_to_regain_access (minutes).
    """
    usage = response.headers.get("x-app-usage")
    if usage:
        try:
            u = json.loads(usage)
            if max(u.get("call_count", 0),
                   u.get("total_cputime", 0),
                   u.get("total_time", 0)) >= 75:
                return 300  # 5-minute back-off
        except (ValueError, TypeError):
            pass
    buc = response.headers.get("x-business-use-case-usage")
    if buc:
        try:
            b = json.loads(buc)
            for _obj_id, entries in b.items():
                for entry in entries:
                    etr = entry.get("estimated_time_to_regain_access", 0) or 0
                    if etr > 0:
                        return etr * 60  # field is in minutes
                    if max(entry.get("call_count", 0),
                           entry.get("total_cputime", 0),
                           entry.get("total_time", 0)) >= 75:
                        return 300
        except (ValueError, TypeError):
            pass
    return 0


def fetch_page_posts(page_id: str, since_ts: int, until_ts: int,
                     limit: int = 100,
                     bbox: dict | None = None,
                     max_throttle_wait: int = 300) -> list[dict]:
    """Pull recent flood-relevant posts from a Facebook Page. Honours rate-limit headers.

    Requires ``META_SYSTEM_USER_TOKEN`` with Page-level grants. Returns ``[]``
    when the token is absent so the pipeline runs without Meta credentials.

    *since_ts* / *until_ts* are Unix timestamps (seconds).

    Geolocation: the Graph API cannot be *queried* by location (no lat/lng
    param on the posts edge; public geo search died post-2018). What it does
    expose is the post's attached ``place`` — requested here and surfaced as
    ``lat`` / ``lon`` / ``place_name``. When *bbox* is given (dict with
    ``min_lon``/``max_lon``/``min_lat``/``max_lat``, same shape as the
    pipeline's ``aoi_bbox``), posts whose attached coordinates fall OUTSIDE
    the box are dropped; posts with no place attached are kept — most posts
    carry no place, and dropping them would gut recall.
    """
    token = os.getenv("META_SYSTEM_USER_TOKEN") or META_SYSTEM_USER_TOKEN
    if not token:
        return []
    # Token travels in the Authorization header, never the URL — exception
    # text (raise_for_status includes r.url) and proxy/server logs stay clean.
    headers = {"Authorization": f"Bearer {token}"}
    params = {
        "fields": (
            "id,message,created_time,permalink_url,place,"
            "reactions.summary(true),comments.summary(true)"
        ),
        "since": since_ts,
        "until": until_ts,
        "limit": limit,
    }
    url = f"{GRAPH}/{page_id}/posts"

    # One retry on a throttle-coded error body, waiting as long as Meta's
    # usage headers ask (estimated_time_to_regain_access) but never longer
    # than max_throttle_wait — interactive callers pass a small cap so a
    # throttle can't stall the UI for 5 minutes.
    r = requests.get(url, params=params, headers=headers, timeout=30)
    if r.status_code >= 400:
        try:
            body = r.json()
        except ValueError:
            body = {}
        if is_throttle_error(body):
            time.sleep(min(_check_throttle(r) or 300, max_throttle_wait))
            r = requests.get(url, params=params, headers=headers, timeout=30)

    r.raise_for_status()

    # Proactive back-off when usage headers show we're near quota, so the
    # next Page in the loop doesn't tip into a hard throttle.
    delay = _check_throttle(r)
    if delay:
        time.sleep(min(delay, max_throttle_wait))

    posts = r.json().get("data", [])
    out: list[dict] = []
    for p in posts:
        if not is_flood_relevant(p.get("message")):  # Bengali keyword filter
            continue
        place = p.get("place") or {}
        loc = place.get("location") or {}
        lat, lon = loc.get("latitude"), loc.get("longitude")
        if (bbox and lat is not None and lon is not None
                and not (bbox["min_lat"] <= lat <= bbox["max_lat"]
                         and bbox["min_lon"] <= lon <= bbox["max_lon"])):
            continue  # geotagged outside the AOI
        out.append({
            "source": f"facebook:{page_id}",
            "id": p["id"],
            "title": (p.get("message", "") or "")[:140],
            "text": p.get("message", ""),
            "url": p.get("permalink_url"),
            "date": p.get("created_time"),
            "publisher": f"facebook:{page_id}",
            "snippet": (p.get("message", "") or "")[:500],
            "lat": lat,
            "lon": lon,
            "place_name": place.get("name"),
            "reactions": p.get("reactions", {}).get("summary", {}).get("total_count", 0),
            "comments": p.get("comments", {}).get("summary", {}).get("total_count", 0),
        })
    return out


def resolve_page_id(handle: str) -> str | None:
    """Resolve a Page vanity handle to its numeric ID via ``GET /{handle}``.

    Official Graph API lookup (no scraping). Returns None when the token is
    absent, the handle doesn't resolve, or the app lacks access to that Page.
    """
    token = os.getenv("META_SYSTEM_USER_TOKEN") or META_SYSTEM_USER_TOKEN
    if not token or not handle.strip():
        return None
    r = requests.get(
        f"{GRAPH}/{handle.strip()}",
        params={"fields": "id"},
        headers={"Authorization": f"Bearer {token}"},
        timeout=30,
    )
    if r.status_code >= 400:
        return None
    return (r.json() or {}).get("id")


def facebook_page_ids_from_watchlist(resolve: bool = True) -> list[str]:
    """Return numeric Facebook Page IDs from the channel watchlist.

    Pulls rows whose category is a Facebook Page kind. Rows with a cached
    ``page_id`` are used as-is; rows with only a vanity ``handle`` are
    resolved once per process via the Graph API when *resolve* is true and a
    token is present. Unresolvable rows are reported, never silently dropped.
    """
    if load_watchlist is None:
        return []
    fb_categories = {"news_page", "agency_page"}
    ids: list[str] = []
    skipped: list[str] = []
    for row in load_watchlist():
        if row.get("category") not in fb_categories:
            continue
        page_id = (row.get("page_id") or "").strip()
        if page_id:
            ids.append(page_id)
            continue
        handle = (row.get("handle") or "").strip()
        resolved = resolve_page_id(handle) if (resolve and handle) else None
        if resolved:
            print(f"  facebook: resolved {handle!r} -> {resolved} "
                  "(cache it in the watchlist page_id column)")
            ids.append(resolved)
        else:
            skipped.append(handle or "<no handle>")
    if skipped:
        print(f"  WARN facebook: {len(skipped)} watchlist row(s) skipped, "
              f"no page_id and handle unresolved: {', '.join(skipped)}")
    return ids


# ---------------------------------------------------------------------------
# §4 — OpenStreetMap Overpass search
# ---------------------------------------------------------------------------
OVERPASS = "https://overpass-api.de/api/interpreter"
# The public Overpass instance returns 406 to requests without a descriptive
# User-Agent. Identify the pipeline per the OSM API usage policy.
OVERPASS_HEADERS = {"User-Agent": "bd-flood-signal-pipeline/1.0 (OSINT geolocation)"}


def overpass_search(feature_tags: list[tuple[str, str]],
                    bbox: tuple[float, float, float, float],
                    timeout: int = 60) -> list[dict]:
    """Find OSM nodes/ways carrying any of *feature_tags* inside *bbox*.

    feature_tags: list of (key, value) tuples,
        e.g. [("amenity", "place_of_worship"), ("railway", "rail")]
    bbox: (south, west, north, east) in decimal degrees.
    """
    bbox_str = f"{bbox[0]},{bbox[1]},{bbox[2]},{bbox[3]}"
    parts: list[str] = []
    for key, value in feature_tags:
        # Tags are interpolated into quoted Overpass QL — reject characters
        # that would break out of the quoting if user text ever reaches here.
        if any(c in f"{key}{value}" for c in '"\\\n'):
            raise ValueError(f"invalid Overpass tag {key!r}={value!r}")
        parts.append(f'node["{key}"="{value}"]({bbox_str});')
        parts.append(f'way["{key}"="{value}"]({bbox_str});')
    query = f"[out:json][timeout:{timeout}];({''.join(parts)});out center;"
    r = requests.post(OVERPASS, data={"data": query},
                      headers=OVERPASS_HEADERS, timeout=timeout + 10)
    r.raise_for_status()
    elements = r.json().get("elements", [])
    return [
        {
            "type": e["type"],
            "id": e["id"],
            "lat": e.get("lat") or e.get("center", {}).get("lat"),
            "lon": e.get("lon") or e.get("center", {}).get("lon"),
            "tags": e.get("tags", {}),
        }
        for e in elements
    ]


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in metres between two WGS84 points."""
    R = 6_371_000
    p1, p2 = radians(lat1), radians(lat2)
    dp, dl = radians(lat2 - lat1), radians(lon2 - lon1)
    a = sin(dp / 2) ** 2 + cos(p1) * cos(p2) * sin(dl / 2) ** 2
    return 2 * R * atan2(sqrt(a), sqrt(1 - a))


def _cartesian(lists):
    if not lists:
        yield ()
        return
    for x in lists[0]:
        for rest in _cartesian(lists[1:]):
            yield (x, *rest)


def filter_by_proximity(results_per_feature: list[list[dict]],
                        max_distance_m: int) -> list[tuple]:
    """Return tuples (feature_0, feature_1, ...) where all lie within max_distance_m.

    Mirrors the post-filtering the Bellingcat OSM Search tool performs: anchor
    on the first feature class, then require every other class to have a member
    within *max_distance_m* of the anchor.
    """
    if not results_per_feature:
        return []
    base = results_per_feature[0]
    matches: list[tuple] = []
    for anchor in base:
        candidates = [[anchor]]
        ok = True
        for others in results_per_feature[1:]:
            near = [
                o for o in others
                if haversine_m(anchor["lat"], anchor["lon"],
                               o["lat"], o["lon"]) <= max_distance_m
            ]
            if not near:
                ok = False
                break
            candidates.append(near)
        if ok:
            for combo in _cartesian(candidates):
                matches.append(combo)
    return matches


# ---------------------------------------------------------------------------
# §4.2 — Bangladesh feature presets for citizen-photo geolocation
# ---------------------------------------------------------------------------
BANGLADESH_FEATURE_PRESETS: dict[str, tuple[str, str]] = {
    "mosque":      ("amenity", "place_of_worship"),  # narrow with religion=muslim if needed
    "school":      ("amenity", "school"),
    "bridge":      ("man_made", "bridge"),
    "fountain":    ("amenity", "fountain"),
    "railway":     ("railway", "rail"),
    "river":       ("waterway", "river"),
    "lake":        ("natural", "water"),
    "embankment":  ("man_made", "embankment"),
    "polder":      ("landuse", "basin"),   # weak; tag conventions vary
    "tower":       ("man_made", "tower"),
    "minaret":     ("man_made", "minaret"),
    "marketplace": ("amenity", "marketplace"),
    "hospital":    ("amenity", "hospital"),
    "fuel":        ("amenity", "fuel"),
}


# ---------------------------------------------------------------------------
# §4.3 — Bangladesh district bounding boxes (south, west, north, east)
# ---------------------------------------------------------------------------
BANGLADESH_DISTRICT_BBOX: dict[str, tuple[float, float, float, float]] = {
    "Sylhet":     (24.55, 91.55, 25.20, 92.50),
    "Sunamganj":  (24.55, 90.85, 25.25, 91.65),
    "Feni":       (22.85, 91.20, 23.20, 91.65),
    "Noakhali":   (22.40, 90.85, 23.10, 91.40),
    "Cumilla":    (23.10, 90.85, 23.85, 91.45),
    "Khulna":     (22.20, 88.85, 23.05, 89.85),
    "Dhaka":      (23.55, 90.20, 23.95, 90.55),
    "Chittagong": (22.10, 91.60, 22.75, 92.20),
}
