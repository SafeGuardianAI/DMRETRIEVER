"""GDELT 2.0 via BigQuery public datasets.

Tables:
  gdelt-bq.gdeltv2.events         — CAMEO-coded structured events
  gdelt-bq.gdeltv2.gkg            — Global Knowledge Graph (V2)

Both are partitioned on date-ish columns; queries with a tight SQLDATE/DATE
predicate scan only the relevant partitions, keeping cost in the MB range.

Auth: relies on Application Default Credentials (`gcloud auth
application-default login`). Project for billing comes from $GCP_PROJECT_ID
or the explicit `project` arg.

ST_INTERSECTS pushes polygon filtering server-side — no per-row Python loop.
"""

from __future__ import annotations

import os
from datetime import datetime
from typing import Optional

import pandas as pd
from google.cloud import bigquery
from shapely.geometry.base import BaseGeometry


def _client(project: Optional[str] = None) -> bigquery.Client:
    proj = project or os.environ.get("GCP_PROJECT_ID")
    if not proj:
        raise RuntimeError(
            "GCP_PROJECT_ID not set. Add it to .env or pass --gcp-project. "
            "The dataset (gdelt-bq) is public; this project pays for the "
            "bytes scanned by your queries."
        )
    return bigquery.Client(project=proj)


def _polygon_wkt(polygon: BaseGeometry) -> str:
    # ST_GEOGFROMTEXT accepts standard WKT.
    return polygon.wkt


# ─── GKG (Global Knowledge Graph) ────────────────────────────────────────


GKG_SQL = """
WITH locs AS (
  SELECT
    GKGRECORDID,
    DATE,
    SourceCommonName,
    DocumentIdentifier,
    V2Themes,
    V2Tone,
    loc
  FROM `gdelt-bq.gdeltv2.gkg`,
       UNNEST(SPLIT(V2Locations, ';')) AS loc
  WHERE DATE BETWEEN @start_int AND @end_int
    AND V2Locations IS NOT NULL
    AND V2Locations != ''
    {theme_filter}
),
parsed AS (
  SELECT
    GKGRECORDID,
    DATE,
    SourceCommonName,
    DocumentIdentifier,
    V2Themes,
    V2Tone,
    SPLIT(loc, '#') AS parts
  FROM locs
  WHERE ARRAY_LENGTH(SPLIT(loc, '#')) >= 7
),
with_coords AS (
  SELECT
    GKGRECORDID,
    DATE,
    SourceCommonName,
    DocumentIdentifier,
    V2Themes,
    V2Tone,
    parts[OFFSET(1)] AS location_name,
    parts[OFFSET(2)] AS country_code,
    SAFE_CAST(parts[OFFSET(5)] AS FLOAT64) AS lat,
    SAFE_CAST(parts[OFFSET(6)] AS FLOAT64) AS lon
  FROM parsed
)
SELECT *
FROM with_coords
WHERE lat IS NOT NULL AND lon IS NOT NULL
  AND ST_INTERSECTS(
        ST_GEOGPOINT(lon, lat),
        ST_GEOGFROMTEXT(@polygon_wkt)
      )
ORDER BY DATE
"""


DEFAULT_FLOOD_THEMES = (
    "NATURAL_DISASTER_FLOOD",
    "DISASTER_FLOODING",
    "NATURAL_DISASTER",
    "MONSOON",
    "INUNDATION",
    "CYCLONE",
)


def _theme_filter_clause(themes: Optional[list[str]]) -> str:
    """SQL fragment that keeps only rows whose V2Themes contains any of
    `themes` (case-insensitive substring). Empty list → no filter."""
    if not themes:
        return ""
    ors = " OR ".join(
        f"UPPER(V2Themes) LIKE '%{t.upper().replace(chr(39), '')}%'"
        for t in themes if t.strip()
    )
    return f"AND ({ors})" if ors else ""


