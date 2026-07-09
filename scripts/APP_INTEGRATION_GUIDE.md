# app.py Integration Guide — Bangladesh Flood Signal Pipeline

**Audience:** the local AI agent (Claude Code, Codex, OpenCode, Aider, etc.) tasked with updating `app.py` to integrate the new capabilities documented in this wiki since the last revision.

**Goal:** wire Facebook Graph API access, Bellingcat OSM Search geolocation, OpenStreetMap Overpass queries, the Bengali keyword module, and the channel watchlist pattern into the existing `app.py`. Preserve the existing SAR / GEE pipeline plumbing.

---

## 0. Read these first (self-contained briefing)

Before writing any code, read the following from this repo:

| Path | Why |
|---|---|
| `CLAUDE.md` | Wiki schema and operating manual |
| `wiki/maps-overview.md` | Catalogue of every data layer the wiki tracks |
| `wiki/concepts/bengali-flood-keywords.md` | Bangla flood keyword reference |
| `wiki/tools/facebook-graph-api.md` | Facebook integration guidance |
| `wiki/sources/facebook-graph-api-rate-limits.md` | Rate-limit formulas + error codes |
| `wiki/tools/bellingcat-osm-search.md` | Geolocation tool integration |
| `wiki/sources/williams-2023-osm-search-bellingcat.md` | Worked-example tutorial |
| `wiki/datasets/openstreetmap.md` | OSM primitives (nodes/ways/relations), access paths |
| `wiki/tools/telethon.md` | Telegram real-time streaming |
| `wiki/tools/telegago.md` | Telegram CSE discovery |
| `wiki/tools/reddit-archives.md` | Reddit historical access |
| `wiki/concepts/emergency-communication-channels.md` | Stack overview |
| `scripts/bangladesh_flood_signal_pipeline.py` | Current Stage-2 batch fetcher; preserve its shape |
| `scripts/flood_keywords_bn.py` | **Import this** — already provides ALL, bilingual_pairs(), telegago_seeds() |
| `scripts/retag_wiki.py` | Not relevant to app.py, but documents the tag scheme |

Then inspect `app.py` itself before doing anything. Most likely it is one of:

- **A. Streamlit dashboard** — single-file UI on top of the pipeline outputs (look for `import streamlit as st`).
- **B. FastAPI / Flask app** — JSON API serving the pipeline (look for `from fastapi import FastAPI` or `from flask import Flask`).
- **C. Notebook-style script** — orchestrator that calls into pipeline functions (look for `if __name__ == "__main__":` and no web framework imports).
- **D. geemap / leafmap app** — Jupyter / Solara dashboard (look for `import geemap` or `import solara`).

The integration patterns below are written generically; adapt the wiring to whichever pattern app.py uses.

---

## 1. Drop-in: Bengali keyword filter

This is the cheapest and highest-leverage addition. The module is already on disk.

```python
# At the top of app.py, alongside other imports
from flood_keywords_bn import ALL, telegago_seeds, bilingual_pairs

# Precompile a regex (faster than repeated substring checks)
import re
KEYWORD_PATTERN = re.compile(
    "|".join(re.escape(k) for k in ALL),
    re.IGNORECASE,
)

def is_flood_relevant(text: str | None) -> bool:
    """True if `text` contains any tracked flood/monsoon term (Bangla or English)."""
    if not text:
        return False
    return KEYWORD_PATTERN.search(text) is not None
```

**Apply at every ingest call site** — replace ad-hoc `"flood" in text.lower()` checks with `is_flood_relevant(text)`. This single change picks up Bangla posts that monolingual filters miss.

---

## 2. Channel watchlist pattern

Sustains the discovery → curation → streaming workflow without hard-coding channel handles in app.py.

### 2.1 Create the watchlist CSV

If `scripts/flood_channels_watchlist.csv` does not exist, create it with this header and a few seed rows. The local AI should **not invent specific channel handles** — leave the rows empty for the user to populate.

```csv
platform,handle,page_id,category,region,language,priority,discovered_via,added_date,notes
# Example schema — populate manually. platform ∈ telegram|youtube|facebook|
# discord|bluesky|mastodon; page_id is Facebook-only (numeric ID, cached once
# resolved). Leave page_id empty for non-Facebook rows.
# telegram,@some_district_news,,news_aggregator,sylhet,bn,4,telegago,2026-05-01,
# facebook,bdrcs.org,,agency_page,national,en,5,manual,2026-05-01,
```

