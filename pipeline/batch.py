"""Batch driver: iterate a flood-events GeoPackage and run skills per event.

For each event row we derive (event_id, centroid, bbox, start, end) from the
geometry + date columns, then fan out to the requested skills:

  - omflood : skills/open-meteo-flood-fetch  -> floods_hydrology
  - omhist  : skills/open-meteo-historical-fetch -> floods_weather
  - doc     : pipeline.sources.gdelt.search_doc (+ optional DMRetriever rerank)
              -> floods_gdelt_doc
  - youtube : pipeline.sources.youtube.search_youtube
              -> floods_youtube  (requires $TRANSCRIPT_API_KEY)
  - twitter : pipeline.sources.twitter.search_twitter (Apify, pay-per-result)
              -> floods_twitter  (requires $APIFY_TOKEN or `apify login`)
  - fbgroups: pipeline.sources.facebook_groups.fetch_group_posts (Apify)
              -> floods_fbgroups (needs --fb-groups URLs; recent events only)

Results land back in the same GeoPackage as aspatial tables joined on event_id.

Usage (PowerShell):

  py -m pipeline.batch `
    --gpkg "C:\\Users\\sinan\\Documents\\Bangladesh_Floods.gpkg" `
    --skills omflood,omhist,doc `
    --limit 3 `
    --rerank
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

import geopandas as gpd
import pandas as pd
import pyogrio
from shapely.geometry.base import BaseGeometry

from shapely.geometry import box

from . import keywords
from .pipeline import SearchRequest, run_search
from .sources.gdelt_bq import query_events as bq_query_events
from .sources.gdelt_bq import query_gkg as bq_query_gkg
from .sources.gdelt_csv import query_events_csv
from .sources.osm import (
    BANGLADESH_FEATURE_PRESETS,
    presets_to_tags,
    search_overpass,
)
from .sources.facebook_groups import fetch_group_posts
from .sources.twitter import search_twitter
from .sources.youtube import search_youtube

SKILL_DIR = Path(__file__).resolve().parent.parent / "skills"
SKILL_PATHS = {
    "omflood": SKILL_DIR / "open-meteo-flood-fetch" / "scripts" / "open_meteo_flood_fetch.py",
    "omhist": SKILL_DIR / "open-meteo-historical-fetch" / "scripts" / "open_meteo_historical_fetch.py",
}

EVENT_ID_CANDIDATES = ("fid",)  # only `fid` is per-row unique in this gpkg
                                # (id has 463 unique; uuid 39891; rows 111120)


@dataclass
class Event:
    event_id: str
    centroid_lat: float
    centroid_lon: float
    minx: float
    miny: float
    maxx: float
    maxy: float
    start: datetime
    end: datetime
    name: str

    @property
    def loc_arg(self) -> str:
        return f"{self.centroid_lat:.6f},{self.centroid_lon:.6f}"


def _parse_date(value: Any) -> Optional[datetime]:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    ts = pd.to_datetime(value, errors="coerce", utc=True)
    if pd.isna(ts):
        return None
    return ts.to_pydatetime()


def _event_id(row: pd.Series) -> str:
    for col in EVENT_ID_CANDIDATES:
        if col in row.index:
            v = row[col]
            if v is not None and not (isinstance(v, float) and pd.isna(v)):
                return str(v)
    return f"row_{int(row.name)}"


def _event_name(row: pd.Series) -> str:
    # For Bangladesh: NAME_3 is the modern district (e.g. "Feni", "Sylhet") —
    # the form most likely to appear in news. NAME_2 maps to older divisional
    # boundaries; NAME_4 is the upazila, too narrow.
    for col in ("NAME_3", "NAME_2", "NAME_4", "VARNAME_4", "NAME_1"):
        if col in row.index:
            v = row[col]
            if isinstance(v, str) and v.strip():
                return v.strip()
    return ""


def load_events(gpkg: Path, layer: Optional[str]) -> tuple[gpd.GeoDataFrame, str]:
    if layer is None:
        layers = pyogrio.list_layers(gpkg)
        if len(layers) == 0:
            raise SystemExit(f"No layers found in {gpkg}")
        layer = layers[0][0]
        print(f"[info] auto-selected layer: {layer}", file=sys.stderr)
    gdf = pyogrio.read_dataframe(gpkg, layer=layer, fid_as_index=True).reset_index()
    if "fid" not in gdf.columns and "index" in gdf.columns:
        gdf = gdf.rename(columns={"index": "fid"})
    if gdf.crs is None:
        print("[warn] layer has no CRS; assuming EPSG:4326", file=sys.stderr)
        gdf.set_crs(4326, inplace=True)
    elif gdf.crs.to_epsg() != 4326:
        gdf = gdf.to_crs(4326)
    return gdf, layer


def events_from_gdf(gdf: gpd.GeoDataFrame, limit: Optional[int]) -> list[Event]:
    events: list[Event] = []
    iterator: Iterable[tuple[int, pd.Series]] = gdf.iterrows()
    for i, row in iterator:
        if limit is not None and len(events) >= limit:
            break
        geom: BaseGeometry = row.geometry
        if geom is None or geom.is_empty:
            print(f"[skip] row {i}: empty geometry", file=sys.stderr)
            continue
        start = _parse_date(row.get("start_date"))
        end = _parse_date(row.get("end_date"))
        if start is None or end is None:
            print(f"[skip] row {i}: unparseable date(s)", file=sys.stderr)
            continue
        if end < start:
            start, end = end, start
        # gpkg stores YYYY-MM-DD only; treat end_date as inclusive end-of-day
        # so a same-day event still gives GDELT DOC a non-zero window.
        end = end.replace(hour=23, minute=59, second=59)
        cen = geom.centroid
        minx, miny, maxx, maxy = geom.bounds
        events.append(
            Event(
                event_id=_event_id(row),
                centroid_lat=float(cen.y),
                centroid_lon=float(cen.x),
                minx=float(minx),
                miny=float(miny),
                maxx=float(maxx),
                maxy=float(maxy),
                start=start,
                end=end,
                name=_event_name(row),
            )
        )
    return events


def _run_skill(args: list[str], timeout: int = 180) -> dict[str, Any]:
    """Invoke a skill CLI; return parsed JSON from stdout."""
    proc = subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    if not proc.stdout.strip():
        raise RuntimeError(
            f"skill produced no stdout (exit={proc.returncode}): {proc.stderr[-500:]}"
        )
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as e:
        raise RuntimeError(
            f"skill stdout not JSON (exit={proc.returncode}): {e}; head={proc.stdout[:200]!r}"
        ) from e
    if proc.returncode != 0:
        issues = payload.get("validation_summary", {}).get("total_issue_count")
        print(
            f"[warn] skill exit={proc.returncode} issues={issues}",
            file=sys.stderr,
        )
    return payload


def fetch_omflood(event: Event) -> pd.DataFrame:
    script = SKILL_PATHS["omflood"]
    args = [
        sys.executable, str(script), "fetch",
        "--location", event.loc_arg,
        "--start-date", event.start.date().isoformat(),
        "--end-date", event.end.date().isoformat(),
        "--daily-var", "river_discharge",
        "--cell-selection", "nearest",
        "--timezone", "GMT",
        "--no-fail-on-validation-error",
    ]
    payload = _run_skill(args)
    rows: list[dict[str, Any]] = []
    for rec in payload.get("records", []):
        daily = rec.get("daily") or {}
        times = daily.get("time") or []
        values = daily.get("river_discharge") or []
        lat = rec.get("latitude")
        lon = rec.get("longitude")
        for t, v in zip(times, values):
            rows.append(
                {
                    "event_id": event.event_id,
                    "date": t,
                    "river_discharge": v,
                    "latitude": lat,
                    "longitude": lon,
                }
            )
    return pd.DataFrame(rows)


def fetch_omhist(event: Event) -> pd.DataFrame:
    script = SKILL_PATHS["omhist"]
    # ERA5 archive lags by ~5 days; clamp end_date if event is very recent.
    today = datetime.now(timezone.utc).date()
    end = event.end.date()
    if (today - end).days < 6:
        from datetime import timedelta
        end = today - timedelta(days=6)
        if end < event.start.date():
            return pd.DataFrame()
    args = [
        sys.executable, str(script), "fetch",
        "--location", event.loc_arg,
        "--start-date", event.start.date().isoformat(),
        "--end-date", end.isoformat(),
        "--daily-var", "precipitation_sum",
        "--daily-var", "et0_fao_evapotranspiration",
        "--timezone", "GMT",
        "--no-fail-on-validation-error",
    ]
    payload = _run_skill(args)
    rows: list[dict[str, Any]] = []
    for rec in payload.get("records", []):
        daily = rec.get("daily") or {}
        times = daily.get("time") or []
        precip = daily.get("precipitation_sum") or []
        et0 = daily.get("et0_fao_evapotranspiration") or []
        lat = rec.get("latitude")
        lon = rec.get("longitude")
        for i, t in enumerate(times):
            rows.append(
                {
                    "event_id": event.event_id,
                    "date": t,
                    "precipitation_sum": precip[i] if i < len(precip) else None,
                    "et0_fao_evapotranspiration": et0[i] if i < len(et0) else None,
                    "latitude": lat,
                    "longitude": lon,
                }
            )
    return pd.DataFrame(rows)


GDELT_DOC_MIN_DATE = datetime(2015, 2, 18, tzinfo=timezone.utc)


def fetch_doc(
    event: Event,
    *,
    base_query: str,
    sourcecountry: Optional[str],
    theme: Optional[str],
    max_records: int,
    ranker,
    top_k: Optional[int],
    bilingual: bool = True,
) -> pd.DataFrame:
    if event.end < GDELT_DOC_MIN_DATE:
        # GDELT DOC 2.0 archive begins 2015-02-18; pre-2015 events return
        # "Invalid query start date." Skip cleanly.
        print(f"[skip] doc: event ends before GDELT DOC coverage", file=sys.stderr)
        return pd.DataFrame()
    start = max(event.start, GDELT_DOC_MIN_DATE)
    # Build a query that pulls in the local place name when available so the
    # reranker has something specific to score against. When bilingual, the
    # flood term and place are expanded into English+Bangla OR-groups so
    # Bangla-only coverage isn't missed (see pipeline/keywords.py).
    if bilingual:
        query = keywords.gdelt_bilingual_query(base_query, event.name or None)
    else:
        parts = [base_query.strip()]
        if event.name:
            parts.append(event.name)
        query = " ".join(p for p in parts if p)
    req = SearchRequest(
        query=query,
        start=start,
        end=event.end,
        sourcecountry=sourcecountry,
        theme=theme,
        max_records=max_records,
    )
    results = run_search(req, ranker=ranker, top_k=top_k if ranker else None)
    return pd.DataFrame(
        [
            {
                "event_id": event.event_id,
                "score": r.score,
                "published_at": r.published_at.isoformat() if r.published_at else None,
                "title": r.title,
                "url": r.url,
                "domain": r.domain,
                "country": r.country,
                "language": r.language,
            }
            for r in results
        ]
    )


def _bbox_radius_km(minx: float, miny: float, maxx: float, maxy: float) -> float:
    """Half the bbox diagonal in km, used as YouTube locationRadius."""
    import math
    lat_mean = (miny + maxy) / 2
    # 1° lat ≈ 111 km; 1° lon scales by cos(lat).
    dy_km = (maxy - miny) * 111.0
    dx_km = (maxx - minx) * 111.0 * math.cos(math.radians(lat_mean))
    return max(1.0, math.hypot(dx_km, dy_km) / 2)


def fetch_youtube(
    event: Event,
    *,
    base_query: str,
    limit: int,
    use_geo: bool,
    region_code: Optional[str],
    bilingual: bool = True,
) -> pd.DataFrame:
    if bilingual:
        query = keywords.youtube_bilingual_query(base_query, event.name or None)
    else:
        parts = [base_query.strip()]
        if event.name:
            parts.append(event.name)
        query = " ".join(p for p in parts if p)
    location = (event.centroid_lat, event.centroid_lon) if use_geo else None
    radius_km = _bbox_radius_km(event.minx, event.miny, event.maxx, event.maxy) if use_geo else None
    results = search_youtube(
        query,
        published_after=event.start,
        published_before=event.end,
        location=location,
        location_radius_km=radius_km,
        region_code=region_code,
        limit=limit,
    )
    rows: list[dict[str, Any]] = []
    for i, r in enumerate(results):
        raw = r.raw or {}
        rows.append(
            {
                "event_id": event.event_id,
                "rank": i,
                "video_id": raw.get("videoId"),
                "title": r.title,
                "url": r.url,
                "channel_title": raw.get("channelTitle"),
                "channel_id": raw.get("channelId"),
                "published_at": r.published_at.isoformat() if r.published_at else None,
                "live_broadcast": raw.get("liveBroadcastContent"),
                "query": query,
                "geo_filter_km": f"{radius_km:.1f}" if radius_km else None,
            }
        )
    return pd.DataFrame(rows)


def fetch_twitter(
    event: Event,
    *,
    base_query: str,
    limit: int,
    bilingual: bool = True,
) -> pd.DataFrame:
    """X/Twitter posts inside the event window, via Apify (pay-per-result).

    Twitter advanced search shares GDELT DOC's space=AND / ``(a OR b)`` syntax,
    so the same bilingual query builder is reused. since:/until: bounds come
    from the event window."""
    if bilingual:
        query = keywords.gdelt_bilingual_query(base_query, event.name or None)
    else:
        parts = [base_query.strip()]
        if event.name:
            parts.append(event.name)
        query = " ".join(p for p in parts if p)
    results = search_twitter(query, since=event.start, until=event.end, limit=limit)
    rows: list[dict[str, Any]] = []
    for i, r in enumerate(results):
        raw = r.raw or {}
        rows.append(
            {
                "event_id": event.event_id,
                "rank": i,
                "text": r.snippet,
                "url": r.url,
                "author": raw.get("author"),
                "published_at": r.published_at.isoformat() if r.published_at else None,
                "like_count": raw.get("likeCount"),
                "retweet_count": raw.get("retweetCount"),
                "language": r.language,
                "query": query,
            }
        )
    return pd.DataFrame(rows)


# One group scrape per run, shared across events: the groups actor walks each
# feed newest-first with no server-side date filter, so per-event scraping
# would pay for the identical feed once per event.
_FBGROUP_CACHE: dict[tuple, list] = {}


def fetch_fbgroups(
    event: Event,
    *,
    group_urls: list[str],
    limit_per_group: int,
    relevant_only: bool = True,
) -> pd.DataFrame:
    """Facebook public-group posts window-filtered to the event, via Apify.

    Only useful for recent/live events — the feed walk reaches back
    `limit_per_group` posts, not arbitrary dates. Posts outside the event
    window are dropped client-side; `relevant_only` additionally requires
    keywords.is_flood_relevant. PII caveat: helpline posts carry phone
    numbers — redact before external sharing."""
    if not group_urls:
        return pd.DataFrame()
    key = (tuple(group_urls), limit_per_group)
    if key not in _FBGROUP_CACHE:
        _FBGROUP_CACHE[key] = fetch_group_posts(
            group_urls, limit_per_group=limit_per_group
        )
    start_naive = event.start.replace(tzinfo=None)
    end_naive = event.end.replace(tzinfo=None)
    rows: list[dict[str, Any]] = []
    for r in _FBGROUP_CACHE[key]:
        if r.published_at and not (start_naive <= r.published_at <= end_naive):
            continue
        if relevant_only and not keywords.is_flood_relevant(r.snippet):
            continue
        raw = r.raw or {}
        rows.append(
            {
                "event_id": event.event_id,
                "text": r.snippet,
                "url": r.url,
                "group_url": raw.get("groupUrl"),
                "group_title": raw.get("groupTitle"),
                "author": raw.get("authorName"),
                "published_at": r.published_at.isoformat() if r.published_at else None,
                "likes_count": raw.get("likesCount"),
                "comments_count": raw.get("commentsCount"),
            }
        )
    return pd.DataFrame(rows)


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    import math
    R = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def fetch_osm(
    event: Event,
    *,
    features: list[str],
    max_per_feature: int,
    buffer_km: float = 0.0,
    refresh: bool = False,
) -> pd.DataFrame:
    """OSM landmarks inside the event bbox, as geolocation reference candidates.

    Returns at most `max_per_feature` rows per requested feature class, ordered
    by distance from the event centroid (closest first). Overpass responses
    are disk-cached by bbox+features (see pipeline.sources.osm) — events in
    the same upazila reuse the cache; `refresh` forces a refetch."""
    feature_tags = presets_to_tags(features)
    if not feature_tags:
        return pd.DataFrame()
    # Overpass bbox is (south, west, north, east); optionally dilate by buffer.
    pad = (buffer_km / 111.0) if buffer_km and buffer_km > 0 else 0.0
    bbox = (event.miny - pad, event.minx - pad, event.maxy + pad, event.maxx + pad)
    results = search_overpass(feature_tags, bbox, refresh=refresh)

    rows: list[dict[str, Any]] = []
    for r in results:
        raw = r.raw or {}
        rows.append({
            "event_id": event.event_id,
            "feature": raw.get("feature"),
            "osm_type": raw.get("osm_type"),
            "osm_id": raw.get("osm_id"),
            "name": raw.get("name") or None,
            "name_en": raw.get("name_en"),
            "name_bn": raw.get("name_bn"),
            "lat": r.lat,
            "lon": r.lon,
            "dist_km": round(
                _haversine_km(event.centroid_lat, event.centroid_lon, r.lat, r.lon), 2
            ) if r.lat is not None and r.lon is not None else None,
            "url": r.url,
            "tags": json.dumps(raw.get("tags", {}), ensure_ascii=False),
        })
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)
    # Keep the closest `max_per_feature` per feature class.
    df = df.sort_values(["feature", "dist_km"], na_position="last")
    if max_per_feature and max_per_feature > 0:
        df = df.groupby("feature", group_keys=False).head(max_per_feature)
    return df.reset_index(drop=True)


def fetch_gkg(
    event: Event, *, project: Optional[str], limit: Optional[int],
    buffer_km: float = 0.0, themes: Optional[list[str]] = None,
) -> pd.DataFrame:
    """GKG mentions whose V2Locations intersect the event polygon, via BigQuery."""
    polygon = _buffered_polygon(event, buffer_km)
    df = bq_query_gkg(
        polygon=polygon, start=event.start, end=event.end,
        project=project, limit=limit, themes=themes,
    )
    if df.empty:
        return df
    df.insert(0, "event_id", event.event_id)
    return df


def _buffered_polygon(event: Event, buffer_km: float):
    """Build the event bbox, optionally dilated by `buffer_km`. For Bangladesh
    we approximate 1° ≈ 111 km — fine for buffer fuzz at single-country scale."""
    poly = box(event.minx, event.miny, event.maxx, event.maxy)
    if buffer_km and buffer_km > 0:
        poly = poly.buffer(buffer_km / 111.0)
    return poly


def fetch_events(
    event: Event,
    *,
    project: Optional[str],
    event_root_codes: Optional[list[str]],
    limit: Optional[int],
    csv_path: Optional[Path] = None,
    buffer_km: float = 0.0,
) -> pd.DataFrame:
    """CAMEO events whose ActionGeo intersects the event polygon.

    Default path = local CSV when csv_path is set; otherwise BigQuery."""
    polygon = _buffered_polygon(event, buffer_km)
    if csv_path:
        df = query_events_csv(
            polygon=polygon, start=event.start, end=event.end,
            csv_path=csv_path, event_root_codes=event_root_codes, limit=limit,
        )
    else:
        df = bq_query_events(
            polygon=polygon, start=event.start, end=event.end,
            project=project, event_root_codes=event_root_codes, limit=limit,
        )
    if df.empty:
        return df
    df.insert(0, "event_id", event.event_id)
    return df


def _register_aspatial(conn: sqlite3.Connection, table: str) -> None:
    """Add a row to gpkg_contents so QGIS lists the table."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    conn.execute(
        "INSERT OR REPLACE INTO gpkg_contents "
        "(table_name, data_type, identifier, description, last_change, "
        " min_x, min_y, max_x, max_y, srs_id) "
        "VALUES (?, 'attributes', ?, '', ?, NULL, NULL, NULL, NULL, NULL)",
        (table, table, now),
    )


