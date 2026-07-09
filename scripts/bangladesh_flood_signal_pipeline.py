#!/usr/bin/env python3
"""
bangladesh_flood_signal_pipeline.py

Two-stage pipeline:

  Stage 1 — Earth Engine SAR change-detection flood mapping (Python port of
            UN-SPIDER 2019, with refinements: permanent-water mask, slope mask,
            connected-pixel cleanup, exposed-population & affected-cropland/urban).

  Stage 2 — Within +/- N days of the after-flood window (default 3), fetch
            open-source social / news signals scoped to the AOI.
            Sources used (free where possible; gated where keys are needed):
              - ReliefWeb API (UN OCHA)              [no key]
              - GDELT 2.0 DOC API                    [no key]
              - Mastodon public search               [no key]
              - Bluesky public AT Protocol search    [no key]
              - YouTube Data API v3                  [YOUTUBE_API_KEY env var,
                                                      free 10k units/day]
              - Facebook Pages (Graph API)           [META_SYSTEM_USER_TOKEN]
              - RSS / Atom feeds (Daily Star, Business Standard, Prothom Alo,
                ReliefWeb country page)

  Outputs (in ./outputs):
      flood_extent.geojson       — vector flood polygons
      flood_stats.json           — area, exposure, affected cropland/urban
      social_signals.json        — raw aggregated social/news signals
      social_signals.md          — human-readable digest

Setup
-----
    pip install -r requirements.txt
    earthengine authenticate              # one-time GEE auth

Run
---
    python bangladesh_flood_signal_pipeline.py

Configure the CONFIG dict at the top of this file. Geometry is a list of
[lon, lat] vertices closing back to the start vertex.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
from pathlib import Path
from typing import Any, Iterable

import requests

# Earth Engine is imported lazily inside run_flood_mapping() so that Stage-2
# (social/news) and app.py --dry-run do not require a working GEE install.

try:
    import feedparser
except ImportError:
    feedparser = None  # RSS fetcher will warn and skip if missing

# Optional integration helpers (Facebook Graph fetcher, Bengali keyword filter).
# Guarded so the SAR/Stage-2 pipeline still runs if app_helpers is unavailable.
try:
    from app_helpers import (
        facebook_page_ids_from_watchlist,
        fetch_page_posts,
        is_flood_relevant,
    )
except Exception:  # pragma: no cover - defensive
    facebook_page_ids_from_watchlist = None  # type: ignore[assignment]
    fetch_page_posts = None  # type: ignore[assignment]
    is_flood_relevant = None  # type: ignore[assignment]

# Bilingual (Bangla + English) query builders from the repo-root pipeline
# package. Guarded: Stage-2 still runs with plain-English queries if the
# package isn't importable from this checkout.
_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)
try:
    from pipeline.keywords import gdelt_bilingual_query, youtube_bilingual_query
    from pipeline.keywords import FLASH_FLOOD as _KW_FLASH_FLOOD
    from pipeline.keywords import bengali_place as _kw_bengali_place
except Exception:  # pragma: no cover - defensive
    gdelt_bilingual_query = None  # type: ignore[assignment]
    youtube_bilingual_query = None  # type: ignore[assignment]
    _KW_FLASH_FLOOD = ["আকস্মিক বন্যা", "পাহাড়ি ঢল", "হাওর বন্যা"]
    _kw_bengali_place = None  # type: ignore[assignment]


# Several public APIs (GDELT, Bluesky's public AppView) block or rate-limit the
# default python-requests User-Agent — bare requests get 429 (GDELT) or a 403
# "forbidden by administrative rules" (Bluesky). A browser-like UA plus a small
# backoff on 429/503 clears both. Shared across all Stage-2 fetchers.
_HTTP_UA = (
    "Mozilla/5.0 (compatible; bd-flood-signal-pipeline/1.0; "
    "+https://github.com/SafeGuardianAI)"
)


def http_get(url: str, *, params: dict | None = None,
             timeout: int = 30, retries: int = 3,
             backoff: float = 2.0) -> "requests.Response":
    """GET with a real User-Agent and retry/backoff on 429 + 5xx.

    Honors a numeric Retry-After header when present. Raises for status on the
    final attempt so callers' existing try/except still reports the failure.
    """
    import time

    headers = {"User-Agent": _HTTP_UA, "Accept": "application/json"}
    last: requests.Response | None = None
    for attempt in range(retries):
        r = requests.get(url, params=params, headers=headers, timeout=timeout)
        if r.status_code not in (429, 500, 502, 503, 504):
            r.raise_for_status()
            return r
        last = r
        if attempt == retries - 1:
            break
        retry_after = r.headers.get("Retry-After")
        try:
            wait = float(retry_after) if retry_after else backoff * (2 ** attempt)
        except ValueError:
            wait = backoff * (2 ** attempt)
        time.sleep(min(wait, 30.0))
    assert last is not None
    last.raise_for_status()
    return last  # unreachable, but keeps type-checkers happy


# Minimal in-file watchlist reader for non-Facebook platforms. Used by the
# YouTube fetcher to pull channel-IDs out of scripts/flood_channels_watchlist.csv
# without depending on app_helpers. CSV schema:
#   platform,handle,page_id,category,region,language,priority,
#   discovered_via,added_date,notes
def _watchlist_rows(platform: str, min_priority: int = 1) -> list[dict[str, str]]:
    import csv

    path = Path(__file__).parent / "flood_channels_watchlist.csv"
    if not path.exists():
        return []
    rows: list[dict[str, str]] = []
    with path.open(encoding="utf-8") as f:
        # Skip comment lines (start with '#'); first non-comment line is header.
        clean = (ln for ln in f if not ln.lstrip().startswith("#"))
        for row in csv.DictReader(clean):
            if (row.get("platform") or "").strip().lower() != platform:
                continue
            try:
                if int((row.get("priority") or "0") or 0) < min_priority:
                    continue
            except ValueError:
                continue
            rows.append(row)
    return rows


# ---------------------------------------------------------------------------
# CONFIG — edit these for your event
# ---------------------------------------------------------------------------
CONFIG: dict[str, Any] = {
    # AOI as list of [lon, lat] vertices (close back to start vertex).
    # Default: a bbox covering NE + SE Bangladesh affected by the May–Jun 2025
    # monsoon floods (Sylhet/Sunamganj/Feni/Noakhali/Cumilla/Cox's Bazar).
    "geometry": [
        [89.50, 25.20],   # NW
        [92.70, 25.20],   # NE
        [92.70, 21.00],   # SE
        [89.50, 21.00],   # SW
        [89.50, 25.20],   # close
    ],

    # Pre-flood reference window (Sentinel-1 has ~6-day repeat — give it room).
    "before_start": "2025-04-15",
    "before_end":   "2025-04-30",

    # During / immediately-after flood window.
    "after_start":  "2025-05-29",
    "after_end":    "2025-06-05",

    # SAR parameters
    "polarization": "VH",            # 'VH' typical for flood; 'VV' fallback
    "pass_direction": "DESCENDING",  # or 'ASCENDING'
    "difference_threshold": 1.25,    # tweak if many false +/-

    # Social / news fan-out
    "social_window_days": 3,         # +/- days around after-window
    "districts": [
        "Sylhet", "Sunamganj", "Moulvibazar", "Habiganj", "Netrokona",
        "Noakhali", "Feni", "Cumilla", "Brahmanbaria", "Lakshmipur",
        "Chattogram", "Cox's Bazar", "Khagrachari", "Bandarban", "Rangamati",
        "Bhola",
    ],
    "social_query_terms": [
        "flood", "flooding", "inundation", "monsoon", "cyclone",
    ],

    # Earth Engine Cloud project ID (NOT the number). Must be registered for
    # Earth Engine at https://code.earthengine.google.com/register .
    # Falls back to the EARTHENGINE_PROJECT env var if left as None.
    "ee_project": "disasterrescueai",

    # Output dir
    "out_dir": "outputs",

    # Per-source caps (keep sane)
    "max_per_source": 100,
}


# ---------------------------------------------------------------------------
# STAGE 1 — SAR FLOOD MAPPING (Python port of UN-SPIDER 2019)
# ---------------------------------------------------------------------------
def run_flood_mapping(cfg: dict[str, Any]) -> dict[str, Any]:
    """Compute flood extent + exposure stats in Earth Engine.
    Returns a dict with everything Stage 2 needs.
    """
    try:
        import ee
    except ImportError:  # pragma: no cover
        sys.exit("ERROR: earthengine-api not installed. `pip install earthengine-api`")
    project = cfg.get("ee_project") or os.environ.get("EARTHENGINE_PROJECT")
    if not project:
        sys.exit(
            "ERROR: no Earth Engine project set. Register a Cloud project at\n"
            "  https://code.earthengine.google.com/register\n"
            "then set CONFIG['ee_project'] or the EARTHENGINE_PROJECT env var to its ID."
        )
    try:
        ee.Initialize(project=project)
    except Exception as exc:  # missing/expired credentials -> auth then retry
        msg = str(exc).lower()
        if "not signed up" in msg or "not registered" in msg:
            sys.exit(
                f"ERROR: project '{project}' is not registered for Earth Engine.\n"
                "Register it at https://code.earthengine.google.com/register"
            )
        print(f"  Earth Engine not initialized ({exc}); running ee.Authenticate()...")
        ee.Authenticate()
        ee.Initialize(project=project)
    aoi = ee.Geometry.Polygon([cfg["geometry"]])

    s1 = (
        ee.ImageCollection("COPERNICUS/S1_GRD")
        .filter(ee.Filter.eq("instrumentMode", "IW"))
        .filter(
            ee.Filter.listContains(
                "transmitterReceiverPolarisation", cfg["polarization"]
            )
        )
        .filter(ee.Filter.eq("orbitProperties_pass", cfg["pass_direction"]))
        .filter(ee.Filter.eq("resolution_meters", 10))
        .filterBounds(aoi)
        .select(cfg["polarization"])
    )

    before_col = s1.filterDate(cfg["before_start"], cfg["before_end"])
    after_col = s1.filterDate(cfg["after_start"], cfg["after_end"])

    n_before = before_col.size().getInfo()
    n_after = after_col.size().getInfo()
    print(f"  S1 tiles: before={n_before}  after={n_after}")
    if n_before == 0 or n_after == 0:
        sys.exit(
            "ERROR: empty Sentinel-1 collection. "
            "Widen your date windows or flip pass_direction / polarization."
        )

    before = before_col.mosaic().clip(aoi)
    after = after_col.mosaic().clip(aoi)

    # Speckle reduction
    smoothing_radius = 50
    before_filt = before.focal_mean(smoothing_radius, "circle", "meters")
    after_filt = after.focal_mean(smoothing_radius, "circle", "meters")

    # Change detection
    diff = after_filt.divide(before_filt)
    diff_bin = diff.gt(cfg["difference_threshold"])

    # Mask permanent / seasonal water (>10 mo/yr) using JRC GSW seasonality
    swater = ee.Image("JRC/GSW1_4/GlobalSurfaceWater").select("seasonality")
    swater_mask = swater.gte(10).updateMask(swater.gte(10))
    flooded = diff_bin.where(swater_mask, 0).updateMask(diff_bin)

    # Drop small connected components (noise)
    connections = flooded.connectedPixelCount()
    flooded = flooded.updateMask(connections.gte(8))

    # Mask out steep terrain
    dem = ee.Image("WWF/HydroSHEDS/03VFDEM")
    slope = ee.Algorithms.Terrain(dem).select("slope")
    flooded = flooded.updateMask(slope.lt(5))

    # ---- Flood area (ha) ----
    flood_pixelarea = flooded.multiply(ee.Image.pixelArea())
    flood_stats = flood_pixelarea.reduceRegion(
        reducer=ee.Reducer.sum(),
        geometry=aoi,
        scale=10,
        bestEffort=True,
    )
    flood_area_ha = flood_stats.getNumber(cfg["polarization"]).divide(10000).round()

    # ---- Exposed population (JRC GHSL) ----
    pop = ee.Image("JRC/GHSL/P2016/POP_GPW_GLOBE_V1/2015").clip(aoi)
    flooded_pop = flooded.reproject(crs=pop.projection())
    pop_exposed = pop.updateMask(flooded_pop).updateMask(pop)
    pop_stats = pop_exposed.reduceRegion(
        reducer=ee.Reducer.sum(),
        geometry=aoi,
        scale=250,
        maxPixels=int(1e9),
    )
    n_exposed = pop_stats.getNumber("population_count").round()

    # ---- Affected cropland & urban (MODIS LC) ----
    lc = (
        ee.ImageCollection("MODIS/061/MCD12Q1")
        .filterDate("2014-01-01", cfg["after_end"])
        .sort("system:index", False)
        .select("LC_Type1")
        .first()
        .clip(aoi)
    )
    cropmask = lc.eq(12).Or(lc.eq(14))
    cropland = lc.updateMask(cropmask)
    flooded_modis = flooded.reproject(crs=lc.projection())
    crop_affected = flooded_modis.updateMask(cropland)
    crop_pixelarea = crop_affected.multiply(ee.Image.pixelArea())
    crop_stats = crop_pixelarea.reduceRegion(
        reducer=ee.Reducer.sum(), geometry=aoi, scale=500, maxPixels=int(1e9)
    )
    crop_area_ha = crop_stats.getNumber(cfg["polarization"]).divide(10000).round()

    urban = lc.updateMask(lc.eq(13))
    urban_affected = urban.mask(flooded_modis).updateMask(urban)
    urban_pixelarea = urban_affected.multiply(ee.Image.pixelArea())
    urban_stats = urban_pixelarea.reduceRegion(
        reducer=ee.Reducer.sum(), geometry=aoi, scale=500, bestEffort=True
    )
    urban_area_ha = urban_stats.getNumber("LC_Type1").divide(10000).round()

    # ---- Vectorize flood extent ----
    # reduceToVectors emits one polygon per connected blob; at 30 m over a large
    # AOI that easily exceeds getInfo()'s hard 5000-element cap. Vectorize a bit
    # coarser, then dissolve everything into a single multipolygon so getInfo
    # pulls one feature instead of thousands. A dissolved extent is also what a
    # downstream flood-extent map layer wants.
    flooded_vec = flooded.reduceToVectors(
        scale=100,
        geometryType="polygon",
        geometry=aoi,
        eightConnected=False,
        bestEffort=True,
        maxPixels=int(1e10),
        tileScale=4,
    )
    dissolved = flooded_vec.union(maxError=ee.ErrorMargin(30))
    fc = ee.FeatureCollection(dissolved).getInfo()

    aoi_geo = aoi.getInfo()

    # Pull AOI bbox for downstream geo-filtering
    coords = aoi_geo["coordinates"][0]
    lons = [c[0] for c in coords]
    lats = [c[1] for c in coords]
    bbox = {
        "min_lon": min(lons), "max_lon": max(lons),
        "min_lat": min(lats), "max_lat": max(lats),
    }

    return {
        "flood_area_ha": flood_area_ha.getInfo(),
        "exposed_pop": n_exposed.getInfo(),
        "crop_affected_ha": crop_area_ha.getInfo(),
        "urban_affected_ha": urban_area_ha.getInfo(),
        "after_start": cfg["after_start"],
        "after_end": cfg["after_end"],
        "before_start": cfg["before_start"],
        "before_end": cfg["before_end"],
        "polarization": cfg["polarization"],
        "pass_direction": cfg["pass_direction"],
        "difference_threshold": cfg["difference_threshold"],
        "n_tiles_before": n_before,
        "n_tiles_after": n_after,
        "aoi_geojson": aoi_geo,
        "aoi_bbox": bbox,
        "flood_extent_geojson": fc,
    }


# ---------------------------------------------------------------------------
# STAGE 2 — OPEN-SOURCE SOCIAL / NEWS FETCHERS
# ---------------------------------------------------------------------------
def time_window(after_start: str, after_end: str, padding: int) -> tuple[str, str]:
    s = dt.date.fromisoformat(after_start) - dt.timedelta(days=padding)
    e = dt.date.fromisoformat(after_end) + dt.timedelta(days=padding)
    return s.isoformat(), e.isoformat()


def fetch_reliefweb(start: str, end: str, country: str = "bgd",
                    limit: int = 100) -> list[dict]:
    """ReliefWeb API — UN OCHA humanitarian data portal. Free, no auth.

    As of 2025-11-01 ReliefWeb requires a *pre-approved* appname; ad-hoc names
    are rejected with HTTP 410 Gone. Register one (org + purpose + random chars)
    at https://reliefweb.int/help/api and set RELIEFWEB_APPNAME to it.
    """
    appname = os.environ.get("RELIEFWEB_APPNAME", "bd-flood-signal-pipeline")
    url = "https://api.reliefweb.int/v1/reports"
    params = {
        "appname": appname,
        "limit": min(limit, 100),
        "fields[include][]": [
            "title", "url", "date.created", "source.name", "body-html",
            "primary_country.iso3",
        ],
        "filter[operator]": "AND",
        "filter[conditions][0][field]": "primary_country.iso3",
        "filter[conditions][0][value]": country,
        "filter[conditions][1][field]": "date.created",
        "filter[conditions][1][value][from]": start + "T00:00:00+00:00",
        "filter[conditions][1][value][to]": end + "T23:59:59+00:00",
        "sort[]": "date.created:desc",
    }
    out: list[dict] = []
    try:
        r = http_get(url, params=params)
        for h in r.json().get("data", []):
            f = h.get("fields", {})
            src_list = f.get("source") or [{}]
            out.append({
                "source": "reliefweb",
                "title": f.get("title", ""),
                "url": f.get("url", ""),
                "date": f.get("date", {}).get("created", ""),
                "publisher": src_list[0].get("name", ""),
                "snippet": (f.get("body-html", "") or "")[:500],
            })
    except Exception as exc:
        is_410 = getattr(getattr(exc, "response", None), "status_code", None) == 410
        if is_410:
            print(
                f"  WARN reliefweb: 410 Gone — appname {appname!r} not approved. "
                "Register at https://reliefweb.int/help/api and set "
                "RELIEFWEB_APPNAME."
            )
        else:
            print(f"  WARN reliefweb: {exc}")
    return out


def fetch_gdelt(start: str, end: str, query: str, limit: int = 100) -> list[dict]:
    """GDELT 2.0 DOC API — open archive of global news.

    GDELT DOC query syntax: space = implicit AND; parentheses may ONLY wrap
    OR'd terms. Wrapping AND'd groups in parens (or using a literal ``AND``)
    makes the API return an HTTP-200 error body and zero articles, so the
    country scope is appended with a space, never extra parens.
    """
    url = "https://api.gdeltproject.org/api/v2/doc/doc"
    fmt = "%Y%m%d%H%M%S"
    s = dt.datetime.fromisoformat(start).strftime(fmt)
    e_dt = dt.datetime.fromisoformat(end)
    if (e_dt.hour, e_dt.minute, e_dt.second) == (0, 0, 0):
        # Date-only input: cover the whole final day, not just its midnight.
        e_dt = e_dt.replace(hour=23, minute=59, second=59)
    e = e_dt.strftime(fmt)
    params = {
        "query": f"{query} sourcecountry:BG",  # BG = Bangladesh (FIPS) in GDELT
        "mode": "ArtList",
        "format": "json",
        "maxrecords": min(limit, 250),
        "startdatetime": s,
        "enddatetime": e,
        "sort": "datedesc",
    }
    out: list[dict] = []
    try:
        # GDELT enforces >= 5 s between requests; the default 2 s/4 s backoff
        # never clears a 429, so retry on GDELT's own cadence.
        r = http_get(url, params=params, retries=4, backoff=6.0)
        try:
            body = r.json()
        except ValueError:
            # GDELT reports query-syntax errors as a plain-text 200 body.
            print(f"  WARN gdelt: non-JSON response (query syntax?): {r.text[:120]!r}")
            return out
        for a in body.get("articles", []):
            out.append({
                "source": "gdelt",
                "title": a.get("title", ""),
                "url": a.get("url", ""),
                "date": a.get("seendate", ""),
                "publisher": a.get("domain", ""),
                "snippet": (a.get("excerpt") or "")[:500],
            })
    except Exception as exc:
        print(f"  WARN gdelt: {exc}")
    return out


def _in_window(date_str: str, start: str | None, end: str | None) -> bool:
    """True if an ISO-ish date string falls inside [start, end] (inclusive).

    Dates that can't be parsed are kept — dropping them would silently lose
    signals, and the window filter is a recall aid, not a validator.
    """
    if not (start or end) or not date_str:
        return True
    try:
        d = dt.date.fromisoformat(date_str[:10])
    except ValueError:
        return True
    if start and d < dt.date.fromisoformat(start):
        return False
    if end and d > dt.date.fromisoformat(end):
        return False
    return True


def _shape_mastodon_status(s: dict, instance: str) -> dict:
    content = (s.get("content", "") or "").replace("<p>", "").replace("</p>", " ")
    return {
        "source": f"mastodon:{instance}",
        "title": s.get("account", {}).get("display_name", "") + ": " + content[:120],
        "url": s.get("url", ""),
        "date": s.get("created_at", ""),
        "publisher": s.get("account", {}).get("acct", ""),
        "snippet": content[:500],
    }


def fetch_mastodon(query: str, instance: str = "mastodon.social",
                   limit: int = 40, start: str | None = None,
                   end: str | None = None) -> list[dict]:
    """Mastodon public search — open API on the named instance.

    Note: Mastodon search returns the instance's federated index, not the
    whole fediverse. Most instances (mastodon.social included) restrict
    full-text status search to *authenticated* users and return an empty
    statuses list for anonymous callers — pair this with
    :func:`fetch_mastodon_tag`, which needs no auth.
    """
    url = f"https://{instance}/api/v2/search"
    params = {"q": query, "type": "statuses", "limit": min(limit, 40)}
    out: list[dict] = []
    try:
        r = requests.get(url, params=params, timeout=30)
        r.raise_for_status()
        for s in r.json().get("statuses", []):
            if _in_window(s.get("created_at", ""), start, end):
                out.append(_shape_mastodon_status(s, instance))
    except Exception as exc:
        print(f"  WARN mastodon@{instance}: {exc}")
    return out


def fetch_mastodon_tag(tag: str, instance: str = "mastodon.social",
                       limit: int = 40, start: str | None = None,
                       end: str | None = None) -> list[dict]:
    """Mastodon public hashtag timeline — no auth required (unlike /v2/search).

    The timeline endpoint can't time-filter server-side, so results are
    filtered to [start, end] client-side; for past event windows this honestly
    yields nothing rather than mislabelling current posts as event-time.
    """
    url = f"https://{instance}/api/v1/timelines/tag/{tag}"
    params = {"limit": min(limit, 40)}
    out: list[dict] = []
    try:
        r = requests.get(url, params=params, timeout=30)
        r.raise_for_status()
        for s in r.json():
            if _in_window(s.get("created_at", ""), start, end):
                out.append(_shape_mastodon_status(s, instance))
    except Exception as exc:
        print(f"  WARN mastodon-tag@{instance}: {exc}")
    return out


def fetch_bluesky(query: str, limit: int = 100,
                  start: str | None = None, end: str | None = None) -> list[dict]:
    """Bluesky public AT Protocol search — open, no auth needed.

    *start*/*end* (ISO dates) map to the endpoint's ``since``/``until`` so
    results respect the event window instead of returning whatever is current.
    """
    url = "https://public.api.bsky.app/xrpc/app.bsky.feed.searchPosts"
    params: dict[str, Any] = {"q": query, "limit": min(limit, 100)}
    if start:
        params["since"] = f"{start}T00:00:00Z"
    if end:
        params["until"] = f"{end}T23:59:59Z"
    out: list[dict] = []
    try:
        r = http_get(url, params=params)
        for p in r.json().get("posts", []):
            handle = p.get("author", {}).get("handle", "")
            text = (p.get("record", {}) or {}).get("text", "")
            uri = p.get("uri", "")
            post_id = uri.split("/")[-1] if uri else ""
            post_url = (
                f"https://bsky.app/profile/{handle}/post/{post_id}"
                if handle and post_id else ""
            )
            out.append({
                "source": "bluesky",
                "title": (handle + ": " + text[:120]) if handle else text[:140],
                "url": post_url,
                "date": (p.get("record", {}) or {}).get("createdAt", ""),
                "publisher": handle,
                "snippet": text[:500],
            })
    except Exception as exc:
        print(f"  WARN bluesky: {exc}")
    return out


def fetch_youtube(start: str, end: str, query: str | None = None,
                  channel_id: str | None = None, limit: int = 50,
                  api_key: str | None = None) -> list[dict]:
    """YouTube Data API v3 — search.list, optionally scoped to a channel.

    Costs 100 quota units per call (search.list is the binding constraint at
    the free 10 000/day tier). At least one of `query` or `channel_id` must
    be set.

    Args:
        start, end:     ISO date strings (YYYY-MM-DD). Converted to RFC3339.
        query:          keyword(s) to search; pass None for channel-only sweep.
        channel_id:     YouTube channel ID (UCxxx); pass None for open search.
        limit:          max results (YouTube cap is 50 per call).
        api_key:        YOUTUBE_API_KEY env var by default.

    Returns:
        List of dicts in the standard pipeline shape (source/title/url/
        date/publisher/snippet). Empty list on quota exhaustion or any other
        error — does not raise.
    """
    api_key = api_key or os.environ.get("YOUTUBE_API_KEY")
    if not api_key:
        return []
    if not query and not channel_id:
        return []

    # publishedAfter / publishedBefore are RFC3339; add Z for UTC.
    published_after = f"{start}T00:00:00Z"
    published_before = f"{end}T23:59:59Z"

    params: dict[str, Any] = {
        "key": api_key,
        "part": "snippet",
        "type": "video",
        "publishedAfter": published_after,
        "publishedBefore": published_before,
        "maxResults": min(max(limit, 1), 50),
        "order": "date",
    }
    if query:
        params["q"] = query
        # Bias toward Bangladesh-language content. These are *hints*, not
        # filters — YouTube still returns the algorithmically-best matches.
        params["regionCode"] = "BD"
        params["relevanceLanguage"] = "bn"
    if channel_id:
        params["channelId"] = channel_id

    url = "https://www.googleapis.com/youtube/v3/search"
    out: list[dict] = []
    try:
        r = requests.get(url, params=params, timeout=30)
        if r.status_code == 403:
            # Quota exhausted, key invalid, or referer/IP block. Don't fail
            # the run — let the rest of the pipeline keep going.
            err = (r.json().get("error", {}) or {}).get("message", "")
            print(f"  WARN youtube: 403 ({err or 'quotaExceeded?'})")
            return []
        r.raise_for_status()
        for it in r.json().get("items", []):
            vid = (it.get("id") or {}).get("videoId")
            if not vid:
                continue
            sn = it.get("snippet") or {}
            out.append({
                "source": "youtube" + (f":channel:{channel_id}" if channel_id else ""),
                "title": sn.get("title", ""),
                "url": f"https://www.youtube.com/watch?v={vid}",
                "date": sn.get("publishedAt", ""),
                "publisher": sn.get("channelTitle", ""),
                "snippet": (sn.get("description") or "")[:500],
            })
    except Exception as exc:
        print(f"  WARN youtube: {exc}")
    return out


TELEGRAM_SESSION = Path(__file__).parent / "bd_flood_telegram"


def fetch_telegram(channels: list[str], start: str, end: str,
                   limit: int = 100) -> list[dict]:
    """Telegram channel backfill via Telethon (MTProto user API).

    Iterates each public channel's history newest-first from *end* and stops
    at *start*, keeping flood-relevant messages (Bangla + English keyword
    filter). Messages carrying a geo attachment surface ``lat``/``lon``.

    Requires TELEGRAM_API_ID + TELEGRAM_API_HASH (https://my.telegram.org)
    and a one-time interactive login that creates ``bd_flood_telegram.session``
    next to this file — run ``python app_v3.py --telegram-login`` once.
    Without a session (or credentials, or telethon) it warns and returns [].
    """
    api_id = os.getenv("TELEGRAM_API_ID")
    api_hash = os.getenv("TELEGRAM_API_HASH")
    if not (api_id and api_hash) or not channels:
        return []
    try:
        from telethon.sync import TelegramClient
    except ImportError:
        print("  WARN telegram: telethon not installed (`uv add telethon`)")
        return []
    if not TELEGRAM_SESSION.with_suffix(".session").exists() \
            and not sys.stdin.isatty():
        print("  WARN telegram: no session file — run "
              "`python app_v3.py --telegram-login` once (interactive)")
        return []

    s_dt = dt.datetime.fromisoformat(start).replace(tzinfo=dt.timezone.utc)
    e_dt = dt.datetime.fromisoformat(end).replace(
        hour=23, minute=59, second=59, tzinfo=dt.timezone.utc)

    def _relevant(text: str) -> bool:
        if is_flood_relevant is not None:
            return is_flood_relevant(text)
        return "flood" in text.lower() or "বন্যা" in text

    out: list[dict] = []
    try:
        with TelegramClient(str(TELEGRAM_SESSION), int(api_id), api_hash) as client:
            for ch in channels:
                username = ch.lstrip("@")
                kept = 0
                try:
                    # offset_date walks history older-than-end, newest first;
                    # bail at the window start. Hard cap keeps one noisy
                    # channel from eating the whole run.
                    for msg in client.iter_messages(
                            ch, offset_date=e_dt, limit=1000):
                        if msg.date < s_dt:
                            break
                        text = msg.message or ""
                        if not text or not _relevant(text):
                            continue
                        geo = getattr(msg, "geo", None)
                        out.append({
                            "source": f"telegram:@{username}",
                            "title": text.replace("\n", " ")[:140],
                            "url": f"https://t.me/{username}/{msg.id}",
                            "date": msg.date.isoformat(),
                            "publisher": f"@{username}",
                            "snippet": text[:500],
                            "lat": getattr(geo, "lat", None),
                            "lon": getattr(geo, "long", None),
                        })
                        kept += 1
                        if kept >= limit:
                            break
                except Exception as exc:
                    print(f"  WARN telegram:{ch}: {exc}")
    except Exception as exc:
        print(f"  WARN telegram: {exc}")
    return out


def fetch_rss(feed_urls: Iterable[str], start: str, end: str,
              terms: list[str]) -> list[dict]:
    """RSS / Atom feeds, filtered by date and term."""
    if feedparser is None:
        print("  WARN feedparser not installed; skipping RSS fetch")
        return []
    s = dt.date.fromisoformat(start)
    e = dt.date.fromisoformat(end)
    terms_l = [t.lower() for t in terms]
    out: list[dict] = []
    for url in feed_urls:
        try:
            f = feedparser.parse(url)
            for entry in f.entries:
                pub = entry.get("published_parsed") or entry.get("updated_parsed")
                if not pub:
                    continue
                d = dt.date(pub.tm_year, pub.tm_mon, pub.tm_mday)
                if not (s <= d <= e):
                    continue
                blob = (entry.get("title", "") + " " + entry.get("summary", "")).lower()
                if not any(t in blob for t in terms_l):
                    continue
                out.append({
                    "source": "rss",
                    "title": entry.get("title", ""),
                    "url": entry.get("link", ""),
                    "date": d.isoformat(),
                    "publisher": (f.feed.get("title", url) if f.feed else url),
                    "snippet": (entry.get("summary", "") or "")[:500],
                })
        except Exception as exc:
            print(f"  WARN rss {url}: {exc}")
    return out


# ---------------------------------------------------------------------------
# AGGREGATION + REPORT
# ---------------------------------------------------------------------------
def aggregate(cfg: dict[str, Any], flood_out: dict[str, Any]) -> dict[str, Any]:
    win_start, win_end = time_window(
        flood_out["after_start"], flood_out["after_end"],
        cfg["social_window_days"],
    )
    print(f"  signal window: {win_start} -> {win_end}")

    # Per-source queries
    base_terms = cfg["social_query_terms"]
    place_terms = cfg["districts"]
    rss_terms = base_terms + place_terms
    # GDELT DOC syntax: space = AND, parens ONLY around OR groups. A literal
    # "AND" (or parens around AND'd groups) makes the API return an error body
    # with zero articles. Prefer the bilingual builder so Bangla-only coverage
    # ("বন্যা ফেনী") isn't silently missed.
    if gdelt_bilingual_query is not None:
        text_query = gdelt_bilingual_query(
            "flood flooding inundation monsoon", "Bangladesh")
    else:
        text_query = "(flood OR flooding OR inundation OR monsoon) Bangladesh"
    social_phrase = "Bangladesh flood"
    social_phrase_bn = "বন্যা"  # bonna — flood
    # Query expansion beyond the two legacy phrases: Bangla flash-flood terms
    # (a পাহাড়ি ঢল post rarely contains "বন্যা") plus district-scoped Bangla
    # queries for the configured districts. Kept modest — every term is one
    # API request per platform/instance and Bluesky rate-limits aggressively.
    social_queries_bn: list[str] = [social_phrase_bn] + list(_KW_FLASH_FLOOD)
    if _kw_bengali_place is not None:
        for d in place_terms[:6]:
            bn_place = _kw_bengali_place(d)
            if bn_place:
                social_queries_bn.append(f"বন্যা {bn_place}")
    _seen_q: set[str] = set()
    social_queries_bn = [q for q in social_queries_bn
                         if not (q in _seen_q or _seen_q.add(q))]

    rss_feeds = [
        "https://reliefweb.int/country/bgd/rss.xml",
        "https://www.thedailystar.net/rss.xml",
        "https://www.tbsnews.net/rss.xml",
        "https://en.prothomalo.com/feed",
    ]

    signals: list[dict] = []
    print("  -> ReliefWeb")
    signals += fetch_reliefweb(win_start, win_end, limit=cfg["max_per_source"])
    print("  -> GDELT")
    signals += fetch_gdelt(win_start, win_end, text_query,
                           limit=cfg["max_per_source"])
    print("  -> Mastodon (search + #flood / #বন্যা tag timelines)")
    signals += fetch_mastodon(social_phrase, "mastodon.social",
                              limit=cfg["max_per_source"],
                              start=win_start, end=win_end)
    signals += fetch_mastodon(social_phrase, "mas.to",
                              limit=cfg["max_per_source"],
                              start=win_start, end=win_end)
    # Tags must be single tokens; "পাহাড়ি ঢল" as a hashtag is #পাহাড়িঢল.
    for tag in ("flood", social_phrase_bn, "জলাবদ্ধতা", "ঘূর্ণিঝড়",
                "পাহাড়িঢল"):
        signals += fetch_mastodon_tag(tag, "mastodon.social",
                                      limit=cfg["max_per_source"],
                                      start=win_start, end=win_end)
    bsky_queries = [social_phrase] + social_queries_bn
    print(f"  -> Bluesky ({len(bsky_queries)} queries, EN + BN "
          f"+ flash-flood + district terms)")
    for q in bsky_queries:
        signals += fetch_bluesky(q, limit=cfg["max_per_source"],
                                 start=win_start, end=win_end)

    # YouTube Data API — gated on YOUTUBE_API_KEY. Free tier is 10k units/day;
    # each search.list call costs 100 units. We do one open-keyword sweep plus
    # one channel-scoped sweep per row in flood_channels_watchlist.csv where
    # platform=youtube and priority >= 3. Budget at default settings: 100u for
    # the open sweep + 100u per curated channel.
    if os.getenv("YOUTUBE_API_KEY"):
        print("  -> YouTube (open keyword sweep)")
        yt_query = (youtube_bilingual_query(social_phrase)
                    if youtube_bilingual_query is not None else social_phrase)
        signals += fetch_youtube(
            win_start, win_end, query=yt_query,
            limit=cfg["max_per_source"],
        )
        yt_channels = _watchlist_rows("youtube", min_priority=3)
        if yt_channels:
            print(f"  -> YouTube channels ({len(yt_channels)})")
            for row in yt_channels:
                ch_id = (row.get("handle") or "").strip()
                if not ch_id.startswith("UC"):
                    # Only numeric/UC channel IDs are supported by the API in
                    # one call. @handles need a separate channels.list lookup
                    # first — out of scope for the default loop.
                    print(f"     skip {ch_id!r} (not a UC… channel ID)")
                    continue
                signals += fetch_youtube(
                    win_start, win_end, channel_id=ch_id,
                    limit=cfg["max_per_source"],
                )

    # Telegram channel backfill — gated on MTProto credentials + a session
    # file + telegram rows in the watchlist.
    if os.getenv("TELEGRAM_API_ID") and os.getenv("TELEGRAM_API_HASH"):
        tg_rows = _watchlist_rows("telegram", min_priority=1)
        if tg_rows:
            print(f"  -> Telegram ({len(tg_rows)} channels)")
            signals += fetch_telegram(
                [r["handle"] for r in tg_rows if (r.get("handle") or "").strip()],
                win_start, win_end, limit=cfg["max_per_source"],
            )
        else:
            print("  -> Telegram: credentials set but no telegram rows in watchlist")

    print("  -> RSS feeds")
    signals += fetch_rss(rss_feeds, win_start, win_end, rss_terms)

    # Facebook Pages — gated on a System User token; off by default. Posts are
    # already filtered to flood-relevant Bangla/English text inside the helper.
    if os.getenv("META_SYSTEM_USER_TOKEN") and fetch_page_posts is not None:
        since_ts = int(dt.datetime.fromisoformat(win_start).timestamp())
        until_ts = int(
            dt.datetime.fromisoformat(win_end).replace(hour=23, minute=59, second=59).timestamp()
        )
        page_ids = (
            facebook_page_ids_from_watchlist()
            if facebook_page_ids_from_watchlist is not None else []
        )
        if page_ids:
            print(f"  -> Facebook Pages ({len(page_ids)})")
            for page_id in page_ids:
                try:
                    signals += fetch_page_posts(
                        page_id, since_ts, until_ts, limit=cfg["max_per_source"],
                        bbox=flood_out.get("aoi_bbox"),
                    )
                except Exception as exc:
                    print(f"  WARN facebook:{page_id}: {exc}")
        else:
            print("  -> Facebook Pages: token set but no page_id rows in watchlist")

    # Uniform relevance post-filter (guide §1): query-side terms differ per
    # source (tag timelines and RSS term lists admit non-flood content), so
    # enforce is_flood_relevant once here over every source's text fields.
    if is_flood_relevant is not None:
        n_pre = len(signals)
        signals = [
            s for s in signals
            if is_flood_relevant(" ".join(
                str(s.get(k) or "") for k in ("title", "snippet", "text")))
        ]
        if len(signals) != n_pre:
            print(f"  relevance filter: kept {len(signals)}/{n_pre} signals")

    # Dedup by URL (keep first hit)
    seen, uniq = set(), []
    for s in signals:
        u = s.get("url") or ""
        key = u or (s.get("source", "") + "::" + s.get("title", "")[:80])
        if key in seen:
            continue
        seen.add(key)
        uniq.append(s)

    by_source: dict[str, int] = {}
    for s in uniq:
        by_source[s.get("source", "?")] = by_source.get(s.get("source", "?"), 0) + 1

    return {
        "window_start": win_start,
        "window_end": win_end,
        "n_signals": len(uniq),
        "by_source": by_source,
        "signals": uniq,
    }


def write_outputs(cfg: dict[str, Any], flood_out: dict[str, Any],
                  social_out: dict[str, Any]) -> None:
    out_dir = Path(cfg["out_dir"])
    out_dir.mkdir(exist_ok=True, parents=True)

    # encoding="utf-8" everywhere: signal titles/snippets carry Bangla, and
    # Windows' default locale codec (cp1252) can't encode it.
    extent = flood_out.pop("flood_extent_geojson")
    (out_dir / "flood_extent.geojson").write_text(
        json.dumps(extent, indent=2), encoding="utf-8")
    (out_dir / "flood_stats.json").write_text(
        json.dumps(flood_out, indent=2, default=str), encoding="utf-8"
    )
    (out_dir / "social_signals.json").write_text(
        json.dumps(social_out, indent=2, default=str), encoding="utf-8"
    )

    md: list[str] = []
    md.append("# Flood Signal Report\n")
    md.append(f"**Flood window:** {flood_out['after_start']} -> {flood_out['after_end']}  ")
    md.append(f"**Pre-event reference:** {flood_out['before_start']} -> {flood_out['before_end']}  ")
    md.append(f"**SAR config:** {flood_out['polarization']} / {flood_out['pass_direction']} / threshold {flood_out['difference_threshold']}  ")
    md.append(f"**S1 tiles used:** before={flood_out['n_tiles_before']}  after={flood_out['n_tiles_after']}  ")
    md.append("")
    md.append(f"**Estimated flood area:** {flood_out['flood_area_ha']} ha  ")
    md.append(f"**Estimated exposed population:** {flood_out['exposed_pop']}  ")
    md.append(f"**Affected cropland:** {flood_out['crop_affected_ha']} ha  ")
    md.append(f"**Affected urban:** {flood_out['urban_affected_ha']} ha  ")
    md.append("")
    md.append(
        f"**Social/news window:** {social_out['window_start']} -> "
        f"{social_out['window_end']} ({social_out['n_signals']} signals total)"
    )
    md.append("")
    md.append("**By source:**")
    for k, v in sorted(social_out["by_source"].items()):
        md.append(f"- {k}: {v}")
    md.append("")

    by_src: dict[str, list[dict]] = {}
    for s in social_out["signals"]:
        by_src.setdefault(s.get("source", "?"), []).append(s)
    for src, items in sorted(by_src.items()):
        md.append(f"\n## {src} ({len(items)})\n")
        for s in items[:30]:
            title = (s.get("title") or "").replace("\n", " ")[:160].strip() or "(no title)"
            url = s.get("url") or ""
            date = (s.get("date") or "")[:19]
            pub = s.get("publisher") or ""
            link = f"[{title}]({url})" if url else title
            md.append(f"- **{date}** — {link}  \n  {pub}")
    (out_dir / "social_signals.md").write_text("\n".join(md), encoding="utf-8")

    print(f"  wrote {out_dir.resolve()}/")


def main() -> None:
    cfg = CONFIG
    print("Stage 1: Earth Engine SAR flood mapping ...")
    flood_out = run_flood_mapping(cfg)
    print(
        f"  flood area: {flood_out['flood_area_ha']} ha  "
        f"exposed pop: {flood_out['exposed_pop']}  "
        f"crop: {flood_out['crop_affected_ha']} ha  "
        f"urban: {flood_out['urban_affected_ha']} ha"
    )

    print("\nStage 2: Open-source social + news signal fetch ...")
    social_out = aggregate(cfg, flood_out)

    print("\nWriting outputs ...")
    write_outputs(cfg, flood_out, social_out)
    print("Done.")


if __name__ == "__main__":
    main()