### 2.2 Add a loader to flood_keywords_bn.py (or as its own module)

```python
# scripts/flood_channels_watchlist.py
import csv
from pathlib import Path

WATCHLIST_PATH = Path(__file__).parent / "flood_channels_watchlist.csv"

def load_watchlist(min_priority: int = 1) -> list[dict]:
    """Return list of channel dicts from the watchlist CSV."""
    if not WATCHLIST_PATH.exists():
        return []
    with WATCHLIST_PATH.open(encoding="utf-8") as f:
        reader = csv.DictReader(
            (line for line in f if not line.startswith("#"))
        )
        return [
            row for row in reader
            if int(row.get("priority", "0") or 0) >= min_priority
        ]

def telegram_channels(min_priority: int = 1) -> list[str]:
    """Just the Telegram channel handles (rows where handle starts with @)."""
    return [
        r["handle"] for r in load_watchlist(min_priority)
        if r["handle"].startswith("@")
    ]
```

`app.py` imports `telegram_channels()` and feeds it into the Telethon subscriber.

---

## 3. Facebook Graph API integration

### 3.1 Configuration

Add to `app.py`'s config block (or `.env`):

```python
META_SYSTEM_USER_TOKEN = os.getenv("META_SYSTEM_USER_TOKEN")  # required for Pages
META_APP_ID = os.getenv("META_APP_ID")
META_APP_SECRET = os.getenv("META_APP_SECRET")
GRAPH_API_VERSION = os.getenv("GRAPH_API_VERSION", "v25.0")  # env-overridable
```

**Authoritative reference for rate limits:** `wiki/sources/facebook-graph-api-rate-limits.md`. The local AI must respect the formulas:

- Platform Rate Limit (app token): `200 × Users / hour`. Do **NOT** use app tokens for a production pipeline with no end-user base — quotas are near-zero.
- BUC Rate Limit (Pages, System User token): `4 800 × Engaged Users / 24h`. This is the right token type for the pipeline.

### 3.2 Fetcher with header-driven back-off

```python
import json
import time
import requests

GRAPH = f"https://graph.facebook.com/{GRAPH_API_VERSION}"

def _check_throttle(response: requests.Response) -> float:
    """Return seconds to sleep if approaching a rate limit, else 0."""
    # Platform header
    usage = response.headers.get("x-app-usage")
    if usage:
        u = json.loads(usage)
        if max(u.get("call_count", 0),
               u.get("total_cputime", 0),
               u.get("total_time", 0)) >= 75:
            return 300  # 5-minute back-off
    # BUC header (may carry multiple business-object IDs)
    buc = response.headers.get("x-business-use-case-usage")
    if buc:
        b = json.loads(buc)
        for obj_id, entries in b.items():
            for entry in entries:
                etr = entry.get("estimated_time_to_regain_access", 0) or 0
                if etr > 0:
                    return etr * 60  # field is in minutes
                if max(entry.get("call_count", 0),
                       entry.get("total_cputime", 0),
                       entry.get("total_time", 0)) >= 75:
                    return 300
    return 0


def fetch_page_posts(page_id: str, since_ts: int, until_ts: int,
                     limit: int = 100) -> list[dict]:
    """Pull recent posts from a Facebook Page. Honours rate-limit headers.

    Requires META_SYSTEM_USER_TOKEN with appropriate Page-level grants.
    Re-reads the env var at call time so a token set after import works.
    """
    token = os.getenv("META_SYSTEM_USER_TOKEN")
    if not token:
        return []
    # The token travels in the Authorization header, NEVER the URL —
    # otherwise raise_for_status() exception text (which embeds r.url),
    # proxy records and server logs all leak the credential.
    headers = {"Authorization": f"Bearer {token}"}
    params = {
        "fields": "id,message,created_time,permalink_url,place,reactions.summary(true),comments.summary(true)",
        "since": since_ts,
        "until": until_ts,
        "limit": limit,
    }
    r = requests.get(f"{GRAPH}/{page_id}/posts", params=params,
                     headers=headers, timeout=30)
    delay = _check_throttle(r)
    if delay:
        time.sleep(delay)
    r.raise_for_status()
    posts = r.json().get("data", [])
    return [
        {
            "source": f"facebook:{page_id}",
            "id": p["id"],
            "text": p.get("message", ""),
            "url": p.get("permalink_url"),
            "created_at": p.get("created_time"),
            "reactions": p.get("reactions", {}).get("summary", {}).get("total_count", 0),
            "comments": p.get("comments", {}).get("summary", {}).get("total_count", 0),
        }
        for p in posts
        if is_flood_relevant(p.get("message"))  # Bengali keyword filter
    ]
```