def query_gkg(
    polygon: BaseGeometry,
    start: datetime,
    end: datetime,
    *,
    project: Optional[str] = None,
    limit: Optional[int] = None,
    themes: Optional[list[str]] = None,
) -> pd.DataFrame:
    """Return one row per GKG location-mention inside `polygon` during the
    window. Multiple locations per article → multiple rows. Dedup by
    GKGRECORDID upstream if you want article granularity.

    `themes`: list of GKG theme substrings to require (any-of). Defaults to
    DEFAULT_FLOOD_THEMES. Pass [] to disable theme filtering."""
    if themes is None:
        themes = list(DEFAULT_FLOOD_THEMES)
    start_int = int(start.strftime("%Y%m%d%H%M%S"))
    end_int = int(end.strftime("%Y%m%d%H%M%S"))
    sql = GKG_SQL.format(theme_filter=_theme_filter_clause(themes))
    if limit:
        sql += f"\nLIMIT {int(limit)}"
    job_config = bigquery.QueryJobConfig(
        query_parameters=[
            bigquery.ScalarQueryParameter("start_int", "INT64", start_int),
            bigquery.ScalarQueryParameter("end_int", "INT64", end_int),
            bigquery.ScalarQueryParameter("polygon_wkt", "STRING", _polygon_wkt(polygon)),
        ]
    )
    client = _client(project)
    return client.query(sql, job_config=job_config).to_dataframe(
        create_bqstorage_client=False
    )


# ─── Events (CAMEO-coded structured events) ──────────────────────────────


EVENTS_SQL = """
SELECT
  GLOBALEVENTID,
  SQLDATE,
  Actor1Name,
  Actor2Name,
  EventCode,
  EventBaseCode,
  EventRootCode,
  QuadClass,
  GoldsteinScale,
  NumMentions,
  NumSources,
  NumArticles,
  AvgTone,
  ActionGeo_FullName,
  ActionGeo_CountryCode,
  ActionGeo_ADM1Code,
  ActionGeo_Lat,
  ActionGeo_Long,
  SOURCEURL
FROM `gdelt-bq.gdeltv2.events`
WHERE SQLDATE BETWEEN @start_int AND @end_int
  AND ActionGeo_Lat IS NOT NULL
  AND ActionGeo_Long IS NOT NULL
  AND ST_INTERSECTS(
        ST_GEOGPOINT(ActionGeo_Long, ActionGeo_Lat),
        ST_GEOGFROMTEXT(@polygon_wkt)
      )
  {event_code_filter}
ORDER BY SQLDATE DESC
"""


def query_events(
    polygon: BaseGeometry,
    start: datetime,
    end: datetime,
    *,
    project: Optional[str] = None,
    event_root_codes: Optional[list[str]] = None,
    limit: Optional[int] = None,
) -> pd.DataFrame:
    """CAMEO events whose ActionGeo intersects polygon during [start, end].

    event_root_codes: e.g. ['14', '15'] to keep only protest/force events.
    For natural disasters CAMEO doesn't have a dedicated root; the
    user-supplied SQL example matched on the URL or actor name instead, which
    is unrelated to CAMEO codes. Pass None to keep all events.
    """
    start_int = int(start.strftime("%Y%m%d"))
    end_int = int(end.strftime("%Y%m%d"))
    if event_root_codes:
        codes_sql = ",".join(f"'{c}'" for c in event_root_codes)
        ec_filter = f"AND EventRootCode IN ({codes_sql})"
    else:
        ec_filter = ""
    sql = EVENTS_SQL.format(event_code_filter=ec_filter) + (
        f"\nLIMIT {int(limit)}" if limit else ""
    )
    job_config = bigquery.QueryJobConfig(
        query_parameters=[
            bigquery.ScalarQueryParameter("start_int", "INT64", start_int),
            bigquery.ScalarQueryParameter("end_int", "INT64", end_int),
            bigquery.ScalarQueryParameter("polygon_wkt", "STRING", _polygon_wkt(polygon)),
        ]
    )
    client = _client(project)
    return client.query(sql, job_config=job_config).to_dataframe(
        create_bqstorage_client=False
    )
