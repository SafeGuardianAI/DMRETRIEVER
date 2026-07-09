"""Local-CSV GDELT events reader — bbox/polygon filter against ActionGeo_Lat/Long.

CSV must come from a BigQuery export of `gdelt-bq.gdeltv2.events` and include
`ActionGeo_Lat` and `ActionGeo_Long` in the SELECT. If those columns are
missing the loader raises a RuntimeError with the SQL fragment to add.

The whole CSV is cached in-memory per path so a multi-event batch only pays
the parse cost once.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Optional

import pandas as pd
from shapely.geometry import Point, box
from shapely.geometry.base import BaseGeometry

_CSV_CACHE: dict[str, pd.DataFrame] = {}

_REQUIRED_GEO_COLS = ("ActionGeo_Lat", "ActionGeo_Long")
_REEXPORT_HINT = """
CSV is missing ActionGeo_Lat / ActionGeo_Long. Re-export from BigQuery and add
the two columns to your SELECT, e.g.:

  SELECT
    GLOBALEVENTID, SQLDATE, Actor1Name, Actor2Name,
    EventCode, EventBaseCode, EventRootCode, QuadClass,
    GoldsteinScale, NumMentions, NumSources, NumArticles, AvgTone,
    ActionGeo_FullName, ActionGeo_CountryCode, ActionGeo_ADM1Code,
    ActionGeo_Lat,    -- <-- add
    ActionGeo_Long,   -- <-- add
    SOURCEURL
  FROM `gdelt-bq.gdeltv2.events`
  WHERE SQLDATE BETWEEN 20250101 AND 20251231
    AND ActionGeo_CountryCode = 'BG';
""".strip()


def load_events_csv(path: Path) -> pd.DataFrame:
    key = str(path.resolve())
    cached = _CSV_CACHE.get(key)
    if cached is not None:
        return cached
    df = pd.read_csv(path)
    missing = [c for c in _REQUIRED_GEO_COLS if c not in df.columns]
    if missing:
        raise RuntimeError(f"{path.name}: missing {missing}.\n\n{_REEXPORT_HINT}")
    # SQLDATE is integer YYYYMMDD; pre-parse to datetime once.
    df["_date"] = pd.to_datetime(
        df["SQLDATE"].astype("Int64").astype(str), format="%Y%m%d", errors="coerce"
    )
    # Coerce lat/long; rows with NaN coords are unfilterable and dropped.
    df["ActionGeo_Lat"] = pd.to_numeric(df["ActionGeo_Lat"], errors="coerce")
    df["ActionGeo_Long"] = pd.to_numeric(df["ActionGeo_Long"], errors="coerce")
    df = df.dropna(subset=["_date", "ActionGeo_Lat", "ActionGeo_Long"]).reset_index(drop=True)
    _CSV_CACHE[key] = df
    return df


def query_events_csv(
    polygon: BaseGeometry,
    start: datetime,
    end: datetime,
    *,
    csv_path: Path,
    event_root_codes: Optional[list[str]] = None,
    limit: Optional[int] = None,
) -> pd.DataFrame:
    df = load_events_csv(csv_path)
    minx, miny, maxx, maxy = polygon.bounds

    # Vectorized date + bbox prefilter — cheap, drops ~99.9% of rows.
    mask = (
        (df["_date"] >= start.normalize() if hasattr(start, "normalize") else df["_date"] >= pd.Timestamp(start.date()))
        & (df["_date"] <= pd.Timestamp(end.date()))
        & df["ActionGeo_Lat"].between(miny, maxy)
        & df["ActionGeo_Long"].between(minx, maxx)
    )
    if event_root_codes:
        mask &= df["EventRootCode"].astype(str).isin([str(c) for c in event_root_codes])
    candidates = df.loc[mask].copy()

    # Polygon refine: only needed when the polygon isn't its own bbox.
    if not polygon.equals(box(minx, miny, maxx, maxy)):
        keep = candidates.apply(
            lambda r: polygon.intersects(Point(r["ActionGeo_Long"], r["ActionGeo_Lat"])),
            axis=1,
        )
        candidates = candidates[keep]

    if limit:
        candidates = candidates.head(int(limit))

    # Drop the temp `_date` column; keep SQLDATE as the source-of-truth.
    return candidates.drop(columns=["_date"], errors="ignore").reset_index(drop=True)
