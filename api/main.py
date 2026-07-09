"""FastAPI backend for the Flood Dashboard.

Run:
    uvicorn api.main:app --reload --port 8000

Exposes the real Bangladesh flood pipeline data as JSON for the React dashboard:

    GET /api/health
    GET /api/events                      list flood events (+ which have skill data)
    GET /api/overview?event_id=          event summary + derived risk/status + area
    GET /api/hydrology?event_id=         river-discharge series (river-level chart)
    GET /api/weather?event_id=           precipitation series (rainfall bars)
    GET /api/gauges?event_id=&country=   Flood Hub gauges near the event (sensors)
    GET /api/alerts?event_id=&country=   GDELT articles + flooding gauges → alerts
    GET /api/flood-extent?event_id=      SAR flood-extent GeoJSON (if present)

Config via env:
    DASHBOARD_GPKG   path to the GeoPackage (defaults to the app's default)
    GOOGLE_FLOOD_API_KEY  Flood Hub key (else read from .streamlit/secrets.toml)
"""

from __future__ import annotations

import json
import os
import sqlite3
from functools import lru_cache
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware

from pipeline.sources import google_flood as gf

# ─── config ────────────────────────────────────────────────────────────────

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_GPKG = os.getenv(
    "DASHBOARD_GPKG", r"C:\Users\sinan\Documents\Bangladesh_Floods.gpkg"
)
EVENTS_LAYER = os.getenv("DASHBOARD_EVENTS_LAYER", "bangladesh_groundsource")
SAR_DIR = ROOT / "data" / "sar"

SKILL_TABLES = {
    "hydrology": "floods_hydrology",
    "weather": "floods_weather",
    "gdelt": "floods_gdelt_doc",
    "youtube": "floods_youtube",
    "osm": "floods_osm",
}

# Generic data tables surfaced to the dashboard (mirrors the Streamlit tabs):
# (table, ORDER BY, lead columns shown first).
TABLE_WHITELIST = {
    "gdelt": ("floods_gdelt_doc", "score DESC",
              ["title", "domain", "published_at", "score", "url"]),
    "youtube": ("floods_youtube", "rank ASC",
                ["title", "channel_title", "published_at", "rank", "url"]),
    "osm": ("floods_osm", "dist_km ASC",
            ["name", "feature", "dist_km", "lat", "lon", "url"]),
    "runs": ("floods_run_meta", "ran_at DESC",
             ["ran_at", "skill", "ok", "rows", "error"]),
}

# Flood Hub severity → dashboard risk posture (mirrors the design's SEVERITY map).
SEVERITY_POSTURE = {
    "EXTREME": {"risk": "EXTREME", "needle": 96, "color": "danger",
                "status": "Emergency Declared"},
    "SEVERE": {"risk": "SEVERE", "needle": 86, "color": "danger",
               "status": "Critical Warning"},
    "ABOVE_NORMAL": {"risk": "HIGH", "needle": 68, "color": "orange",
                     "status": "Flood Warning"},
    "NO_FLOODING": {"risk": "LOW", "needle": 22, "color": "success",
                    "status": "Normal · Monitoring"},
    "UNKNOWN": {"risk": "UNKNOWN", "needle": 8, "color": "muted",
                "status": "No Live Data"},
}


def flood_key() -> Optional[str]:
    v = os.environ.get("GOOGLE_FLOOD_API_KEY", "").strip()
    if v:
        return v
    try:
        import tomllib

        with open(ROOT / ".streamlit" / "secrets.toml", "rb") as fh:
            v = str(tomllib.load(fh).get("GOOGLE_FLOOD_API_KEY", "")).strip()
        return v or None
    except Exception:
        return None


# ─── GeoPackage access ─────────────────────────────────────────────────────


def _con() -> sqlite3.Connection:
    return sqlite3.connect(DEFAULT_GPKG)


def _table_exists(con: sqlite3.Connection, table: str) -> bool:
    row = con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row is not None


@lru_cache(maxsize=1)
def _event_data_counts() -> dict:
    """Per-skill-table row counts keyed by event_id, so the UI can both filter to
    data-bearing events and rank them by richness. Cached (gpkg append-only)."""
    out = {k: {} for k in SKILL_TABLES}
    if not Path(DEFAULT_GPKG).exists():
        return out
    with _con() as con:
        for key, table in SKILL_TABLES.items():
            if not _table_exists(con, table):
                continue
            try:
                rows = con.execute(
                    f'SELECT event_id, COUNT(*) FROM "{table}" GROUP BY event_id'
                ).fetchall()
                out[key] = {str(r[0]): int(r[1]) for r in rows}
            except sqlite3.OperationalError:
                pass
    return out


