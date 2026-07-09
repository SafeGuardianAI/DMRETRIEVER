"""One-off live sweep: run all batch skills against a synthetic national event.

The reference gpkg has no events in the current window (max end_date
2026-01-26), so this builds a Bangladesh-wide Event for the trailing week and
drives the same pipeline.batch fetchers, exporting one CSV per skill.

Excluded: osm (national-bbox Overpass sweeps time out — it's built for
upazila-scale polygons).

Usage:
    uv run python scripts/run_live_week.py [--days 7] [--out scripts/outputs/live_week]
"""

import argparse
import sys
import tomllib
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.stdout.reconfigure(encoding="utf-8")

import os  # noqa: E402

# Load API keys the pipeline sources read from os.environ.
_SECRETS = Path(__file__).resolve().parents[1] / ".streamlit" / "secrets.toml"
if _SECRETS.is_file():
    with open(_SECRETS, "rb") as fh:
        for k, v in tomllib.load(fh).items():
            if isinstance(v, str) and k not in os.environ:
                # .strip(): a stray tab in a secrets value once produced
                # "ProjectId must be non-empty" from BigQuery.
                os.environ[k] = v.strip()

from pipeline.batch import (  # noqa: E402
    Event,
    fetch_doc,
    fetch_events,
    fetch_fbgroups,
    fetch_gkg,
    fetch_omflood,
    fetch_omhist,
    fetch_twitter,
    fetch_youtube,
)

# National bbox; centroid ~ Dhaka. name="Bangladesh" keeps text queries
# country-scoped — with an empty name the builders drop the place group and
# Twitter/GDELT return worldwide flood chatter.
BD_BBOX = (88.0, 20.5, 92.7, 26.7)

FB_GROUPS = [
    # Only group URL resolved so far (see flood_channels_watchlist.csv);
    # replace/extend with Helpline groups as they're curated.
    "https://www.facebook.com/groups/239856200390298",
]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--out", type=Path, default=Path("scripts/outputs/live_week"))
    ap.add_argument("--twitter-limit", type=int, default=25)
    args = ap.parse_args()

    now = datetime.now(timezone.utc)
    end = datetime.combine(now.date(), time(23, 59, 59), tzinfo=timezone.utc)
    start = datetime.combine(
        (now - timedelta(days=args.days)).date(), time(0, 0), tzinfo=timezone.utc
    )
    minx, miny, maxx, maxy = BD_BBOX
    ev = Event(
        event_id=f"live_{now.date().isoformat()}",
        centroid_lat=23.8,
        centroid_lon=90.4,
        minx=minx,
        miny=miny,
        maxx=maxx,
        maxy=maxy,
        start=start,
        end=end,
        name="Bangladesh",
    )
    print(f"[event] {ev.event_id} window={start.date()}..{end.date()} bbox={BD_BBOX}")

    skills = {
        "omflood": lambda: fetch_omflood(ev),
        "omhist": lambda: fetch_omhist(ev),
        "doc": lambda: fetch_doc(
            ev, base_query="flood", sourcecountry=None, theme=None,
            max_records=75, ranker=None, top_k=None,
        ),
        "youtube": lambda: fetch_youtube(
            ev, base_query="flood", limit=25, use_geo=False, region_code="BD",
        ),
        "twitter": lambda: fetch_twitter(
            ev, base_query="flood", limit=args.twitter_limit,
        ),
        "fbgroups": lambda: fetch_fbgroups(
            ev, group_urls=FB_GROUPS, limit_per_group=50,
        ),
        "gkg": lambda: fetch_gkg(
            ev, project=os.environ.get("GCP_PROJECT_ID"), limit=500,
            themes=["NATURAL_DISASTER_FLOOD", "DISASTER_FLOODING",
                    "NATURAL_DISASTER", "MONSOON", "INUNDATION", "CYCLONE"],
        ),
        "events": lambda: fetch_events(
            ev, project=os.environ.get("GCP_PROJECT_ID"),
            event_root_codes=None, limit=500,
        ),
    }

    args.out.mkdir(parents=True, exist_ok=True)
    summary: list[str] = []
    for name, fn in skills.items():
        try:
            df = fn()
            path = args.out / f"{name}_{now.date().isoformat()}.csv"
            if not df.empty:
                df.to_csv(path, index=False, encoding="utf-8")
            summary.append(f"[ok]  {name:9s} {len(df):4d} rows"
                           + (f" -> {path}" if not df.empty else ""))
        except Exception as exc:  # per-skill isolation, same as batch loop
            summary.append(f"[err] {name:9s} {str(exc)[:180]}")
    print("\n".join(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