### 3.3 Error handling

Per `wiki/sources/facebook-graph-api-rate-limits.md`:

```python
THROTTLE_CODES = {4, 17, 32, 613, 80000, 80001, 80002, 80003,
                  80004, 80005, 80006, 80008, 80009, 80014}

def is_throttle_error(response_json: dict) -> bool:
    return response_json.get("error", {}).get("code") in THROTTLE_CODES
```

Wrap the fetcher with a **bounded** retry-on-throttle: honour the wait the usage headers ask for (`estimated_time_to_regain_access`), cap synchronous sleeps when called from an interactive (Streamlit) context, and retry at most once. **Do not** retry on non-throttle errors — those usually indicate permission or schema issues. Never render exception text containing the request URL in the UI.

### 3.4 What the local AI must NOT do

- **No web scraping of Facebook.** Against ToS, brittle, and the pipeline will fail under load.
- **No personal-account token usage for the production pipeline** — get the user to create a Business Manager → System User → permanent token.
- **No keyword search across all of Facebook** — Graph API search is heavily restricted post-2018. Target specific Page IDs from the watchlist.

---

## 4. Bellingcat OSM Search integration

The Bellingcat tool itself is web-only (Google sign-in required), but its open-source backend (`github.com/bellingcat/osm-search`, MIT) lets you call the same Overpass-style search programmatically. For app.py, the practical integration is **direct Overpass queries** — same engine, no auth requirement.

### 4.1 Overpass query helper