def _richness(e: dict) -> tuple:
    """Sort key for the default event: breadth first (how many distinct data
    types are present, so the most panels populate), then total rows, then area.
    The processed events don't overlap cleanly across skills, so breadth beats
    depth-in-one for a good first impression; the event picker covers the rest."""
    breadth = (
        e["has_hydrology"] + e["has_weather"] + e["has_gdelt"]
        + e["has_youtube"] + e["has_osm"] + e["has_sar"]
    )
    total = (
        e["hydrology_count"] + e["weather_count"] + e["gdelt_count"]
        + e["youtube_count"] + e["osm_count"]
    )
    return (breadth, total, e["area_km2"])


@lru_cache(maxsize=2)
def _load_events(with_data_only: bool = True) -> tuple:
    """Read flood-event polygons (id, admin, window, area, bbox, centroid + data
    flags/counts). Returns a tuple (hashable) so it can be lru_cached."""
    import pyogrio

    counts = _event_data_counts()
    gdf = pyogrio.read_dataframe(
        DEFAULT_GPKG, layer=EVENTS_LAYER, fid_as_index=True
    ).reset_index()
    if "fid" not in gdf.columns and "index" in gdf.columns:
        gdf = gdf.rename(columns={"index": "fid"})
    if gdf.crs is not None and gdf.crs.to_epsg() != 4326:
        gdf = gdf.to_crs(4326)
    out: list[dict] = []
    for _, r in gdf.iterrows():
        geom = r.geometry
        if geom is None or geom.is_empty:
            continue
        eid = str(r["fid"])
        hyd = counts["hydrology"].get(eid, 0)
        wx = counts["weather"].get(eid, 0)
        gd = counts["gdelt"].get(eid, 0)
        yt = counts["youtube"].get(eid, 0)
        osm = counts["osm"].get(eid, 0)
        sar = (SAR_DIR / eid / "flood_extent.geojson").exists()
        if with_data_only and not (hyd or wx or gd or yt or osm or sar):
            continue
        minx, miny, maxx, maxy = geom.bounds
        admin = " > ".join(
            str(r.get(c)) for c in ("NAME_1", "NAME_2", "NAME_3", "NAME_4")
            if r.get(c)
        )
        out.append({
            "event_id": eid,
            "admin": admin or "—",
            "start": str(r.get("start_date") or ""),
            "end": str(r.get("end_date") or ""),
            "area_km2": float(r.get("area_km2") or 0),
            "bbox": [minx, miny, maxx, maxy],
            "centroid": [(minx + maxx) / 2, (miny + maxy) / 2],
            "hydrology_count": hyd, "weather_count": wx, "gdelt_count": gd,
            "youtube_count": yt, "osm_count": osm,
            "has_hydrology": hyd > 0, "has_weather": wx > 0,
            "has_gdelt": gd > 0, "has_youtube": yt > 0,
            "has_osm": osm > 0, "has_sar": sar,
        })
    out.sort(key=_richness, reverse=True)
    return tuple(out)


def _event_by_id(event_id: Optional[str]) -> Optional[dict]:
    events = _load_events(True) or _load_events(False)
    if not events:
        return None
    if event_id:
        for e in events:
            if e["event_id"] == str(event_id):
                return e
    return events[0]  # already sorted by richness


def _read_table_rows(table: str, event_id: str) -> list[dict]:
    if not Path(DEFAULT_GPKG).exists():
        return []
    with _con() as con:
        if not _table_exists(con, table):
            return []
        con.row_factory = sqlite3.Row
        try:
            cur = con.execute(
                f'SELECT * FROM "{table}" WHERE event_id = ?', (str(event_id),)
            )
            return [dict(r) for r in cur.fetchall()]
        except sqlite3.OperationalError:
            return []


# ─── Flood Hub gauges ──────────────────────────────────────────────────────


def _gauges_for(event: Optional[dict], country: str, limit: int) -> list[dict]:
    key = flood_key()
    if not key:
        return []
    loop = None
    region = country
    if event is not None:
        # Pad the event bbox a little so we catch nearby river gauges.
        w, s, e, n = event["bbox"]
        pad = 0.4
        loop = gf.loop_from_bounds(w - pad, s - pad, e + pad, n + pad)
        region = None
    try:
        statuses = gf.search_latest_flood_status_by_area(
            key, region_code=region, loop=loop, include_non_quality_verified=True
        )
    except gf.FloodApiError:
        return []
    rows = [gf.flood_status_to_row(s) for s in statuses]
    rows = [r for r in rows if r.get("lat") is not None and r.get("lon") is not None]
    rows.sort(key=lambda r: gf.SEVERITY_ORDER.get(r.get("severity"), 0), reverse=True)
    return rows[:limit]


