"""Flood Hub → Event trigger: reverse live flood signals into search geofences.

Closes the gap where pipeline/sources/google_flood.py was display-only: gauge
statuses (severity >= WARNING) and flash-flood events become synthetic
batch.Event objects — bbox around the signal geometry, window from the
forecast/issue time — which drive the same social/news fetchers the historical
gpkg events do (twitter, doc, youtube, fbgroups).

Flow:
    gauge statuses / flash floods (BD)
      -> filter by severity
      -> merge signals per district (nearest-centroid lookup, cost control:
         one Event per district per run, not one per gauge)
      -> Event(bbox = union of gauge buffers, window = forecast +/- padding,
               name = district)   -> batch fetchers

Usage:
    uv run python -m pipeline.flood_trigger --skills doc,youtube --dry-run
    uv run python -m pipeline.flood_trigger --skills twitter,doc --out scripts/outputs/trigger

Requires GOOGLE_FLOOD_API_KEY (env; scripts load it from .streamlit/secrets.toml).
"""

from __future__ import annotations

import argparse
import math
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional

import pandas as pd

from .batch import Event, fetch_doc, fetch_fbgroups, fetch_twitter, fetch_youtube
from .sources import google_flood as gf

# Approximate district centroids for the districts tracked in
# pipeline/keywords.py PLACES. Nearest-match at district scale — a gauge is
# assigned to a district if within _DISTRICT_MAX_KM of its centroid.
DISTRICT_CENTROIDS: Dict[str, tuple] = {
    "Dhaka": (23.81, 90.41),
    "Chattogram": (22.36, 91.78),
    "Sylhet": (24.90, 91.87),
    "Sunamganj": (25.07, 91.40),
    "Moulvibazar": (24.48, 91.78),
    "Habiganj": (24.38, 91.41),
    "Netrokona": (24.88, 90.73),
    "Feni": (23.02, 91.40),
    "Noakhali": (22.87, 91.10),
    "Cumilla": (23.46, 91.18),
    "Brahmanbaria": (23.96, 91.11),
    "Lakshmipur": (22.94, 90.83),
    "Cox's Bazar": (21.44, 92.01),
    "Khulna": (22.82, 89.55),
    "Barisal": (22.70, 90.37),
    "Bhola": (22.69, 90.64),
    "Bagerhat": (22.66, 89.79),
    "Satkhira": (22.72, 89.07),
    "Khagrachari": (23.12, 91.98),
    "Bandarban": (22.20, 92.22),
    "Rangamati": (22.63, 92.20),
}
_DISTRICT_MAX_KM = 60.0

# FloodStatus.severity vocabulary — must match what flood_status_to_row emits
# (see sources/google_flood.py SEVERITY_ORDER). The gauge-threshold names used
# on the Flood Hub map (WARNING / DANGER / EXTREME_DANGER) are accepted as
# aliases so existing invocations keep working.
_SEVERITY_RANK = {"EXTREME": 3, "SEVERE": 2, "ABOVE_NORMAL": 1}
_SEVERITY_ALIASES = {
    "EXTREME_DANGER": "EXTREME",
    "DANGER": "SEVERE",
    "WARNING": "ABOVE_NORMAL",
}


def _severity_rank(name: str) -> Optional[int]:
    key = name.upper()
    return _SEVERITY_RANK.get(_SEVERITY_ALIASES.get(key, key))


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371.0 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def nearest_district(lat: float, lon: float) -> Optional[str]:
    best, best_km = None, _DISTRICT_MAX_KM
    for name, (dlat, dlon) in DISTRICT_CENTROIDS.items():
        km = _haversine_km(lat, lon, dlat, dlon)
        if km < best_km:
            best, best_km = name, km
    return best