```python
import requests

OVERPASS = "https://overpass-api.de/api/interpreter"

def overpass_search(feature_tags: list[tuple[str, str]],
                    bbox: tuple[float, float, float, float],
                    timeout: int = 60) -> list[dict]:
    """Find OSM nodes/ways carrying any of feature_tags inside bbox.

    Proximity between feature classes is enforced by filter_by_proximity()
    afterwards, not here. Reject `"`/backslash in key/value before
    interpolating into the quoted Overpass QL.

    feature_tags: list of (key, value) tuples, e.g. [("amenity","place_of_worship"), ("railway","rail")]
    bbox: (south, west, north, east) in decimal degrees
    """
    # Build a simple Overpass QL union query
    bbox_str = f"{bbox[0]},{bbox[1]},{bbox[2]},{bbox[3]}"
    parts = []
    for key, value in feature_tags:
        parts.append(f'node["{key}"="{value}"]({bbox_str});')
        parts.append(f'way["{key}"="{value}"]({bbox_str});')
    query = f"[out:json][timeout:{timeout}];({''.join(parts)});out center;"
    r = requests.post(OVERPASS, data={"data": query}, timeout=timeout + 10)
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
```

**For the proximity constraint** (max_distance_m between features), the Bellingcat tool does post-filtering in Python. The simplest implementation:

```python
from math import radians, sin, cos, sqrt, atan2

def haversine_m(lat1, lon1, lat2, lon2):
    R = 6_371_000
    p1, p2 = radians(lat1), radians(lat2)
    dp, dl = radians(lat2 - lat1), radians(lon2 - lon1)
    a = sin(dp/2)**2 + cos(p1)*cos(p2)*sin(dl/2)**2
    return 2 * R * atan2(sqrt(a), sqrt(1 - a))

def filter_by_proximity(results_per_feature: list[list[dict]],
                        max_distance_m: int) -> list[tuple]:
    """Return tuples of (feature_0, feature_1, ...) where all are within max_distance_m of each other."""
    if not results_per_feature:
        return []
    base = results_per_feature[0]
    matches = []
    for anchor in base:
        candidates = [[anchor]]
        ok = True
        for others in results_per_feature[1:]:
            near = [
                o for o in others
                if haversine_m(anchor["lat"], anchor["lon"], o["lat"], o["lon"]) <= max_distance_m
            ]
            if not near:
                ok = False
                break
            candidates.append(near)
        if ok:
            for combo in _cartesian(candidates):
                matches.append(combo)
    return matches

def _cartesian(lists):
    if not lists:
        yield ()
        return
    for x in lists[0]:
        for rest in _cartesian(lists[1:]):
            yield (x, *rest)
```

### 4.2 Bangladesh-specific seed features

Useful presets for citizen-photo geolocation in Bangladesh — see `wiki/concepts/bengali-flood-keywords.md` for the place layer:

```python
BANGLADESH_FEATURE_PRESETS = {
    "mosque":      ("amenity", "place_of_worship"),  # filter further by religion=muslim if needed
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
```

Used as: `overpass_search([BANGLADESH_FEATURE_PRESETS["mosque"], BANGLADESH_FEATURE_PRESETS["bridge"]], bbox=(...))`.

### 4.3 Bangladesh district bounding boxes

If app.py needs district-scoped queries, ship a small lookup:

```python
BANGLADESH_DISTRICT_BBOX = {
    # (south, west, north, east) approximate envelopes
    "Sylhet":     (24.55, 91.55, 25.20, 92.50),
    "Sunamganj":  (24.55, 90.85, 25.25, 91.65),
    "Feni":       (22.85, 91.20, 23.20, 91.65),
    "Noakhali":   (22.40, 90.85, 23.10, 91.40),
    "Cumilla":    (23.10, 90.85, 23.85, 91.45),
    "Khulna":     (22.20, 88.85, 23.05, 89.85),
    "Dhaka":      (23.55, 90.20, 23.95, 90.55),
    "Chittagong": (22.10, 91.60, 22.75, 92.20),
    # Extend as needed
}
```

---

## 5. OpenStreetMap as a base layer

If app.py renders maps (Folium, ipyleaflet, MapLibre, deck.gl), add OSM as the default tile layer:

```python
import folium

m = folium.Map(
    location=[23.685, 90.356],  # Bangladesh centroid
    zoom_start=7,
    tiles="CartoDB positron",  # what the apps ship; "OpenStreetMap" also works
)
# For Bangladesh-specific overlays, layer the Geofabrik PBF extract via geopandas:
# import geopandas as gpd
# gdf = gpd.read_file("bangladesh-latest.osm.pbf", layer="lines")
```

For larger-scale analysis, point app.py at the Geofabrik Bangladesh extract (`https://download.geofabrik.de/asia/bangladesh.html`) loaded via `osmnx` or `pyrosm` — see `wiki/datasets/openstreetmap.md`.

---

## 6. Pipeline plumbing — minimum changes to existing code

Open `scripts/bangladesh_flood_signal_pipeline.py`. Its `aggregate()` function iterates over a list of source fetchers. Add Facebook there with the new helper, and gate it behind the env var:

```python
# Inside aggregate(...)
if os.getenv("META_SYSTEM_USER_TOKEN"):
    print("  -> Facebook Pages")
    for page_id in facebook_page_ids_from_watchlist():
        signals += fetch_page_posts(page_id, since_ts, until_ts,
                                    limit=cfg["max_per_source"])
```

Where `facebook_page_ids_from_watchlist()` reads the same `flood_channels_watchlist.csv` but filters `category in {"news_page", "agency_page"}` and returns numeric Page IDs. Rows carrying only a vanity handle are resolved via `GET /{handle}?fields=id` at call time (official API, no scraping); cache the resolved ID into the CSV's `page_id` column so the lookup happens once. Skipped/unresolvable rows must be reported, never silently dropped.

---

## 7. Configuration table for app.py

Add to the top of app.py (or `.env`):

| Var | Required | Purpose |
|---|---|---|
| `EE_SERVICE_ACCOUNT` | yes | Earth Engine auth for SAR pipeline |
| `EE_KEY_PATH` | yes | Path to GEE service-account key JSON |
| `META_SYSTEM_USER_TOKEN` | optional | Enables Facebook Pages fetcher |
| `META_APP_ID` | optional | Required for token debug/refresh |
| `META_APP_SECRET` | optional | Required for app-secret-proof on tokens |
| `TELEGRAM_API_ID` | optional | Enables Telethon real-time fetcher |
| `TELEGRAM_API_HASH` | optional | Pair with TELEGRAM_API_ID |
| `BLUESKY_HANDLE` | optional | If using authenticated Bluesky read |
| `BLUESKY_APP_PASSWORD` | optional | App password, not main password |
| `WATCHLIST_PATH` | optional | Default: `scripts/flood_channels_watchlist.csv` |
| `OUTPUT_DIR` | optional | Default: `./outputs` |

Provide a clear startup message listing **which fetchers are enabled** based on which env vars are set.

---

## 8. Verification checklist

Before declaring the integration done, the local AI should run these checks:

```bash
# 1. Bengali keyword module imports cleanly
python -c "from flood_keywords_bn import ALL, telegago_seeds; print(len(ALL))"

# 2. Watchlist loader works even with empty CSV
python -c "from flood_channels_watchlist import load_watchlist; print(load_watchlist())"

# 3. Overpass helper returns sensible Bangladesh data
python -c "from app_helpers import overpass_search; print(len(overpass_search([('amenity','place_of_worship')], (23.6,90.3,23.9,90.5))))"

# 4. Facebook fetcher gracefully skips when token absent
python -c "import os; os.environ.pop('META_SYSTEM_USER_TOKEN', None); from app_helpers import fetch_page_posts; print(fetch_page_posts('me', 0, 9999999999))"

# 5. is_flood_relevant catches Bangla content
python -c "from app_helpers import is_flood_relevant; assert is_flood_relevant('বন্যা সিলেট 2024'); print('ok')"

# 6. The full app.py starts without errors
python app.py --dry-run    # add this flag if it doesn't exist
```

All six should pass. If any fail, debug before merging.

---

## 9. What's NOT in this guide

Deliberately deferred — file follow-ups if you need them:

- **WhatsApp Business API** — end-to-end encrypted; no public group content access. Not viable for citizen-flood OSINT.
- **TikTok Research API** — restricted-application-only; pursue only if the user has institutional access.
- **YouTube Data API** — ~~deferred~~ **since implemented**: `fetch_youtube()` in `bangladesh_flood_signal_pipeline.py` (open sweep + watchlist channel sweeps, gated on `YOUTUBE_API_KEY`).
- **Discord** — low signal for Bangladesh citizen content per `wiki/tools/awesome-osint.md` discussion; only worth it for HOT OSM crisis-mapping coordination.
- **Telegram backfill** — ~~deferred~~ **since implemented**: `fetch_telegram()` (Telethon, watchlist-driven, needs the one-time `--telegram-login` session).
- **Streaming-mode rewrite** — ~~deferred~~ **since implemented** as `bangladesh_flood_signal_stream.py`; its `stream_signals.jsonl` output is merged with batch output by the dashboards.

---

## 10. Commit message template

When committing the integration:

```
app.py: integrate FB Graph API + OSM Search + bn keywords

- Import flood_keywords_bn for bilingual keyword filtering
- Add fetch_page_posts() using Meta Graph API with x-app-usage / 
  x-business-use-case-usage back-off
- Add overpass_search() helper for OSM feature-combination geolocation
- Wire flood_channels_watchlist.csv as the channel registry
- Document env vars; gate fetchers on token presence

Refs: wiki/tools/facebook-graph-api.md
      wiki/sources/facebook-graph-api-rate-limits.md
      wiki/tools/bellingcat-osm-search.md
      wiki/datasets/openstreetmap.md
      wiki/concepts/bengali-flood-keywords.md
```

---

## 11. If you get stuck

Three escalation paths in order of cheapness:

1. **Re-read the wiki page that documents the failing area.** Each tool page has a Caveats section calling out the most common failure modes.
2. **Check `log.md`** for the ingest entry of the relevant tool — it carries the operational notes from when the page was filed.
3. **Stop and ask the user.** Do not invent rate limits, channel handles, API behaviour, or OSM tag conventions. The wiki documents what is currently known; if something isn't in the wiki, it's an unknown to surface, not a guess to make.

End of guide.