# ─── app ───────────────────────────────────────────────────────────────────

app = FastAPI(title="Flood Dashboard API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # dev: Vite at :5173; tighten for deployment
    allow_methods=["*"],
    allow_headers=["*"],
)

# v3 incident monitor (scripts/app_v3.py artefacts) — see api/v3.py.
from api.v3 import router as v3_router  # noqa: E402

app.include_router(v3_router)

# per-event skill runs from the dashboard — see api/skills.py.
from api.skills import router as skills_router  # noqa: E402

app.include_router(skills_router)


@app.get("/api/health")
def health():
    return {
        "ok": True,
        "gpkg": DEFAULT_GPKG,
        "gpkg_exists": Path(DEFAULT_GPKG).exists(),
        "flood_key": bool(flood_key()),
    }


@app.get("/api/events")
def events(with_data: bool = True):
    return {"events": list(_load_events(with_data))}


@app.get("/api/overview")
def overview(event_id: Optional[str] = None, country: str = "BD"):
    ev = _event_by_id(event_id)
    gauges = _gauges_for(ev, country, limit=400)
    counts: dict[str, int] = {}
    for g in gauges:
        sev = g.get("severity") or "UNKNOWN"
        counts[sev] = counts.get(sev, 0) + 1
    # Worst severity present drives the posture.
    worst = "UNKNOWN"
    for sev in ("EXTREME", "SEVERE", "ABOVE_NORMAL", "NO_FLOODING"):
        if counts.get(sev):
            worst = sev
            break
    posture = SEVERITY_POSTURE.get(worst, SEVERITY_POSTURE["UNKNOWN"])
    sar_stats = None
    if ev and ev["has_sar"]:
        try:
            sar_stats = json.loads(
                (SAR_DIR / ev["event_id"] / "flood_stats.json").read_text("utf-8")
            )
        except Exception:
            sar_stats = None
    area_km2 = ev["area_km2"] if ev else 0.0
    flood_area_km2 = (
        round(sar_stats["flood_area_ha"] / 100.0, 1)
        if sar_stats and sar_stats.get("flood_area_ha") else None
    )
    return {
        "event": ev,
        "posture": posture,
        "severity_counts": counts,
        "gauge_total": len(gauges),
        "flooding_gauges": sum(
            v for k, v in counts.items()
            if k in ("ABOVE_NORMAL", "SEVERE", "EXTREME")
        ),
        "area_km2": round(area_km2, 1),
        "flood_area_km2": flood_area_km2,
        "exposed_pop": (sar_stats or {}).get("exposed_pop"),
    }


@app.get("/api/hydrology")
def hydrology(event_id: Optional[str] = None):
    ev = _event_by_id(event_id)
    if not ev:
        return {"dates": [], "values": [], "alarm": None, "unit": "m³/s"}
    rows = _read_table_rows(SKILL_TABLES["hydrology"], ev["event_id"])
    rows = [r for r in rows if r.get("date") is not None]
    rows.sort(key=lambda r: str(r.get("date")))
    dates = [str(r.get("date")) for r in rows]
    values = [
        float(r.get("river_discharge"))
        for r in rows if r.get("river_discharge") is not None
    ]
    # No hard alarm in discharge data — use the 85th percentile as a reference band.
    alarm = None
    if values:
        s = sorted(values)
        alarm = round(s[min(len(s) - 1, int(0.85 * len(s)))], 1)
    return {
        "event_id": ev["event_id"], "dates": dates, "values": values,
        "alarm": alarm, "unit": "m³/s", "now": values[-1] if values else None,
    }


@app.get("/api/weather")
def weather(event_id: Optional[str] = None):
    ev = _event_by_id(event_id)
    if not ev:
        return {"dates": [], "precipitation": [], "total": 0, "unit": "mm"}
    rows = _read_table_rows(SKILL_TABLES["weather"], ev["event_id"])
    rows = [r for r in rows if r.get("date") is not None]
    rows.sort(key=lambda r: str(r.get("date")))
    dates = [str(r.get("date")) for r in rows]
    precip = [round(float(r.get("precipitation_sum") or 0), 1) for r in rows]
    et0 = [
        round(float(r.get("et0_fao_evapotranspiration") or 0), 2) for r in rows
    ]
    return {
        "event_id": ev["event_id"], "dates": dates, "precipitation": precip,
        "et0": et0, "total": round(sum(precip), 0), "unit": "mm",
    }