def write_table(
    conn: sqlite3.Connection,
    table: str,
    df: pd.DataFrame,
    *,
    truncate: bool,
) -> None:
    if df.empty:
        print(f"[info] {table}: no rows to write", file=sys.stderr)
        return
    if truncate:
        conn.execute(f'DROP TABLE IF EXISTS "{table}"')
        conn.execute("DELETE FROM gpkg_contents WHERE table_name = ?", (table,))
    df.to_sql(table, conn, if_exists="append", index=False)
    _register_aspatial(conn, table)
    conn.commit()
    print(f"[ok] {table}: wrote {len(df)} rows", file=sys.stderr)


# Event metadata columns to merge into joined CSV exports (geometry dropped).
_EVENT_META_COLS = (
    "fid", "start_date", "end_date", "area_km2",
    "NAME_1", "NAME_2", "NAME_3", "NAME_4",
)


def export_joined_csv(
    out_dir: Path,
    table: str,
    df: pd.DataFrame,
    gdf: "gpd.GeoDataFrame",
    cache_suffix: Optional[str] = None,
) -> Optional[Path]:
    """Write `df` joined to event metadata (excluding geometry) as a CSV.
    If `cache_suffix` is set the filename becomes joined_<table>_<suffix>.csv,
    creating a stable per-period snapshot the UI can reload without rerunning."""
    if df.empty:
        return None
    out_dir.mkdir(parents=True, exist_ok=True)
    cols = [c for c in _EVENT_META_COLS if c in gdf.columns]
    meta = pd.DataFrame(gdf[cols].copy())
    meta["event_id"] = meta["fid"].astype(str)
    meta = meta.drop(columns=["fid"])
    joined = df.merge(meta, on="event_id", how="left", suffixes=("", "_event"))
    name = f"joined_{table}_{cache_suffix}.csv" if cache_suffix else f"joined_{table}.csv"
    out_path = out_dir / name
    joined.to_csv(out_path, index=False, encoding="utf-8")
    print(f"[ok] {table}: joined CSV → {out_path} ({len(joined)} rows)",
          file=sys.stderr)
    return out_path


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--gpkg", required=True, type=Path, help="Path to the events .gpkg")
    ap.add_argument("--layer", default=None, help="Layer name (default: first layer)")
    ap.add_argument(
        "--skills",
        default="omflood,omhist,doc",
        help="Comma-separated subset of: omflood, omhist, doc, youtube, "
             "twitter, fbgroups, gkg, events, osm",
    )
    ap.add_argument("--limit", type=int, default=None, help="Only process first N events")
    ap.add_argument("--min-date", default=None, help="Skip events ending before this date (YYYY-MM-DD)")
    ap.add_argument("--max-date", default=None, help="Skip events starting after this date (YYYY-MM-DD)")
    ap.add_argument("--event-id", action="append", default=[],
                    help="Process only this event id (repeatable); other filters still apply")
    ap.add_argument("--event-ids-file", default=None, type=Path,
                    help="File with one event id per line; merged with --event-id")
    ap.add_argument("--truncate", action="store_true", help="Drop existing output tables first")
    ap.add_argument("--query", default="flood", help="GDELT DOC base query")
    ap.add_argument("--sourcecountry", default=None,
                    help="GDELT sourcecountry FIPS code; default off — filters by "
                         "publisher country which excludes international coverage")
    ap.add_argument("--theme", default=None,
                    help="GDELT GKG theme filter, e.g. FLOOD; default off because "
                         "GKG only tags a subset of articles")
    ap.add_argument("--max-records", type=int, default=75, help="GDELT DOC maxrecords per event")
    ap.add_argument("--rerank", action="store_true", help="Use DMRetriever rerank for DOC results")
    ap.add_argument("--rerank-model", default="DMIR01/DMRetriever-33M")
    ap.add_argument("--top-k", type=int, default=25)
    ap.add_argument("--skill-timeout", type=int, default=180)
    ap.add_argument("--doc-throttle", type=float, default=6.0,
                    help="Seconds to sleep between GDELT DOC calls "
                         "(free tier enforces ~1 req per 5s; 6s gives margin)")
    ap.add_argument("--youtube-query", default="flood",
                    help="YouTube base query; event name is appended")
    ap.add_argument("--youtube-limit", type=int, default=25,
                    help="Results per event (1-50). Each search.list call costs "
                         "100 quota units; free tier = 10000/day.")
    ap.add_argument("--youtube-no-geo", action="store_true",
                    help="Disable location/radius filter (default ON, requires "
                         "geotagged videos which are rare).")
    ap.add_argument("--youtube-region", default=None,
                    help="ISO 3166-1 alpha-2 region code (e.g. BD) — viewer "
                         "region, not video origin.")
    ap.add_argument("--twitter-query", default="flood",
                    help="Twitter base query; expanded bilingually with the "
                         "event place (Twitter shares GDELT's OR-group syntax).")
    ap.add_argument("--twitter-limit", type=int, default=25,
                    help="Tweets per event. Pay-per-result (~$0.18/1k via "
                         "Apify) — keep deliberate.")
    ap.add_argument("--fb-groups", default=None,
                    help="Comma-separated public Facebook group URLs for the "
                         "fbgroups skill. Scraped once per run, window-filtered "
                         "per event (recent events only — no server-side date "
                         "filter).")
    ap.add_argument("--fb-groups-limit", type=int, default=50,
                    help="Posts fetched per group per run (newest-first).")
    ap.add_argument("--gcp-project", default=None,
                    help="GCP project for BQ billing; falls back to $GCP_PROJECT_ID.")
    ap.add_argument("--gkg-limit", type=int, default=500,
                    help="Max GKG mention-rows per event (BQ LIMIT).")
    ap.add_argument("--gkg-themes", default="NATURAL_DISASTER_FLOOD,DISASTER_FLOODING,NATURAL_DISASTER,MONSOON,INUNDATION,CYCLONE",
                    help="Comma-separated GKG V2Themes substrings (any-of). "
                         "Pass '' to disable theme filtering.")
    ap.add_argument("--events-limit", type=int, default=500,
                    help="Max CAMEO events per event-window (BQ LIMIT).")
    ap.add_argument("--events-root-codes", default=None,
                    help="Comma-separated EventRootCodes to keep "
                         "(e.g. 14,15). Default: no CAMEO filter — natural "
                         "disasters aren't a single root code.")
    ap.add_argument("--events-csv", default=None, type=Path,
                    help="Local CSV export of gdelt-bq.gdeltv2.events. When set, "
                         "events skill reads from this file instead of BigQuery. "
                         "Required columns include ActionGeo_Lat / ActionGeo_Long.")
    ap.add_argument("--buffer-km", type=float, default=0.0,
                    help="Dilate event polygons by this many km before geo "
                         "filtering. Useful when polygons are sub-km upazilas "
                         "but GDELT geocodes to city centroids (try 10-25 km).")
    ap.add_argument("--export-csv-dir", default=None, type=Path,
                    help="Directory to write joined CSV (per skill). Each file "
                         "contains the skill's rows merged with event metadata "
                         "(NAME_1..4, dates, area). Skipped when unset.")
    ap.add_argument("--cache-suffix", default=None,
                    help="Suffix for joined CSV filenames (e.g. monsoon_2024). "
                         "Creates a stable snapshot the UI can reload without "
                         "rerunning the batch.")
    ap.add_argument("--bilingual", action=argparse.BooleanOptionalAction, default=True,
                    help="Expand DOC + YouTube queries with Bangla flood/place "
                         "terms (default on). Use --no-bilingual for English only.")
    ap.add_argument("--osm-features", default="mosque,bridge,river,school,hospital,embankment",
                    help="Comma-separated OSM landmark presets for the `osm` "
                         "skill. Options: " + ", ".join(sorted(BANGLADESH_FEATURE_PRESETS)))
    ap.add_argument("--osm-limit", type=int, default=50,
                    help="Max OSM landmarks per feature class per event "
                         "(closest to centroid kept).")
    ap.add_argument("--osm-refresh", action="store_true",
                    help="Bypass the osm_cache/ disk cache and refetch from "
                         "Overpass (cache TTL is $OSM_CACHE_TTL_DAYS, "
                         "default 30 days).")
    args = ap.parse_args(argv)

    requested = [s.strip() for s in args.skills.split(",") if s.strip()]
    unknown = [s for s in requested
               if s not in {"omflood", "omhist", "doc", "youtube", "twitter",
                            "fbgroups", "gkg", "events", "osm"}]
    if unknown:
        raise SystemExit(f"Unknown skills: {unknown}")

    if not args.gpkg.exists():
        raise SystemExit(f"gpkg not found: {args.gpkg}")

    gdf, layer = load_events(args.gpkg, args.layer)
    event_ids = list(args.event_id)
    if args.event_ids_file:
        event_ids.extend(
            line.strip() for line in args.event_ids_file.read_text().splitlines()
            if line.strip()
        )
    if event_ids:
        id_col = next((c for c in EVENT_ID_CANDIDATES if c in gdf.columns), None)
        if id_col is None:
            raise SystemExit(f"No id column found among {EVENT_ID_CANDIDATES}")
        gdf = gdf[gdf[id_col].astype(str).isin(event_ids)].reset_index(drop=True)
        print(f"[info] {len(gdf)} events after id filter", file=sys.stderr)
    if args.min_date or args.max_date:
        ends = pd.to_datetime(gdf["end_date"], errors="coerce", utc=True)
        starts = pd.to_datetime(gdf["start_date"], errors="coerce", utc=True)
        mask = pd.Series(True, index=gdf.index)
        if args.min_date:
            mask &= ends >= pd.Timestamp(args.min_date, tz="UTC")
        if args.max_date:
            mask &= starts <= pd.Timestamp(args.max_date, tz="UTC")
        gdf = gdf[mask].reset_index(drop=True)
        print(f"[info] {len(gdf)} events after date filter", file=sys.stderr)
    events = events_from_gdf(gdf, args.limit)
    print(f"[info] processing {len(events)} event(s) from layer {layer!r}", file=sys.stderr)
    if not events:
        return 0

    ranker = None
    if "doc" in requested and args.rerank:
        print(f"[info] loading reranker {args.rerank_model}", file=sys.stderr)
        from .ranker import DMRetrieverRanker
        ranker = DMRetrieverRanker(model_id=args.rerank_model)

    omflood_rows: list[pd.DataFrame] = []
    omhist_rows: list[pd.DataFrame] = []
    doc_rows: list[pd.DataFrame] = []
    youtube_rows: list[pd.DataFrame] = []
    twitter_rows: list[pd.DataFrame] = []
    fbgroups_rows: list[pd.DataFrame] = []
    gkg_rows: list[pd.DataFrame] = []
    events_rows: list[pd.DataFrame] = []
    osm_rows: list[pd.DataFrame] = []
    meta_rows: list[dict[str, Any]] = []
    osm_features = [f.strip() for f in args.osm_features.split(",") if f.strip()]
    fb_group_urls = (
        [u.strip() for u in args.fb_groups.split(",") if u.strip()]
        if args.fb_groups else []
    )
    if "fbgroups" in requested and not fb_group_urls:
        raise SystemExit("fbgroups skill requires --fb-groups <url,url,...>")
    event_root_codes = (
        [c.strip() for c in args.events_root_codes.split(",") if c.strip()]
        if args.events_root_codes else None
    )

    handlers = {
        "omflood": (omflood_rows, lambda e: fetch_omflood(e)),
        "omhist": (omhist_rows, lambda e: fetch_omhist(e)),
        "doc": (doc_rows, lambda e: fetch_doc(
            e,
            base_query=args.query,
            sourcecountry=args.sourcecountry or None,
            theme=args.theme or None,
            max_records=args.max_records,
            ranker=ranker,
            top_k=args.top_k,
            bilingual=args.bilingual,
        )),
        "youtube": (youtube_rows, lambda e: fetch_youtube(
            e,
            base_query=args.youtube_query,
            limit=args.youtube_limit,
            use_geo=not args.youtube_no_geo,
            region_code=args.youtube_region,
            bilingual=args.bilingual,
        )),
        "twitter": (twitter_rows, lambda e: fetch_twitter(
            e,
            base_query=args.twitter_query,
            limit=args.twitter_limit,
            bilingual=args.bilingual,
        )),
        "fbgroups": (fbgroups_rows, lambda e: fetch_fbgroups(
            e,
            group_urls=fb_group_urls,
            limit_per_group=args.fb_groups_limit,
        )),
        "osm": (osm_rows, lambda e: fetch_osm(
            e,
            features=osm_features,
            max_per_feature=args.osm_limit,
            buffer_km=args.buffer_km,
            refresh=args.osm_refresh,
        )),
        "gkg": (gkg_rows, lambda e: fetch_gkg(
            e, project=args.gcp_project, limit=args.gkg_limit,
            buffer_km=args.buffer_km,
            themes=[t.strip() for t in args.gkg_themes.split(",") if t.strip()] or None,
        )),
        "events": (events_rows, lambda e: fetch_events(
            e, project=args.gcp_project,
            event_root_codes=event_root_codes, limit=args.events_limit,
            csv_path=args.events_csv, buffer_km=args.buffer_km,
        )),
    }

    last_doc_call = 0.0
    total = len(events)
    print(f"[progress 0/{total}]", file=sys.stderr, flush=True)
    for i, ev in enumerate(events, start=1):
        print(
            f"[event] id={ev.event_id} name={ev.name!r} "
            f"centroid=({ev.centroid_lat:.3f},{ev.centroid_lon:.3f}) "
            f"window={ev.start.date()}..{ev.end.date()}",
            file=sys.stderr,
        )
        print(f"[progress {i}/{total}]", file=sys.stderr, flush=True)
        for skill in requested:
            bucket, fn = handlers[skill]
            if skill == "doc" and args.doc_throttle > 0:
                gap = time.monotonic() - last_doc_call
                if gap < args.doc_throttle:
                    time.sleep(args.doc_throttle - gap)
                last_doc_call = time.monotonic()
            try:
                df = fn(ev)
                bucket.append(df)
                meta_rows.append({
                    "event_id": ev.event_id, "skill": skill, "ok": True,
                    "error": None, "rows": len(df),
                    "ran_at": datetime.now(timezone.utc).isoformat(),
                })
            except Exception as exc:
                print(f"[err] {skill} on {ev.event_id}: {exc}", file=sys.stderr)
                meta_rows.append({
                    "event_id": ev.event_id, "skill": skill, "ok": False,
                    "error": str(exc)[:500], "rows": 0,
                    "ran_at": datetime.now(timezone.utc).isoformat(),
                })

    with sqlite3.connect(args.gpkg) as conn:
        if "omflood" in requested:
            write_table(conn, "floods_hydrology",
                        pd.concat(omflood_rows, ignore_index=True) if omflood_rows else pd.DataFrame(),
                        truncate=args.truncate)
        if "omhist" in requested:
            write_table(conn, "floods_weather",
                        pd.concat(omhist_rows, ignore_index=True) if omhist_rows else pd.DataFrame(),
                        truncate=args.truncate)
        if "doc" in requested:
            write_table(conn, "floods_gdelt_doc",
                        pd.concat(doc_rows, ignore_index=True) if doc_rows else pd.DataFrame(),
                        truncate=args.truncate)
        if "youtube" in requested:
            write_table(conn, "floods_youtube",
                        pd.concat(youtube_rows, ignore_index=True) if youtube_rows else pd.DataFrame(),
                        truncate=args.truncate)
        if "twitter" in requested:
            write_table(conn, "floods_twitter",
                        pd.concat(twitter_rows, ignore_index=True) if twitter_rows else pd.DataFrame(),
                        truncate=args.truncate)
        if "fbgroups" in requested:
            write_table(conn, "floods_fbgroups",
                        pd.concat(fbgroups_rows, ignore_index=True) if fbgroups_rows else pd.DataFrame(),
                        truncate=args.truncate)
        if "gkg" in requested:
            write_table(conn, "floods_gkg",
                        pd.concat(gkg_rows, ignore_index=True) if gkg_rows else pd.DataFrame(),
                        truncate=args.truncate)
        if "events" in requested:
            write_table(conn, "floods_events",
                        pd.concat(events_rows, ignore_index=True) if events_rows else pd.DataFrame(),
                        truncate=args.truncate)
        if "osm" in requested:
            write_table(conn, "floods_osm",
                        pd.concat(osm_rows, ignore_index=True) if osm_rows else pd.DataFrame(),
                        truncate=args.truncate)
        write_table(conn, "floods_run_meta", pd.DataFrame(meta_rows), truncate=args.truncate)

    if args.export_csv_dir:
        skill_table_rows = {
            "omflood": ("floods_hydrology", omflood_rows),
            "omhist": ("floods_weather", omhist_rows),
            "doc": ("floods_gdelt_doc", doc_rows),
            "youtube": ("floods_youtube", youtube_rows),
            "twitter": ("floods_twitter", twitter_rows),
            "fbgroups": ("floods_fbgroups", fbgroups_rows),
            "gkg": ("floods_gkg", gkg_rows),
            "events": ("floods_events", events_rows),
            "osm": ("floods_osm", osm_rows),
        }
        for skill in requested:
            table, rows = skill_table_rows[skill]
            df = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()
            export_joined_csv(args.export_csv_dir, table, df, gdf,
                              cache_suffix=args.cache_suffix)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