def _parse_ts(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def trigger_events_from_gauges(
    api_key: str,
    *,
    region_code: str = "BD",
    min_severity: str = "WARNING",
    buffer_km: float = 25.0,
    pad_days_before: int = 1,
    pad_days_after: int = 3,
) -> List[Event]:
    """Gauge statuses above `min_severity`, merged per district, as Events.

    Window = forecast range (fallback: issued time) padded by the pad_days —
    social chatter trails the hydrological signal.
    """
    min_rank = _severity_rank(min_severity)
    if min_rank is None:
        raise ValueError(
            "min_severity must be one of "
            f"{list(_SEVERITY_RANK) + list(_SEVERITY_ALIASES)}"
        )
    statuses = gf.search_latest_flood_status_by_area(api_key, region_code=region_code)
    rows = [gf.flood_status_to_row(s) for s in statuses]
    alerts = [
        r for r in rows
        if (_severity_rank(r["severity"] or "") or 0) >= min_rank
        and r["lat"] is not None and r["lon"] is not None
    ]
    print(f"[trigger] {len(rows)} gauges, {len(alerts)} at >= {min_severity}",
          file=sys.stderr)

    # Merge per district: union of gauge buffers, widest forecast window,
    # highest severity kept for reporting.
    groups: Dict[str, List[dict]] = {}
    for r in alerts:
        district = nearest_district(r["lat"], r["lon"]) or "Bangladesh"
        groups.setdefault(district, []).append(r)

    now = datetime.now(timezone.utc)
    pad = buffer_km / 111.0
    events: List[Event] = []
    for district, rs in sorted(groups.items()):
        lats = [r["lat"] for r in rs]
        lons = [r["lon"] for r in rs]
        starts = [_parse_ts(r["forecastStart"]) or _parse_ts(r["issuedTime"]) or now
                  for r in rs]
        ends = [_parse_ts(r["forecastEnd"]) or _parse_ts(r["issuedTime"]) or now
                for r in rs]
        start = min(starts) - timedelta(days=pad_days_before)
        end = max(ends) + timedelta(days=pad_days_after)
        top = max(rs, key=lambda r: _severity_rank(r["severity"] or "") or 0)
        events.append(
            Event(
                event_id=f"gf_{district.lower().replace(' ', '').replace(chr(39), '')}_{now.date().isoformat()}",
                centroid_lat=sum(lats) / len(lats),
                centroid_lon=sum(lons) / len(lons),
                minx=min(lons) - pad,
                miny=min(lats) - pad,
                maxx=max(lons) + pad,
                maxy=max(lats) + pad,
                start=start,
                end=end,
                name=district if district != "Bangladesh" else "Bangladesh",
            )
        )
        print(f"[trigger] {district}: {len(rs)} gauge(s), top={top['severity']}, "
              f"window={start.date()}..{end.date()}", file=sys.stderr)
    return events


def trigger_events_from_flash_floods(
    api_key: str,
    *,
    country_code: str = "BD",
    pad_days_before: int = 2,
    pad_days_after: int = 2,
) -> List[Event]:
    """Flash-flood events (polygon geometry resolved via KML) as Events."""
    evs = gf.search_flash_floods(api_key, country_codes=[country_code])
    print(f"[trigger] {len(evs)} flash-flood event(s)", file=sys.stderr)
    if not evs:
        return []
    # Resolve event polygons -> bbox. get_polygons_batch returns parsed
    # {polygon_id: rings of (lat, lon)}.
    pids = [e.get("eventPolygonId") or e.get("likelyAffectedPolygonId")
            for e in evs]
    polys = gf.get_polygons_batch(api_key, [p for p in pids if p])
    now = datetime.now(timezone.utc)
    out: List[Event] = []
    for i, ev in enumerate(evs):
        pid = ev.get("eventPolygonId") or ev.get("likelyAffectedPolygonId")
        rings = polys.get(pid) if pid else None
        if not rings:
            continue
        pts = [pt for ring in rings for pt in ring]
        if not pts:
            continue
        lats = [lat for lat, _lon in pts]
        lons = [lon for _lat, lon in pts]
        clat, clon = sum(lats) / len(lats), sum(lons) / len(lons)
        issue = _parse_ts(ev.get("forecastIssueTime")) or now
        hours = ev.get("forecastPeriodHours") or 24
        # A district label only makes sense for a district-scale polygon; a
        # country-scale multi-ring event whose centroid happens to fall near
        # one district would mislabel it (observed: national polygon -> "Feni").
        span_deg = max(max(lats) - min(lats), max(lons) - min(lons))
        district = (nearest_district(clat, clon) if span_deg <= 1.5 else None) \
            or "Bangladesh"
        out.append(
            Event(
                event_id=f"gfff_{district.lower().replace(' ', '').replace(chr(39), '')}_{issue.date().isoformat()}_{i}",
                centroid_lat=clat,
                centroid_lon=clon,
                minx=min(lons), miny=min(lats), maxx=max(lons), maxy=max(lats),
                # Forecast windows are forward-looking; social/news chatter
                # about rising water precedes the forecast, and YouTube can't
                # return videos published in the future — look back too.
                start=issue - timedelta(days=pad_days_before),
                end=issue + timedelta(hours=hours) + timedelta(days=pad_days_after),
                name=district,
            )
        )
    return out


def _merge_by_name(events: List[Event]) -> List[Event]:
    """Collapse events sharing a place name into one (union bbox, widest
    window). The text queries depend only on the name + window, so same-named
    events would run identical (paid) searches — observed: 4 national
    flash-flood polygons -> 4x the same Twitter query."""
    groups: Dict[str, List[Event]] = {}
    for e in events:
        groups.setdefault(e.name, []).append(e)
    out: List[Event] = []
    for name, es in groups.items():
        if len(es) == 1:
            out.append(es[0])
            continue
        out.append(
            Event(
                event_id=es[0].event_id,
                centroid_lat=sum(e.centroid_lat for e in es) / len(es),
                centroid_lon=sum(e.centroid_lon for e in es) / len(es),
                minx=min(e.minx for e in es), miny=min(e.miny for e in es),
                maxx=max(e.maxx for e in es), maxy=max(e.maxy for e in es),
                start=min(e.start for e in es), end=max(e.end for e in es),
                name=name,
            )
        )
        print(f"[trigger] merged {len(es)} events -> {name}", file=sys.stderr)
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--skills", default="doc,youtube",
                    help="Comma-separated subset of: twitter, doc, youtube, fbgroups")
    ap.add_argument("--min-severity", default="WARNING",
                    choices=["WARNING", "DANGER", "EXTREME_DANGER",
                             "ABOVE_NORMAL", "SEVERE", "EXTREME"])
    ap.add_argument("--buffer-km", type=float, default=25.0)
    ap.add_argument("--twitter-limit", type=int, default=25,
                    help="Tweets per triggered event (pay-per-result).")
    ap.add_argument("--fb-groups", default=None,
                    help="Comma-separated group URLs (required for fbgroups).")
    ap.add_argument("--no-flash-floods", action="store_true",
                    help="Skip the flashFloods feed (gauge statuses only).")
    ap.add_argument("--out", type=Path, default=Path("scripts/outputs/trigger"))
    ap.add_argument("--dry-run", action="store_true",
                    help="Print triggered events, run no fetchers.")
    args = ap.parse_args(argv)
    out_dir = args.out

    api_key = (os.environ.get("GOOGLE_FLOOD_API_KEY") or "").strip()
    if not api_key:
        raise SystemExit("GOOGLE_FLOOD_API_KEY not set.")

    events = trigger_events_from_gauges(
        api_key, min_severity=args.min_severity, buffer_km=args.buffer_km)
    if not args.no_flash_floods:
        events += trigger_events_from_flash_floods(api_key)
    events = _merge_by_name(events)
    if not events:
        print("[trigger] no active flood signals — nothing to search.",
              file=sys.stderr)
        return 0
    print(f"[trigger] {len(events)} search event(s)", file=sys.stderr)
    if args.dry_run:
        for e in events:
            print(f"  {e.event_id}: name={e.name} window={e.start.date()}..{e.end.date()} "
                  f"bbox=({e.minx:.2f},{e.miny:.2f},{e.maxx:.2f},{e.maxy:.2f})")
        return 0

    requested = [s.strip() for s in args.skills.split(",") if s.strip()]
    fb_urls = ([u.strip() for u in args.fb_groups.split(",") if u.strip()]
               if args.fb_groups else [])
    if "fbgroups" in requested and not fb_urls:
        raise SystemExit("fbgroups requires --fb-groups <url,url>")

    handlers = {
        "doc": lambda e: fetch_doc(e, base_query="flood", sourcecountry=None,
                                   theme=None, max_records=75, ranker=None,
                                   top_k=None),
        "youtube": lambda e: fetch_youtube(e, base_query="flood", limit=25,
                                           use_geo=False, region_code="BD"),
        "twitter": lambda e: fetch_twitter(e, base_query="flood",
                                           limit=args.twitter_limit),
        "fbgroups": lambda e: fetch_fbgroups(e, group_urls=fb_urls,
                                             limit_per_group=50),
    }
    unknown = [s for s in requested if s not in handlers]
    if unknown:
        raise SystemExit(f"Unknown skills: {unknown}")

    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).date().isoformat()
    for skill in requested:
        frames: List[pd.DataFrame] = []
        for i, ev in enumerate(events):
            if skill == "doc" and i > 0:
                time.sleep(6.0)  # GDELT free tier: ~1 req/5s; bursts get 429
            try:
                frames.append(handlers[skill](ev))
            except Exception as exc:
                print(f"[err] {skill} on {ev.event_id}: {exc}", file=sys.stderr)
        df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
        path = out_dir / f"trigger_{skill}_{stamp}.csv"
        if not df.empty:
            df.to_csv(path, index=False, encoding="utf-8")
        print(f"[ok] {skill}: {len(df)} rows"
              + (f" -> {path}" if not df.empty else ""), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