@app.get("/api/gauges")
def gauges(event_id: Optional[str] = None, country: str = "BD", limit: int = 14):
    ev = _event_by_id(event_id)
    rows = _gauges_for(ev, country, limit=limit)
    out = []
    for r in rows:
        sev = r.get("severity") or "UNKNOWN"
        rank = gf.SEVERITY_ORDER.get(sev, 0)
        out.append({
            "gaugeId": r.get("gaugeId"),
            "lat": r.get("lat"), "lon": r.get("lon"),
            "severity": sev, "severity_rank": rank,
            "level": "high" if rank >= 3 else "norm",
            "forecastTrend": r.get("forecastTrend"),
            "qualityVerified": r.get("qualityVerified"),
        })
    bbox = ev["bbox"] if ev else None
    return {"event_id": ev["event_id"] if ev else None, "bbox": bbox, "gauges": out}


@app.get("/api/alerts")
def alerts(event_id: Optional[str] = None, country: str = "BD", limit: int = 8):
    ev = _event_by_id(event_id)
    items: list[dict] = []
    # Critical: flooding gauges.
    for g in _gauges_for(ev, country, limit=40):
        sev = g.get("severity")
        if sev in ("SEVERE", "EXTREME"):
            items.append({
                "sev": "crit", "ic": "waves",
                "title": f"{sev.title()} flood status",
                "meta": f"{g.get('gaugeId')} · {g.get('forecastTrend') or ''}".strip(" ·"),
                "time": (g.get("issuedTime") or "")[11:16],
            })
    # Info/warn: GDELT articles, highest score first.
    if ev:
        rows = _read_table_rows(SKILL_TABLES["gdelt"], ev["event_id"])
        rows.sort(
            key=lambda r: (r.get("score") if r.get("score") is not None else -1),
            reverse=True,
        )
        for i, r in enumerate(rows[:limit]):
            pub = str(r.get("published_at") or "")
            domain = ""
            url = str(r.get("url") or "")
            if "://" in url:
                domain = url.split("://", 1)[1].split("/", 1)[0]
            items.append({
                "sev": "warn" if i == 0 else "info",
                "ic": "file-text",
                "title": (str(r.get("title") or "Article"))[:90],
                "meta": domain or "GDELT",
                "time": pub[11:16] if len(pub) >= 16 else pub[:10],
            })
    return {"alerts": items[: limit + 4]}


@app.get("/api/table")
def table(name: str, event_id: Optional[str] = None, limit: int = 300):
    """Generic per-event data table (mirrors the Streamlit dataframes). `name` is
    one of TABLE_WHITELIST; returns ordered rows + column order + lead columns."""
    cfg = TABLE_WHITELIST.get(name)
    ev = _event_by_id(event_id)
    if not cfg or not ev:
        return {"name": name, "columns": [], "lead": [], "rows": [], "count": 0}
    tbl, order, lead = cfg
    if not Path(DEFAULT_GPKG).exists():
        return {"name": name, "columns": [], "lead": [], "rows": [], "count": 0}
    with _con() as con:
        if not _table_exists(con, tbl):
            return {"name": name, "columns": [], "lead": [], "rows": [], "count": 0}
        con.row_factory = sqlite3.Row
        try:
            cur = con.execute(
                f'SELECT * FROM "{tbl}" WHERE event_id = ? ORDER BY {order} LIMIT ?',
                (ev["event_id"], int(limit)),
            )
            rows = [dict(r) for r in cur.fetchall()]
        except sqlite3.OperationalError:
            rows = []
    cols = [c for c in (rows[0].keys() if rows else [])]
    # lead columns first (those that exist), then the rest, minus event_id.
    lead_present = [c for c in lead if c in cols]
    rest = [c for c in cols if c not in lead_present and c != "event_id"]
    columns = lead_present + rest
    return {
        "name": name, "table": tbl, "columns": columns,
        "lead": lead_present, "rows": rows, "count": len(rows),
    }


@app.get("/api/flood-extent")
def flood_extent(event_id: Optional[str] = None):
    ev = _event_by_id(event_id)
    if not ev:
        return {"type": "FeatureCollection", "features": []}
    path = SAR_DIR / ev["event_id"] / "flood_extent.geojson"
    if path.exists():
        try:
            return json.loads(path.read_text("utf-8"))
        except Exception:
            pass
    return {"type": "FeatureCollection", "features": []}
