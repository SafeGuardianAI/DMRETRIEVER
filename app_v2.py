"""Disaster Alert for BD — flood event browser v2 (lean rebuild).

What stays (core):
  * Google Flood Hub live — riverine gauges + real-time flash floods.
  * SAR flood-extent overlay (Earth Engine, FLOOD_BENGLADESH pipeline).
  * Place (Division/District/Upazila) + date filters over the events gpkg.
  * Kepler mapping dashboard + downloadable coordinates list.
  * Sentinel-2 true-color before/after (±days around the event window).
  * YouTube flood search results (batch `youtube` skill).
  * Social signals — Facebook Pages (Graph API) + Telegram watchlist.

What moved to the Roadmap tab as placeholders (no backend yet):
  * 2-pass image geolocalisation (DINO-X OSM segmentation → Overpass → LM).
  * Radio monitoring (Bangladesh Betar / BCRA keyword trigger + transcripts).
  * Multimodal semantic search over reports / images / videos.

Removed from v1 for responsiveness: GDELT article/point tabs, Hydrology,
Weather, OSM landmark tab, Street View, the runs/meta tab, and the dead
per-day feature expansion (O(events × days) work discarded every rerun).

Run:  streamlit run app_v2.py
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from datetime import date as _date
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import geopandas as gpd
import pandas as pd
import psutil
import pyogrio
import streamlit as st

from pipeline.sources import google_flood as gf
from pipeline.sources import sentinel2 as s2

ROOT = Path(__file__).resolve().parent
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

STATE_FILE = ROOT / ".batch_state_v2.json"
LOG_DIR = ROOT / "batch_logs"
CONFIG_DIR = ROOT / "config"
SAR_PIPELINE_DIR = Path(os.getenv("SAR_PIPELINE_DIR", str(ROOT / "scripts")))
SAR_PYTHON = os.getenv("SAR_PYTHON", sys.executable)
SAR_OUT_DIR = ROOT / "data" / "sar"

DEFAULT_GPKG = os.getenv(
    "DASHBOARD_GPKG", str(ROOT / "data" / "Bangladesh_Floods.gpkg")
)
YOUTUBE_TABLE = "floods_youtube"

# Admin-boundary GeoJSONs, derived from data/bangladesh.geojson (544 upazila
# polygons) by scripts/build_admin_geojson.py. Env vars override the defaults.
DATA_DIR = ROOT / "data"


def admin_geojson_paths() -> dict[str, Path]:
    return {
        "Divisions": Path(os.getenv("DIVISIONS_GEOJSON",
                                    DATA_DIR / "bd-divisions.geojson")),
        "Districts": Path(os.getenv("DISTRICTS_GEOJSON",
                                    DATA_DIR / "bd-districts.geojson")),
        "Upazilas": Path(os.getenv("UPAZILAS_GEOJSON",
                                   DATA_DIR / "bd-upazilas.geojson")),
    }


def flood_extent_path() -> Path:
    """SAR pipeline output (scripts/outputs), overridable via env."""
    return Path(os.getenv("FLOOD_EXTENT_GEOJSON",
                          ROOT / "scripts" / "outputs" / "flood_extent.geojson"))

st.set_page_config(page_title="Disaster Alert BD", layout="wide")
st.title("🌊 Disaster Alert — Bangladesh Floods")


# ─── secrets / keys ─────────────────────────────────────────────────────────


def _secret(name: str) -> Optional[str]:
    try:
        if name in st.secrets:
            v = str(st.secrets[name]).strip()
            if v and v != "REPLACE_ME":
                return v
    except Exception:
        pass
    v = os.environ.get(name, "").strip()
    return v or None


def google_flood_key() -> Optional[str]:
    return _secret("GOOGLE_FLOOD_API_KEY")


# ─── cached data loaders ────────────────────────────────────────────────────


@st.cache_data(show_spinner="Loading events…")
def load_events(gpkg_path: str, layer: str, mtime: float) -> gpd.GeoDataFrame:
    _ = mtime  # cache key only
    gdf = pyogrio.read_dataframe(gpkg_path, layer=layer, fid_as_index=True).reset_index()
    if "fid" not in gdf.columns and "index" in gdf.columns:
        gdf = gdf.rename(columns={"index": "fid"})
    if gdf.crs is None:
        gdf.set_crs(4326, inplace=True)
    elif gdf.crs.to_epsg() != 4326:
        gdf = gdf.to_crs(4326)
    gdf["_start"] = pd.to_datetime(gdf.get("start_date"), errors="coerce")
    gdf["_end"] = pd.to_datetime(gdf.get("end_date"), errors="coerce")
    return gdf


@st.cache_data(show_spinner=False)
def list_layers(gpkg_path: str, mtime: float) -> list[str]:
    _ = mtime
    return [str(name) for name, _gt in pyogrio.list_layers(gpkg_path)]


@st.cache_data(show_spinner="Loading boundaries…")
def load_geojson_gdf(path_str: str, mtime: float) -> gpd.GeoDataFrame:
    _ = mtime  # cache key only
    g = gpd.read_file(path_str)
    if g.crs is None:
        g.set_crs(4326, inplace=True)
    elif g.crs.to_epsg() != 4326:
        g = g.to_crs(4326)
    return g


def read_table(gpkg_path: str, table: str, event_id: str) -> pd.DataFrame:
    if not Path(gpkg_path).exists():
        return pd.DataFrame()
    try:
        with sqlite3.connect(gpkg_path) as con:
            return pd.read_sql(
                f'SELECT * FROM "{table}" WHERE event_id = ?', con, params=(event_id,)
            )
    except (sqlite3.OperationalError, pd.errors.DatabaseError):
        return pd.DataFrame()


# ─── cached Flood Hub fetchers (shared session + parallel polygons) ─────────


@st.cache_data(ttl=300, show_spinner="Fetching live flood status…")
def fetch_flood_status(
    api_key: str,
    region_code: Optional[str],
    loop_bounds: Optional[tuple],
    include_non_verified: bool,
) -> list[dict]:
    loop = gf.loop_from_bounds(*loop_bounds) if loop_bounds else None
    statuses = gf.search_latest_flood_status_by_area(
        api_key,
        region_code=region_code,
        loop=loop,
        include_non_quality_verified=include_non_verified,
    )
    return [gf.flood_status_to_row(s) for s in statuses]


@st.cache_data(ttl=300, show_spinner="Fetching flash floods…")
def fetch_flash_floods(api_key: str, country_codes: tuple) -> list[dict]:
    evs = gf.search_flash_floods(
        api_key, country_codes=list(country_codes) if country_codes else None
    )
    return [gf.flash_flood_to_row(e) for e in evs]


@st.cache_data(ttl=300, show_spinner="Fetching significant events…")
def fetch_significant_events(api_key: str) -> list[dict]:
    return [gf.significant_event_to_row(e) for e in gf.search_significant_events(api_key)]


@st.cache_data(ttl=900, show_spinner=False)
def fetch_polygon_rings_batch(api_key: str, polygon_ids: tuple) -> dict:
    """{polygon_id: rings} fetched concurrently (8 workers, shared session)."""
    return gf.get_polygons_batch(api_key, polygon_ids)


@st.cache_data(ttl=300, show_spinner=False)
def fetch_gauge_forecasts(api_key: str, gauge_ids: tuple) -> dict:
    return gf.query_gauge_forecasts(api_key, list(gauge_ids))


@st.cache_data(ttl=900, show_spinner=False)
def fetch_gauge_model(api_key: str, gauge_id: str) -> dict:
    return gf.get_gauge_model(api_key, gauge_id)


def rings_to_shape(rings):
    """List of (lat, lon) rings → shapely (Multi)Polygon in lon/lat order."""
    from shapely.geometry import MultiPolygon, Polygon

    polys = [
        Polygon([(lon, lat) for lat, lon in ring]) for ring in rings if len(ring) >= 3
    ]
    if not polys:
        return None
    return polys[0] if len(polys) == 1 else MultiPolygon(polys)


def sanitize_for_json(df: pd.DataFrame) -> pd.DataFrame:
    """Datetime columns → ISO strings so kepler's JSON serializer is happy."""
    out = df.copy().reset_index(drop=True)
    out.columns = out.columns.map(str)
    for col in out.columns:
        if pd.api.types.is_datetime64_any_dtype(out[col]):
            dt = pd.to_datetime(out[col], errors="coerce")
            out[col] = dt.dt.strftime("%Y-%m-%dT%H:%M:%S.%f").str.slice(0, 23).where(
                dt.notna(), None
            )
    return out


# ─── background batch (YouTube skill) ───────────────────────────────────────


def read_batch_state() -> Optional[dict]:
    if not STATE_FILE.exists():
        return None
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def is_pid_alive(pid: int) -> bool:
    try:
        p = psutil.Process(pid)
        return p.is_running() and p.status() != psutil.STATUS_ZOMBIE
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return False


def clear_batch_state() -> None:
    state = read_batch_state()
    if state:
        for key in ("log_path", "ids_path"):
            p = state.get(key)
            if p:
                Path(p).unlink(missing_ok=True)
    STATE_FILE.unlink(missing_ok=True)


def start_batch(
    gpkg_path: str, layer: str, skills: list[str], event_ids: list[str], label: str
) -> dict:
    state = read_batch_state()
    if state and is_pid_alive(state.get("pid", 0)):
        raise RuntimeError("A batch is already running. Wait or dismiss it first.")
    LOG_DIR.mkdir(exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    log_path = LOG_DIR / f"batch_v2_{ts}.log"

    f = tempfile.NamedTemporaryFile(
        mode="w", suffix=".txt", delete=False, encoding="utf-8", dir=str(LOG_DIR)
    )
    f.write("\n".join(str(x) for x in event_ids))
    f.close()

    cmd = [
        sys.executable, "-u", "-m", "pipeline.batch",
        "--gpkg", gpkg_path,
        "--layer", layer,
        "--skills", ",".join(skills),
        "--event-ids-file", f.name,
    ]
    extra_env: dict[str, str] = {}
    try:
        for k in ("YOUTUBE_API_KEY", "GCP_PROJECT_ID", "TRANSCRIPT_API_KEY"):
            if k in st.secrets and not os.environ.get(k):
                extra_env[k] = str(st.secrets[k])
    except Exception:
        pass
    creationflags = 0
    if sys.platform == "win32":
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    log_fh = open(log_path, "w", encoding="utf-8", errors="replace")
    proc = subprocess.Popen(
        cmd,
        stdout=log_fh,
        stderr=subprocess.STDOUT,
        cwd=str(ROOT),
        env={**os.environ, "PYTHONIOENCODING": "utf-8", **extra_env},
        creationflags=creationflags,
        start_new_session=(sys.platform != "win32"),
    )
    log_fh.close()
    state = {
        "pid": proc.pid,
        "log_path": str(log_path),
        "ids_path": f.name,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "label": label,
        "skills": skills,
    }
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")
    return state


@st.fragment(run_every=3)
def batch_status_panel() -> None:
    state = read_batch_state()
    if not state:
        return
    alive = is_pid_alive(state.get("pid", 0))
    elapsed = str(
        datetime.now(timezone.utc) - datetime.fromisoformat(state["started_at"])
    ).split(".")[0]
    if alive:
        st.info(f"⏳ Batch running — {state.get('label')} · {elapsed}")
    else:
        c1, c2 = st.columns([3, 1])
        c1.success(f"✅ Batch done — {state.get('label')} ({elapsed})")
        if c2.button("Dismiss & refresh", key="dismiss_batch"):
            clear_batch_state()
            st.cache_data.clear()
            st.rerun()


# ─── SAR (Earth Engine change detection, external pipeline) ─────────────────


def run_sar_for_event(
    event_id: str, bbox: tuple, start_date, end_date, *, mock=False, ee_project=None
) -> dict:
    script = SAR_PIPELINE_DIR / "run_sar.py"
    if not script.exists():
        raise RuntimeError(
            f"run_sar.py not found at {script}. Set SAR_PIPELINE_DIR."
        )
    start, end = pd.to_datetime(start_date), pd.to_datetime(end_date)
    if pd.isna(start) or pd.isna(end):
        raise RuntimeError("Event has unparseable start/end dates.")
    minx, miny, maxx, maxy = (float(b) for b in bbox)
    cmd = [
        SAR_PYTHON, str(script),
        "--bbox", str(minx), str(miny), str(maxx), str(maxy),
        "--before-start", (start - timedelta(days=30)).date().isoformat(),
        "--before-end", (start - timedelta(days=7)).date().isoformat(),
        "--after-start", start.date().isoformat(),
        "--after-end", end.date().isoformat(),
        "--out-dir", str(SAR_OUT_DIR / str(event_id)),
    ]
    if ee_project:
        cmd.extend(["--ee-project", ee_project])
    if mock:
        cmd.append("--mock")
    proc = subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=str(SAR_PIPELINE_DIR), timeout=1800,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"run_sar exit {proc.returncode}: {(proc.stderr or '')[-600:]}")
    lines = [ln for ln in (proc.stdout or "").splitlines() if ln.strip()]
    if not lines:
        raise RuntimeError(f"run_sar produced no output: {proc.stderr[-300:]}")
    return json.loads(lines[-1])


# ─── Sidebar: data source + place/date filters + event picker ───────────────

with st.sidebar:
    st.subheader("Data source")
    gpkg_path = st.text_input("GeoPackage path", value=DEFAULT_GPKG)
    if not Path(gpkg_path).exists():
        st.error("File not found.")
        st.stop()
    mtime = Path(gpkg_path).stat().st_mtime
    layer = st.selectbox("Layer", list_layers(gpkg_path, mtime), index=0)
    gdf = load_events(gpkg_path, layer, mtime)

    st.subheader("Filters")
    min_d = gdf["_start"].min().date() if gdf["_start"].notna().any() else None
    max_d = gdf["_end"].max().date() if gdf["_end"].notna().any() else None

    MONSOON = ((6, 1), (10, 31))  # Bangladesh SW monsoon
    quick_options = ["Custom"] + [
        f"Monsoon {y}" for y in (2023, 2024, 2025, 2026)
        if (min_d is None or _date(y, *MONSOON[1]) >= min_d)
        and (max_d is None or _date(y, *MONSOON[0]) <= max_d)
    ]
    quick_pick = st.radio("Quick range", quick_options, horizontal=True)
    if quick_pick == "Custom":
        date_range = st.date_input(
            "Event window overlaps",
            value=(max(min_d, _date(2024, 1, 1)) if min_d else min_d, max_d),
            min_value=min_d,
            max_value=max_d,
        )
    else:
        y = int(quick_pick.split()[-1])
        d0 = max(_date(y, *MONSOON[0]), min_d) if min_d else _date(y, *MONSOON[0])
        d1 = min(_date(y, *MONSOON[1]), max_d) if max_d else _date(y, *MONSOON[1])
        date_range = (d0, d1)
        st.caption(f"Monsoon {y}: **{d0} → {d1}**")

    # Hierarchical place filter: Division → District → Upazila.
    with st.expander("Place filters", expanded=False):
        sub = gdf
        admin_sel: dict[str, list[str]] = {}
        for col, label_text in (
            ("NAME_1", "Division"),
            ("NAME_2", "Zila / older (NAME_2)"),
            ("NAME_3", "District (NAME_3)"),
            ("NAME_4", "Upazila (NAME_4)"),
        ):
            if col not in sub.columns:
                continue
            opts = sorted(x for x in sub[col].dropna().unique() if str(x).strip())
            sel = st.multiselect(label_text, opts, key=f"admin_{col}")
            admin_sel[col] = sel
            if sel:
                sub = sub[sub[col].isin(sel)]

    mask = pd.Series(True, index=gdf.index)
    if isinstance(date_range, tuple) and len(date_range) == 2 and all(date_range):
        d0, d1 = pd.Timestamp(date_range[0]), pd.Timestamp(date_range[1])
        mask &= (gdf["_end"] >= d0) & (gdf["_start"] <= d1)
    for col, sel in admin_sel.items():
        if sel:
            mask &= gdf[col].isin(sel)
    filtered_all = gdf[mask]
    n_match = len(filtered_all)
    if n_match == 0:
        st.warning("No events match current filters.")
        st.stop()

    # Cap how many polygons the map renders — the single biggest lever for
    # keeping kepler snappy on 10k+ event sets.
    map_cap = (
        n_match if n_match <= 300
        else st.slider("Max events on map", 50, n_match, min(1000, n_match), 50)
    )
    st.caption(f"{n_match:,} events match · rendering {min(map_cap, n_match):,}")
    filtered = filtered_all.head(map_cap)

    def _label(row: pd.Series) -> str:
        name = next(
            (str(row[c]).strip() for c in ("NAME_4", "NAME_3", "NAME_2", "NAME_1")
             if isinstance(row.get(c), str) and str(row[c]).strip()),
            "",
        )
        s, e = row["_start"], row["_end"]
        win = f"{s.date()}..{e.date()}" if pd.notna(s) and pd.notna(e) else "?"
        return f"{row['fid']} — {name} — {win}"

    labels = filtered.apply(_label, axis=1)
    selected_label = st.selectbox("Event", labels.tolist())
    event = filtered.loc[labels[labels == selected_label].index[0]]
    event_id = str(event["fid"])

minx, miny, maxx, maxy = event.geometry.bounds
cen_x, cen_y = (minx + maxx) / 2, (miny + maxy) / 2
admin_path = " > ".join(
    str(event[c]) for c in ("NAME_1", "NAME_2", "NAME_3", "NAME_4") if event.get(c)
)

c1, c2, c3, c4 = st.columns(4)
c1.metric("Event id", event_id)
c2.metric("Place", admin_path or "—")
c3.metric(
    "Window",
    f"{event['_start'].date() if pd.notna(event['_start']) else '?'} → "
    f"{event['_end'].date() if pd.notna(event['_end']) else '?'}",
)
c4.metric("Area (km²)", f"{event.get('area_km2', float('nan')):.1f}")

batch_status_panel()

tab_map, tab_live, tab_imagery, tab_youtube, tab_social, tab_roadmap = st.tabs(
    ["🗺️ Map & Coordinates", "🌊 Flood Hub Live", "🛰️ Imagery (SAR · S2)",
     "📺 YouTube", "📡 Social signals", "🧭 Roadmap"]
)

API_KEY = google_flood_key()


# ─── Tab 1: Kepler dashboard + coordinates list ─────────────────────────────

with tab_map:
    oc1, oc2 = st.columns([3, 1])
    overlay_flood = oc1.checkbox(
        "Overlay live Flood Hub (gauges · flash floods · significant events · inundation)",
        value=bool(API_KEY),
        disabled=not API_KEY,
        help="Needs GOOGLE_FLOOD_API_KEY. Cached 5 min; polygons fetched in parallel.",
    )
    overlay_country = (
        oc2.text_input("Country (ISO)", value="BD").strip().upper() or "BD"
    )
    ac1, ac2 = st.columns([1, 1])
    admin_level = ac1.selectbox(
        "Admin boundaries",
        ["None", "Divisions", "Districts", "Upazilas"],
        index=0, key="map_admin_level",
        help="Outlines from data/bd-*.geojson (derived from "
             "bangladesh.geojson by scripts/build_admin_geojson.py).",
    )
    show_extent = ac2.checkbox(
        "SAR pipeline flood extent", value=False, key="map_flood_extent",
        help=f"Overlay {flood_extent_path().name} from the batch SAR pipeline "
             "(scripts/outputs). Per-event SAR runs from the Imagery tab "
             "overlay separately.",
    )

    # Admin boundaries + pipeline flood extent — explicit empty states, never
    # a silently blank layer.
    admin_gdf = None
    if admin_level != "None":
        _ap = admin_geojson_paths()[admin_level]
        if _ap.exists():
            admin_gdf = load_geojson_gdf(str(_ap), _ap.stat().st_mtime)
        else:
            st.warning(
                f"{admin_level} boundaries not found at `{_ap}` — generate "
                "with `python scripts/build_admin_geojson.py`."
            )
    extent_gdf = None
    if show_extent:
        _fp = flood_extent_path()
        if _fp.exists():
            extent_gdf = load_geojson_gdf(str(_fp), _fp.stat().st_mtime)
        else:
            st.warning(
                f"Flood extent not found at `{_fp}` — run the SAR pipeline "
                "(`python scripts/bangladesh_flood_signal_pipeline.py`) first."
            )

    # Event polygons (one row per event — no per-day expansion).
    poly_rows = []
    for _, r in filtered.iterrows():
        if r.geometry is None or r.geometry.is_empty:
            continue
        poly_rows.append({
            "fid": int(r["fid"]),
            "name": next(
                (str(r[c]) for c in ("NAME_4", "NAME_3", "NAME_2", "NAME_1") if r.get(c)),
                "",
            ),
            "start_date": r["_start"],
            "end_date": r["_end"],
            "area_km2": float(r.get("area_km2", 0) or 0),
            "is_selected": bool(r["fid"] == event["fid"]),
            "geometry": r.geometry,
        })
    poly_gdf = gpd.GeoDataFrame(poly_rows, crs=4326) if poly_rows else None

    gauge_df = None
    flood_area_gdf = None
    inund_gdf = None
    if overlay_flood and API_KEY:
        try:
            rows = fetch_flood_status(API_KEY, overlay_country, None, False)
        except gf.FloodApiError as e:
            rows = []
            st.warning(f"Flood Hub gauges unavailable: {e}")
        if rows:
            gk = pd.DataFrame(rows).dropna(subset=["lat", "lon"]).copy()
            gk["lat"] = gk["lat"].astype(float)
            gk["lon"] = gk["lon"].astype(float)
            gk["severity_rank"] = gk["severity"].map(gf.SEVERITY_ORDER).fillna(0).astype(int)
            gauge_df = gk

        # Collect ALL polygon ids first, then one parallel batch fetch.
        area_specs: list[tuple[str, str, str]] = []  # (pid, kind, label)
        try:
            for ev in fetch_flash_floods(API_KEY, (overlay_country,))[:40]:
                if ev.get("highlyLikelyAffectedPolygonId"):
                    area_specs.append((ev["highlyLikelyAffectedPolygonId"],
                                       "flash_high", "Flash flood (highly likely)"))
                if ev.get("likelyAffectedPolygonId"):
                    area_specs.append((ev["likelyAffectedPolygonId"],
                                       "flash_likely", "Flash flood (likely)"))
        except gf.FloodApiError as e:
            st.warning(f"Flash floods unavailable: {e}")
        try:
            sig_matched = [
                ev for ev in fetch_significant_events(API_KEY)
                if overlay_country in {
                    c.strip().upper()
                    for c in (ev.get("affectedCountryCodes") or "").split(",")
                    if c.strip()
                } and ev.get("eventPolygonId")
            ]
            for ev in sig_matched[:40]:
                area_specs.append((ev["eventPolygonId"], "significant",
                                   "Significant event"))
        except gf.FloodApiError as e:
            st.warning(f"Significant events unavailable: {e}")

        inund_specs: list[tuple[str, str, str]] = []  # (pid, gaugeId, severity)
        if rows:
            flooding = sorted(
                (r for r in rows if r.get("serializedPolygonIds")),
                key=lambda r: gf.SEVERITY_ORDER.get(r.get("severity"), 0),
                reverse=True,
            )
            for r in flooding:
                for pid in str(r["serializedPolygonIds"]).split(","):
                    if pid:
                        inund_specs.append((pid, r.get("gaugeId"), r.get("severity")))
                if len(inund_specs) >= 25:
                    break
            inund_specs = inund_specs[:25]

        all_pids = tuple(
            dict.fromkeys([p for p, *_ in area_specs] + [p for p, *_ in inund_specs])
        )
        rings_by_pid = (
            fetch_polygon_rings_batch(API_KEY, all_pids) if all_pids else {}
        )
        area_rows = [
            {"kind": kind, "label": lbl, "geometry": shp}
            for pid, kind, lbl in area_specs
            if (shp := rings_to_shape(rings_by_pid.get(pid, []))) is not None
        ]
        inund_rows = [
            {"gaugeId": gid, "severity": sev, "geometry": shp}
            for pid, gid, sev in inund_specs
            if (shp := rings_to_shape(rings_by_pid.get(pid, []))) is not None
        ]
        if area_rows:
            flood_area_gdf = gpd.GeoDataFrame(area_rows, crs=4326)
        if inund_rows:
            inund_gdf = gpd.GeoDataFrame(inund_rows, crs=4326)

    # SAR overlay (run from the Imagery tab; rendered here if present).
    sar_gdf = None
    sar_path = st.session_state.get(f"sar_path_{event_id}")
    if sar_path and Path(sar_path).exists():
        try:
            sar_gdf = gpd.read_file(sar_path)
            if sar_gdf.crs is None:
                sar_gdf.set_crs(4326, inplace=True)
            elif sar_gdf.crs.to_epsg() != 4326:
                sar_gdf = sar_gdf.to_crs(4326)
            if "label" not in sar_gdf.columns:
                sar_gdf["label"] = "SAR flood extent"
        except Exception as e:
            st.warning(f"Could not load SAR extent: {e}")

    if poly_gdf is None and gauge_df is None:
        st.info("No data to render.")
    else:
        from keplergl import KeplerGl
        from streamlit_keplergl import keplergl_static

        cfg_file = CONFIG_DIR / "flood_polygons.kgl"
        if cfg_file.exists():
            base_config = json.loads(cfg_file.read_text(encoding="utf-8"))
        else:
            base_config = {"config": {"visState": {"layers": [], "filters": [],
                           "interactionConfig": {"tooltip": {"fieldsToShow": {}}}},
                           "mapState": {"latitude": 23.7, "longitude": 90.4, "zoom": 6}},
                           "version": "v1"}
        vis = base_config["config"]["visState"]
        vis.setdefault("layers", [])
        vis.setdefault("filters", [])
        tooltips = vis.setdefault("interactionConfig", {}).setdefault(
            "tooltip", {}
        ).setdefault("fieldsToShow", {})
        base_config["config"]["mapState"]["latitude"] = float(cen_y)
        base_config["config"]["mapState"]["longitude"] = float(cen_x)

        # Time slider on event polygons (kepler-native; replaces v1's manual
        # per-day feature expansion).
        if poly_gdf is not None and poly_gdf["start_date"].notna().any():
            vis["filters"].append({
                "dataId": ["polygons"], "id": "auto_poly_start",
                "name": ["start_date"], "type": "timeRange", "enlarged": True,
                "view": "enlarged", "plotType": "histogram",
                "isAnimating": True, "speed": 1, "animationWindow": "incremental",
            })
        vis["animationConfig"] = {"currentTime": None, "speed": 1}

        # Gauge sub-layers: one fixed-color layer per severity (no scale drift).
        gauge_sublayers: list[tuple[str, pd.DataFrame]] = []
        if gauge_df is not None and len(gauge_df):
            for sev in sorted(
                gauge_df["severity"].dropna().unique(),
                key=lambda s: gf.SEVERITY_ORDER.get(s, 0),
            ):
                subdf = gauge_df[gauge_df["severity"] == sev]
                hexc = gf.SEVERITY_COLORS.get(sev, "#9ca3af")
                rgb = [int(hexc[i:i + 2], 16) for i in (1, 3, 5)]
                rank = gf.SEVERITY_ORDER.get(sev, 0)
                dn = f"gauges_{sev}"
                gauge_sublayers.append((dn, subdf[
                    ["gaugeId", "severity", "forecastTrend", "issuedTime", "lat", "lon"]
                ]))
                vis["layers"].append({
                    "id": dn, "type": "point",
                    "config": {
                        "dataId": dn,
                        "label": f"Gauges · {sev.replace('_', ' ').title()}",
                        "color": rgb,
                        "columns": {"lat": "lat", "lng": "lon", "altitude": None},
                        "isVisible": True,
                        "visConfig": {"radius": 8 + 4 * rank, "opacity": 0.9,
                                      "outline": True, "thickness": 1,
                                      "strokeColor": [31, 41, 55], "filled": True},
                        "hidden": False,
                    },
                    "visualChannels": {},
                })
                tooltips[dn] = [
                    {"name": n, "format": None}
                    for n in ("gaugeId", "severity", "forecastTrend", "issuedTime")
                ]

        def _geojson_layer(layer_id: str, label: str, rgb: list[int],
                           stroke: list[int], opacity: float) -> dict:
            return {
                "id": layer_id, "type": "geojson",
                "config": {
                    "dataId": layer_id, "label": label, "color": rgb,
                    "columns": {"geojson": "_geojson"}, "isVisible": True,
                    "visConfig": {"opacity": opacity, "strokeOpacity": 0.8,
                                  "thickness": 0.5, "strokeColor": stroke,
                                  "filled": True, "stroked": True, "enable3d": False},
                    "hidden": False,
                },
                "visualChannels": {},
            }

        if flood_area_gdf is not None:
            vis["layers"].append(_geojson_layer(
                "flood_areas", "Flood areas (flash / significant)",
                [168, 85, 247], [88, 28, 135], 0.3))
            tooltips["flood_areas"] = [
                {"name": n, "format": None} for n in ("kind", "label")
            ]
        if inund_gdf is not None:
            vis["layers"].append(_geojson_layer(
                "flood_inundation", "Gauge inundation extent",
                [37, 99, 235], [29, 78, 216], 0.35))
            tooltips["flood_inundation"] = [
                {"name": n, "format": None} for n in ("gaugeId", "severity")
            ]
        if sar_gdf is not None:
            vis["layers"].append(_geojson_layer(
                "sar_flood_extent", "SAR flood extent",
                [34, 211, 238], [8, 145, 178], 0.45))
            tooltips["sar_flood_extent"] = [{"name": "label", "format": None}]
        if admin_gdf is not None:
            # Outline-only so event polygons stay readable underneath.
            admin_layer = _geojson_layer(
                f"admin_{admin_level.lower()}", f"{admin_level} boundaries",
                [107, 114, 128], [55, 65, 81], 0.0)
            admin_layer["config"]["visConfig"]["filled"] = False
            admin_layer["config"]["visConfig"]["thickness"] = 0.8
            vis["layers"].append(admin_layer)
            tooltips[f"admin_{admin_level.lower()}"] = [
                {"name": n, "format": None} for n in ("name", "bn_name")
            ]
        if extent_gdf is not None:
            vis["layers"].append(_geojson_layer(
                "pipeline_flood_extent", "Flood extent (SAR pipeline)",
                [16, 185, 129], [4, 120, 87], 0.4))
            tooltips["pipeline_flood_extent"] = []

        kmap = KeplerGl(height=620, config=base_config)
        if poly_gdf is not None:
            kmap.add_data(data=sanitize_for_json(poly_gdf), name="polygons")
        for dn, subdf in gauge_sublayers:
            kmap.add_data(data=sanitize_for_json(subdf), name=dn)
        if flood_area_gdf is not None:
            kmap.add_data(data=flood_area_gdf, name="flood_areas")
        if inund_gdf is not None:
            kmap.add_data(data=inund_gdf, name="flood_inundation")
        if sar_gdf is not None:
            kmap.add_data(data=sar_gdf, name="sar_flood_extent")
        if admin_gdf is not None:
            keep = [c for c in ("name", "bn_name", "district_name",
                                "division_name", "geometry")
                    if c in admin_gdf.columns]
            kmap.add_data(data=admin_gdf[keep],
                          name=f"admin_{admin_level.lower()}")
        if extent_gdf is not None:
            kmap.add_data(data=extent_gdf, name="pipeline_flood_extent")
        keplergl_static(kmap)

        bits = []
        if gauge_df is not None:
            bits.append(f"🟢→🔴 **{len(gauge_df)}** {overlay_country} gauges")
        if flood_area_gdf is not None:
            bits.append(f"🟣 **{len(flood_area_gdf)}** flash/significant areas")
        if inund_gdf is not None:
            bits.append(f"🟦 **{len(inund_gdf)}** inundation polygons")
        if sar_gdf is not None:
            bits.append(f"🛰️ **{len(sar_gdf)}** SAR polygons")
        if bits:
            st.caption(" · ".join(bits))

    # Coordinates list: every plotted point/polygon centroid, one flat table.
    st.subheader("Coordinates")
    coord_frames: list[pd.DataFrame] = []
    if poly_gdf is not None and len(poly_gdf):
        cent = poly_gdf.geometry.representative_point()
        coord_frames.append(pd.DataFrame({
            "type": "event_polygon",
            "id": poly_gdf["fid"].astype(str),
            "name": poly_gdf["name"],
            "lat": cent.y.round(5),
            "lon": cent.x.round(5),
            "severity": None,
            "start": poly_gdf["start_date"].astype(str),
            "end": poly_gdf["end_date"].astype(str),
        }))
    if gauge_df is not None and len(gauge_df):
        coord_frames.append(pd.DataFrame({
            "type": "gauge",
            "id": gauge_df["gaugeId"],
            "name": gauge_df["forecastTrend"],
            "lat": gauge_df["lat"].round(5),
            "lon": gauge_df["lon"].round(5),
            "severity": gauge_df["severity"],
            "start": gauge_df["forecastStart"],
            "end": gauge_df["forecastEnd"],
        }))
    if flood_area_gdf is not None and len(flood_area_gdf):
        cent = flood_area_gdf.geometry.representative_point()
        coord_frames.append(pd.DataFrame({
            "type": flood_area_gdf["kind"],
            "id": flood_area_gdf["label"],
            "name": flood_area_gdf["label"],
            "lat": cent.y.round(5),
            "lon": cent.x.round(5),
            "severity": None, "start": None, "end": None,
        }))
    if coord_frames:
        coords = pd.concat(coord_frames, ignore_index=True)
        st.dataframe(coords, hide_index=True, use_container_width=True, height=300)
        st.download_button(
            "Download coordinates CSV",
            coords.to_csv(index=False).encode(),
            "coordinates.csv",
            "text/csv",
        )
    else:
        st.caption("Nothing plotted yet.")


# ─── Tab 2: Flood Hub live (riverine gauges + flash floods) ─────────────────

with tab_live:
    if not API_KEY:
        st.info(
            "Add `GOOGLE_FLOOD_API_KEY` to `.streamlit/secrets.toml` (or env) "
            "and enable the **Flood Forecasting API** on the Cloud project. "
            "Docs: https://developers.google.com/flood-forecasting/rest"
        )
    else:
        cc1, cc2, cc3 = st.columns([2, 1, 1])
        area_mode = cc1.radio(
            "Search area",
            ["Bangladesh (BD)", "Selected event bbox", "Custom region code"],
            horizontal=True, key="ff_area_mode",
        )
        ff_region: Optional[str] = None
        ff_loop: Optional[tuple] = None
        if area_mode == "Bangladesh (BD)":
            ff_region = "BD"
        elif area_mode == "Custom region code":
            ff_region = (
                cc1.text_input("ISO region code", value="BD", key="ff_region")
                .strip().upper() or "BD"
            )
        else:
            buf = cc1.slider("bbox buffer (°)", 0.0, 2.0, 0.5, 0.1, key="ff_buf")
            ff_loop = (minx - buf, miny - buf, maxx + buf, maxy + buf)
        ff_auto = cc2.checkbox("Auto-refresh (5 min)", value=True, key="ff_auto")
        ff_nv = cc2.checkbox("Include non-verified", value=False, key="ff_nv")
        ff_flash = cc3.checkbox("Flash floods", value=True, key="ff_flash")
        ff_sig = cc3.checkbox("Significant events", value=True, key="ff_sig")
        ff_inund = cc3.checkbox("Inundation polygons", value=False, key="ff_inund")
        if cc3.button("🔄 Refresh now", key="ff_refresh", use_container_width=True):
            st.cache_data.clear()
            st.rerun()
        ff_countries = (ff_region,) if ff_region else ("BD",)

        @st.fragment(run_every=(300 if ff_auto else None))
        def flood_live_panel() -> None:
            fetched_at = datetime.now(timezone.utc)
            try:
                rows = fetch_flood_status(API_KEY, ff_region, ff_loop, ff_nv)
            except gf.FloodApiError as e:
                st.error(f"Flood Hub API error: {e}")
                return
            if not rows:
                st.warning("No gauges returned for this area.")
                return
            df = pd.DataFrame(rows)
            counts = df["severity"].value_counts().to_dict()
            order = ["EXTREME", "SEVERE", "ABOVE_NORMAL", "NO_FLOODING", "UNKNOWN"]
            mcols = st.columns(len(order) + 1)
            mcols[0].metric("Gauges", len(df))
            for i, sev in enumerate(order, start=1):
                mcols[i].metric(sev.replace("_", " ").title(), counts.get(sev, 0))
            st.caption(
                f"Auto-refresh {'**on**' if ff_auto else 'off'} · "
                f"fetched **{fetched_at:%Y-%m-%d %H:%M:%S} UTC**"
            )

            import folium
            from streamlit_folium import folium_static

            geo = df.dropna(subset=["lat", "lon"]).copy()
            if geo.empty:
                st.dataframe(df, hide_index=True, use_container_width=True)
                return
            geo["lat"] = geo["lat"].astype(float)
            geo["lon"] = geo["lon"].astype(float)
            geo["_ord"] = geo["severity"].map(gf.SEVERITY_ORDER).fillna(0)
            fmap = folium.Map(
                location=[geo["lat"].mean(), geo["lon"].mean()],
                zoom_start=6, tiles="CartoDB positron", prefer_canvas=True,
            )

            # Gather every overlay polygon id, then ONE parallel batch fetch.
            flash_rows: list[dict] = []
            sig_rows: list[dict] = []
            draw_specs: list[tuple[str, str, float, str]] = []  # pid,color,op,tip
            if ff_flash:
                try:
                    flash_rows = fetch_flash_floods(API_KEY, ff_countries)
                except gf.FloodApiError as e:
                    st.warning(f"Flash floods unavailable: {e}")
                for ev in flash_rows[:50]:
                    tip = (f"⚡ Flash flood · issued {ev.get('forecastIssueTime', '?')}"
                           f" · valid {ev.get('forecastPeriodHours', '?')}h")
                    if ev.get("likelyAffectedPolygonId"):
                        draw_specs.append(
                            (ev["likelyAffectedPolygonId"], "#a855f7", 0.12, tip))
                    if ev.get("highlyLikelyAffectedPolygonId"):
                        draw_specs.append(
                            (ev["highlyLikelyAffectedPolygonId"], "#7e22ce", 0.30, tip))
            if ff_sig:
                try:
                    sig_all = fetch_significant_events(API_KEY)
                except gf.FloodApiError as e:
                    st.warning(f"Significant events unavailable: {e}")
                    sig_all = []
                wanted = {c.upper() for c in ff_countries}
                sig_rows = [
                    ev for ev in sig_all
                    if wanted & {c.strip().upper()
                                 for c in (ev.get("affectedCountryCodes") or "").split(",")
                                 if c.strip()}
                ]
                for ev in sig_rows[:50]:
                    if ev.get("eventPolygonId"):
                        tip = (f"⚠ Significant event · {ev.get('startTime', '?')} → "
                               f"{ev.get('endTime', '?')} · pop "
                               f"{ev.get('affectedPopulation', '?')}")
                        draw_specs.append((ev["eventPolygonId"], "#b45309", 0.20, tip))
            inund_specs: list[tuple[str, str]] = []
            if ff_inund:
                flooding = geo[geo["serializedPolygonIds"].notna()].sort_values(
                    "_ord", ascending=False
                )
                for _, r in flooding.iterrows():
                    color = gf.SEVERITY_COLORS.get(r["severity"], "#9ca3af")
                    for pid in str(r["serializedPolygonIds"]).split(","):
                        if pid:
                            inund_specs.append((pid, color))
                    if len(inund_specs) >= 25:
                        break
                inund_specs = inund_specs[:25]

            all_pids = tuple(dict.fromkeys(
                [p for p, *_ in draw_specs] + [p for p, _ in inund_specs]
            ))
            rings_by_pid = (
                fetch_polygon_rings_batch(API_KEY, all_pids) if all_pids else {}
            )
            for pid, color, op, tip in draw_specs:
                for ring in rings_by_pid.get(pid, []):
                    folium.Polygon(
                        locations=ring, color=color, weight=1, fill=True,
                        fill_color=color, fill_opacity=op, tooltip=tip,
                    ).add_to(fmap)
            for pid, color in inund_specs:
                for ring in rings_by_pid.get(pid, []):
                    folium.Polygon(
                        locations=ring, color=color, weight=1, fill=True,
                        fill_color=color, fill_opacity=0.25,
                    ).add_to(fmap)

            # Least-severe first so EXTREME markers draw on top.
            for _, r in geo.sort_values("_ord").iterrows():
                sev = r["severity"]
                color = gf.SEVERITY_COLORS.get(sev, "#9ca3af")
                arrow = gf.TREND_ARROWS.get(r.get("forecastTrend") or "", "")
                folium.CircleMarker(
                    location=[r["lat"], r["lon"]],
                    radius=4 + 2 * float(r["_ord"]),
                    color=color, weight=1, fill=True, fill_color=color,
                    fill_opacity=0.85,
                    tooltip=f"{r['gaugeId']} · {sev} {arrow}",
                    popup=folium.Popup(html=(
                        f"<b>{r['gaugeId']}</b><br>Severity: <b>{sev}</b> {arrow}<br>"
                        f"Issued: {r.get('issuedTime') or '?'}<br>"
                        f"Forecast: {r.get('forecastStart') or '?'} → "
                        f"{r.get('forecastEnd') or '?'}<br>"
                        f"Verified: {r.get('qualityVerified')}"
                    ), max_width=320),
                ).add_to(fmap)
            folium_static(fmap, width=1100, height=540)

            with st.expander(f"Gauge rows ({len(df)})", expanded=False):
                st.dataframe(df, hide_index=True, use_container_width=True)
                st.download_button(
                    "Download CSV", df.to_csv(index=False).encode(),
                    "flood_status.csv", "text/csv", key="ff_dl",
                )
            if flash_rows:
                with st.expander(f"Flash-flood events ({len(flash_rows)})"):
                    st.dataframe(pd.DataFrame(flash_rows), hide_index=True,
                                 use_container_width=True)
            if sig_rows:
                with st.expander(f"Significant events ({len(sig_rows)})"):
                    st.dataframe(pd.DataFrame(sig_rows), hide_index=True,
                                 use_container_width=True)

        flood_live_panel()

        # Forecast explorer (riverine) — interactive, not auto-refreshed.
        st.divider()
        st.subheader("Gauge forecast explorer")
        try:
            _rows = fetch_flood_status(API_KEY, ff_region, ff_loop, ff_nv)
        except gf.FloodApiError:
            _rows = []
        if not _rows:
            st.caption("No gauges to explore yet.")
        else:
            fdf = pd.DataFrame(_rows)
            fdf["_ord"] = fdf["severity"].map(gf.SEVERITY_ORDER).fillna(0)
            pick = st.selectbox(
                "Gauge (flooding first)",
                fdf.sort_values("_ord", ascending=False)["gaugeId"].dropna().tolist(),
                key="ff_fc_gauge",
            )
            if pick:
                try:
                    fc = fetch_gauge_forecasts(API_KEY, (pick,))
                except gf.FloodApiError as e:
                    st.error(f"Forecast error: {e}")
                    fc = {}
                series = fc.get(pick, {}).get("forecasts", [])
                if not series:
                    st.info("No forecast returned for this gauge.")
                else:
                    latest = max(series, key=lambda f: f.get("issuedTime", ""))
                    fcdf = pd.DataFrame([
                        {"time": rg.get("forecastStartTime"), "value": rg.get("value")}
                        for rg in latest.get("forecastRanges", [])
                    ])
                    if fcdf.empty:
                        st.info("Latest issuance had no forecast ranges.")
                    else:
                        fcdf["time"] = pd.to_datetime(fcdf["time"], errors="coerce")
                        fcdf = fcdf.dropna(subset=["time"]).sort_values("time")
                        thresholds: dict = {}
                        unit_label = "Value"
                        try:
                            model = fetch_gauge_model(API_KEY, pick)
                            thresholds = model.get("thresholds") or {}
                            unit_label = {
                                "CUBIC_METERS_PER_SECOND": "Discharge (m³/s)",
                                "METERS": "Stage (m)",
                            }.get(model.get("gaugeValueUnit"), "Value")
                        except gf.FloodApiError as e:
                            st.caption(f"(thresholds unavailable: {e})")

                        import altair as alt

                        layers = [
                            alt.Chart(fcdf).mark_line(point=True, color="#2563eb")
                            .encode(
                                x=alt.X("time:T", title=None),
                                y=alt.Y("value:Q", title=unit_label),
                                tooltip=["time:T", alt.Tooltip("value:Q", format=".1f")],
                            )
                        ]
                        for key, lbl, color in (
                            ("warningLevel", "Warning", gf.SEVERITY_COLORS["ABOVE_NORMAL"]),
                            ("dangerLevel", "Danger", gf.SEVERITY_COLORS["SEVERE"]),
                            ("extremeDangerLevel", "Extreme", gf.SEVERITY_COLORS["EXTREME"]),
                        ):
                            lvl = thresholds.get(key)
                            if lvl is None:
                                continue
                            rdf = pd.DataFrame(
                                {"y": [float(lvl)], "label": [f"{lbl} ({lvl:.0f})"]}
                            )
                            layers.append(
                                alt.Chart(rdf)
                                .mark_rule(color=color, strokeDash=[6, 4], size=1.5)
                                .encode(y="y:Q")
                            )
                            layers.append(
                                alt.Chart(rdf).mark_text(
                                    color=color, align="left", baseline="bottom",
                                    dx=4, dy=-2, fontSize=11,
                                ).encode(y="y:Q", x=alt.value(4), text="label:N")
                            )
                        st.altair_chart(
                            alt.layer(*layers).properties(height=320).interactive(),
                            use_container_width=True,
                        )
                        st.caption(
                            f"Issued **{latest.get('issuedTime', '?')}** · "
                            f"peak **{fcdf['value'].max():.1f}** · Google Flood Hub."
                        )


# ─── Tab 3: Imagery — SAR change detection + Sentinel-2 before/after ────────

def _water_change_legend() -> str:
    """Floating 3-color legend for the merged water-change map."""
    rows = "".join(
        f'<div style="margin:2px 0;"><span style="display:inline-block;'
        f'width:12px;height:12px;border:1px solid #94a3b8;background:{color};'
        f'margin-right:6px;"></span>{desc}</div>'
        for color, _name, desc in (s2.WATER_CHANGE_PALETTE[v] for v in (3, 2, 1))
    )
    return (
        '<div style="position:fixed;bottom:24px;left:24px;z-index:9999;'
        'background:rgba(255,255,255,0.94);padding:8px 10px;border-radius:6px;'
        'box-shadow:0 1px 4px rgba(0,0,0,0.3);font-size:12px;color:#111;">'
        '<b>Water change</b>' + rows + '</div>'
    )


with tab_imagery:
    # ── Toggle between the two cached visualizations ──
    img_view = st.radio(
        "Comparison source",
        ["🛰️ SAR (Sentinel-1)", "🌍 Optical (Sentinel-2 + Dynamic World)"],
        horizontal=True, key="img_view",
    )
    if img_view.startswith("🛰️"):
        st.info(
            "**SAR matches the event start–end window exactly.** Sentinel-1 "
            "radar sees through clouds and at night, so cloud cover doesn't "
            "matter — the before/after acquisitions align with the event dates."
        )
    else:
        st.info(
            "**Optical dates drift to the nearest clear scene.** Sentinel-2 "
            "(and the Dynamic World water predictions derived from it) needs "
            "low cloud cover, so each side snaps to the nearest low-cloud "
            "acquisition — during monsoon this can be days off the event "
            "window. Switch to SAR when exact timing matters."
        )

    ee_default = os.getenv("EE_PROJECT", "") or (_secret("EE_PROJECT") or "")

    import folium
    from streamlit_folium import folium_static

    if img_view.startswith("🛰️"):
        # ── SAR: run + render the cached extent here ──
        sc1, sc2, sc3 = st.columns([1, 2, 1])
        sar_mock = sc1.checkbox("Mock run", value=False, key="sar_mock",
                                help="Synthetic polygon — wiring test without EE.")
        sar_project = sc2.text_input("Earth Engine Cloud project",
                                     value=ee_default, key="sar_ee_project")
        if sc3.button("Run SAR", key="run_sar_btn", use_container_width=True):
            try:
                with st.spinner("Running SAR change detection… (minutes for live GEE)"):
                    summ = run_sar_for_event(
                        event_id, tuple(event.geometry.bounds),
                        event["start_date"], event["end_date"],
                        mock=sar_mock, ee_project=(sar_project or None),
                    )
                st.session_state[f"sar_path_{event_id}"] = summ.get("flood_extent")
                st.success(
                    f"SAR done — {summ.get('n_features')} polygon(s)"
                    + (" · MOCK" if summ.get("mock") else
                       f" · ~{summ.get('flood_area_ha')} ha flooded")
                )
            except Exception as e:
                st.error(f"SAR run failed: {e}")

        sar_path = st.session_state.get(f"sar_path_{event_id}")
        if sar_path and Path(sar_path).exists():
            try:
                sar_view_gdf = gpd.read_file(sar_path)
                if sar_view_gdf.crs is None:
                    sar_view_gdf.set_crs(4326, inplace=True)
                elif sar_view_gdf.crs.to_epsg() != 4326:
                    sar_view_gdf = sar_view_gdf.to_crs(4326)
                fmap = folium.Map(location=[cen_y, cen_x], zoom_start=11,
                                  tiles="CartoDB positron")
                folium.GeoJson(
                    sar_view_gdf.__geo_interface__,
                    name="SAR flood extent",
                    style_function=lambda _f: {
                        "color": "#0891b2", "weight": 1,
                        "fillColor": "#22d3ee", "fillOpacity": 0.45,
                    },
                ).add_to(fmap)
                sb = sar_view_gdf.total_bounds
                fmap.fit_bounds([[sb[1], sb[0]], [sb[3], sb[2]]])
                folium_static(fmap, width=1100, height=540)
                st.caption(
                    f"🛰️ **{len(sar_view_gdf)}** SAR flood polygon(s) · windows "
                    f"derived directly from the event dates "
                    f"({event['_start'].date() if pd.notna(event['_start']) else '?'} → "
                    f"{event['_end'].date() if pd.notna(event['_end']) else '?'}) · "
                    "also overlaid on the Map tab."
                )
            except Exception as e:
                st.warning(f"Could not render SAR extent: {e}")
        else:
            st.caption("No cached SAR extent for this event yet — run SAR above.")

    else:
        # ── Optical: S2 before/after + Dynamic World water ──
        pc1, pc2, pc3 = st.columns(3)
        s2_cloud = pc1.slider("Max scene cloud %", 0, 100, 20, 5, key="s2_cloud")
        s2_window = pc2.number_input("Search window (days)", 5, 120, 30, 5,
                                     key="s2_window")
        s2_project = pc3.text_input(
            "EE project",
            value=st.session_state.get("sar_ee_project") or ee_default,
            key="s2_ee_project",
        )
        wc1, wc2 = st.columns([1, 2])
        s2_water = wc1.checkbox("Overlay Dynamic World water", value=True,
                                key="s2_water")
        s2_thr = wc2.slider("Water probability threshold", 0.1, 0.9, 0.5, 0.05,
                            key="s2_thr")
        bc1, bc2 = st.columns(2)
        if bc1.button("Fetch split view (before | after)", key="fetch_s2_btn",
                      use_container_width=True):
            try:
                with st.spinner("Querying Earth Engine for clear scenes…"):
                    st.session_state[f"s2_result_{event_id}"] = (
                        s2.fetch_before_after_tiles(
                            tuple(event.geometry.bounds),
                            event["start_date"], event["end_date"],
                            max_cloud=float(s2_cloud), search_days=int(s2_window),
                            ee_project=(s2_project or None),
                            with_water=bool(s2_water),
                            water_threshold=float(s2_thr),
                        )
                    )
            except Exception as e:
                st.error(f"Sentinel-2 fetch failed: {e}")
        if bc2.button("Compute merged water change (3-color)", key="btn_wchange",
                      use_container_width=True):
            try:
                with st.spinner("Computing Dynamic World pixel differences…"):
                    st.session_state[f"s2_change_{event_id}"] = (
                        s2.fetch_water_change(
                            tuple(event.geometry.bounds),
                            event["start_date"], event["end_date"],
                            ee_project=(s2_project or None),
                            threshold=float(s2_thr),
                            before_days=int(s2_window),
                            after_pad_days=3,
                        )
                    )
            except Exception as e:
                st.error(f"Water-change computation failed: {e}")

        s2_res = st.session_state.get(f"s2_result_{event_id}")
        s2_chg = st.session_state.get(f"s2_change_{event_id}")
        if not s2_res and not s2_chg:
            st.caption("Nothing cached yet — fetch the split view and/or the "
                       "merged water-change image above.")
        else:
            s2_mode = st.radio(
                "View",
                ["Split (before | after)", "Merged water change (3-color)"],
                horizontal=True, key="s2_mode",
            )

            if s2_mode.startswith("Split"):
                if not s2_res:
                    st.info("Split view not fetched yet — use the button above.")
                else:
                    before, after = s2_res.get("before"), s2_res.get("after")
                    if not before and not after:
                        st.info("No clear scene found — raise cloud % or widen "
                                "the window.")
                    else:
                        def _cap(scene, miss: str) -> str:
                            if scene is None:
                                return f"⚠️ No clear scene {miss}."
                            cloud = ("n/a" if scene.cloud is None
                                     else f"{scene.cloud:.0f}%")
                            return (f"**{scene.date}** · cloud {cloud} · "
                                    f"{scene.days_from_event}d off the event date")

                        h1, h2 = st.columns(2)
                        h1.markdown("**BEFORE** — " + _cap(before, "before start"))
                        h2.markdown("**AFTER** — " + _cap(after, "after end"))

                        from folium.plugins import DualMap

                        dual = DualMap(
                            location=s2_res.get("center") or [cen_y, cen_x],
                            zoom_start=11, tiles="CartoDB positron",
                        )
                        for scene, pane in ((before, dual.m1), (after, dual.m2)):
                            if scene is None:
                                continue
                            folium.TileLayer(
                                tiles=scene.tile_url,
                                attr="Copernicus / Google Earth Engine",
                                name=f"S2 {scene.side}", overlay=True,
                                control=False, max_zoom=20,
                            ).add_to(pane)
                            if getattr(scene, "water_tile_url", None):
                                folium.TileLayer(
                                    tiles=scene.water_tile_url,
                                    attr="Google Dynamic World",
                                    name="Dynamic World water", overlay=True,
                                    control=True, max_zoom=20, opacity=0.6,
                                ).add_to(pane)
                        if s2_res.get("bounds"):
                            dual.fit_bounds(s2_res["bounds"])
                        folium_static(dual, width=1100, height=540)

            else:  # merged 3-color water change
                if not s2_chg:
                    st.info("Merged image not computed yet — use the button above.")
                else:
                    stats = s2_chg.get("stats_ha") or {}
                    m1, m2, m3 = st.columns(3)
                    m1.metric("🟦 Permanent water (both)",
                              f"{stats.get('permanent', 0):,.0f} ha")
                    m2.metric("💧 New water (after only)",
                              f"{stats.get('new_water', 0):,.0f} ha")
                    m3.metric("⬜ Receded (before only)",
                              f"{stats.get('receded', 0):,.0f} ha")

                    # Dark basemap so the white "receded" pixels stay visible.
                    cmap = folium.Map(
                        location=s2_chg.get("center") or [cen_y, cen_x],
                        zoom_start=11, tiles="CartoDB dark_matter",
                    )
                    folium.TileLayer(
                        tiles=s2_chg["tile_url"],
                        attr="Google Dynamic World / Earth Engine",
                        name="Water change", overlay=True, control=False,
                        max_zoom=20, opacity=0.85,
                    ).add_to(cmap)
                    if s2_chg.get("bounds"):
                        cmap.fit_bounds(s2_chg["bounds"])
                    cmap.get_root().html.add_child(
                        folium.Element(_water_change_legend())
                    )
                    folium_static(cmap, width=1100, height=540)
                    bw = s2_chg.get("before_window", ("?", "?"))
                    aw = s2_chg.get("after_window", ("?", "?"))
                    st.caption(
                        "Pixel-difference preprocessing: mean Dynamic World "
                        "`water` probability per window, binarized at "
                        f"**{s2_chg.get('threshold', 0.5):.2f}**, then classed "
                        "as before-only / after-only / both. Windows: before "
                        f"**{bw[0]} → {bw[1]}**, after **{aw[0]} → {aw[1]}**. "
                        "Areas from unweighted 10 m pixel counts."
                    )


# ─── Tab 4: YouTube flood search ────────────────────────────────────────────

with tab_youtube:
    st.caption(
        "YouTube flood search for the selected event (bilingual EN+BN queries). "
        "Needs `YOUTUBE_API_KEY` in secrets/env — ~100 quota units per event."
    )
    state = read_batch_state()
    busy = bool(state and is_pid_alive(state.get("pid", 0)))
    if st.button("▶ Fetch YouTube videos for this event", disabled=busy,
                 key="run_youtube"):
        try:
            start_batch(gpkg_path, layer, ["youtube"], [event_id],
                        f"youtube · event {event_id}")
            st.rerun()
        except RuntimeError as e:
            st.error(str(e))

    df_y = read_table(gpkg_path, YOUTUBE_TABLE, event_id)
    if df_y.empty:
        st.info("No YouTube videos stored for this event yet.")
    else:
        if "rank" in df_y.columns:
            df_y = df_y.sort_values("rank").reset_index(drop=True)
        st.dataframe(
            df_y, hide_index=True, use_container_width=True,
            column_config={
                "url": st.column_config.LinkColumn("url"),
                "has_captions": st.column_config.CheckboxColumn("captions"),
            },
        )
        st.download_button(
            "Download CSV", df_y.to_csv(index=False).encode(),
            f"youtube_{event_id}.csv", "text/csv",
        )


# ─── Tab 5: Social signals (Facebook Pages + Telegram watchlist) ────────────

with tab_social:
    st.caption(
        "Keyword-filtered (Bangla + English) social capture, scoped by the "
        "selected event window. Channels come from "
        "`scripts/flood_channels_watchlist.csv`."
    )
    try:
        import bangladesh_flood_signal_pipeline as signal_pipeline
        from app_helpers import fetch_page_posts, is_flood_relevant  # noqa: F401
        from flood_channels_watchlist import load_watchlist, telegram_channels
        from flood_keywords_bn import ALL as BN_KEYWORDS
        helpers_ok = True
    except Exception as e:
        helpers_ok = False
        st.warning(f"Social helpers unavailable: {e}")

    if helpers_ok:
        watch = load_watchlist()
        k1, k2, k3 = st.columns(3)
        k1.metric("Keyword terms (BN+EN)", len(BN_KEYWORDS))
        k2.metric("Watchlist channels", len(watch))
        k3.metric("Telegram handles", len(telegram_channels()))
        if watch:
            with st.expander("Watchlist", expanded=False):
                st.dataframe(pd.DataFrame(watch), hide_index=True,
                             use_container_width=True)

        # ── Shared signal store (same file the v3 operator console reads) ──
        SIGNALS_STORE = SCRIPTS_DIR / "outputs" / "social_signals.json"
        st.subheader("Shared signal store")
        st.caption(
            f"`{SIGNALS_STORE}` — written here, read by the v3 operator "
            "console (`streamlit run scripts/app_v3.py`) and its flood map."
        )

        ev_has_window = pd.notna(event["_start"]) and pd.notna(event["_end"])
        fetch_disabled = not ev_has_window
        if not ev_has_window:
            st.info("Selected event has no start/end dates — cannot scope a fetch.")
        if st.button(
            "Fetch all sources for this event → save to store",
            key="sig_fetch", disabled=fetch_disabled,
            help="ReliefWeb · GDELT (bilingual) · Mastodon · Bluesky · RSS — "
                 "windowed to the event dates, Facebook geo-filtered to the "
                 "event bbox when a token is set.",
        ):
            flood_out = {
                "after_start": event["_start"].date().isoformat(),
                "after_end": event["_end"].date().isoformat(),
                "aoi_bbox": {"min_lon": minx, "max_lon": maxx,
                             "min_lat": miny, "max_lat": maxy},
            }
            with st.spinner("Fetching social/news signals…"):
                social = signal_pipeline.aggregate(
                    signal_pipeline.CONFIG, flood_out)
            social["event_id"] = event_id  # provenance for downstream readers
            SIGNALS_STORE.parent.mkdir(parents=True, exist_ok=True)
            SIGNALS_STORE.write_text(
                json.dumps(social, indent=2, default=str), encoding="utf-8")
            st.success(f"{social['n_signals']} signals saved to the store.")

        if SIGNALS_STORE.exists():
            store = json.loads(SIGNALS_STORE.read_text(encoding="utf-8"))
            m1, m2, m3 = st.columns(3)
            m1.metric("Signals in store", store.get("n_signals", 0))
            m2.metric("Window", f"{store.get('window_start', '?')} → "
                                f"{store.get('window_end', '?')}")
            m3.metric("Sources", len(store.get("by_source", {})))
            sig_df = pd.DataFrame(store.get("signals", []))
            if not sig_df.empty:
                show_cols = [c for c in
                             ("date", "source", "title", "publisher", "url")
                             if c in sig_df.columns]
                # Row selection drives the detail pane below (on_select="rerun"
                # reruns the script with the clicked row in .selection.rows).
                sel = st.dataframe(
                    sig_df[show_cols], hide_index=True,
                    use_container_width=True, height=320,
                    on_select="rerun", selection_mode="single-row",
                    key="sig_table",
                    column_config={"url": st.column_config.LinkColumn("url")},
                )
                if sel.selection.rows:
                    row = sig_df.iloc[sel.selection.rows[0]]
                    with st.container(border=True):
                        st.markdown(f"**{row.get('title', '')}**")
                        st.caption(f"{row.get('source', '?')} · "
                                   f"{row.get('date', '?')} · "
                                   f"{row.get('publisher', '')}")
                        if row.get("snippet"):
                            st.write(row["snippet"])
                        if row.get("url"):
                            st.link_button("Open source", row["url"])
        else:
            st.info("Store is empty — fetch above, or run "
                    "`python scripts/app_v3.py --social-only`.")

        st.subheader("Facebook Pages (Graph API)")
        if not os.getenv("META_SYSTEM_USER_TOKEN"):
            st.info(
                "Set `META_SYSTEM_USER_TOKEN` (Business Manager → System User "
                "token) to enable the Pages fetcher. Keyword filter + "
                "rate-limit back-off are already wired (`scripts/app_helpers.py`)."
            )
        else:
            from app_helpers import facebook_page_ids_from_watchlist

            page_ids = facebook_page_ids_from_watchlist()
            if not page_ids:
                st.info(
                    "No `news_page` / `agency_page` rows in the watchlist. "
                    "Run `python scripts/app_v3.py --fb-pages` to print the "
                    "Pages your token manages as ready-to-paste CSV rows."
                )
            elif st.button("Fetch flood-relevant page posts", key="fb_fetch"):
                s_ts = int(pd.Timestamp(event["_start"]).timestamp())
                e_ts = int(pd.Timestamp(event["_end"]).timestamp())
                posts: list[dict] = []
                prog = st.progress(0.0)
                ev_bbox = {"min_lon": minx, "max_lon": maxx,
                           "min_lat": miny, "max_lat": maxy}
                for i, pid in enumerate(page_ids, start=1):
                    try:
                        # Interactive context: cap throttle sleeps so a rate
                        # limit can't stall the Streamlit thread for minutes.
                        posts += fetch_page_posts(pid, s_ts, e_ts, bbox=ev_bbox,
                                                  max_throttle_wait=15)
                    except Exception as e:
                        st.warning(f"{pid}: {e}")
                    prog.progress(i / len(page_ids))
                if posts:
                    pdf = pd.DataFrame(posts)
                    st.dataframe(pdf, hide_index=True, use_container_width=True,
                                 column_config={"url": st.column_config.LinkColumn("url")})
                    st.download_button(
                        "Download CSV", pdf.to_csv(index=False).encode(),
                        f"facebook_{event_id}.csv", "text/csv",
                    )
                else:
                    st.info("No flood-relevant posts in the event window.")

        st.subheader("Telegram (Telethon)")
        if os.getenv("TELEGRAM_API_ID") and os.getenv("TELEGRAM_API_HASH"):
            tg_session = SCRIPTS_DIR / "bd_flood_telegram.session"
            tg_handles = telegram_channels()
            stream_file = SCRIPTS_DIR / "outputs" / "stream_signals.jsonl"
            steps = []
            if not tg_session.exists():
                steps.append("one-time login: `python scripts/app_v3.py "
                             "--telegram-login` (interactive terminal)")
            if not tg_handles:
                steps.append("add `telegram,...` rows to "
                             "`scripts/flood_channels_watchlist.csv`")
            if steps:
                st.info("Credentials detected. Still needed → " +
                        " · ".join(steps))
            else:
                st.success(
                    f"Ready: {len(tg_handles)} channel(s). Batch backfill is "
                    "part of every fetch above; for live streaming run "
                    "`python scripts/bangladesh_flood_signal_stream.py` "
                    "outside Streamlit (appends to the shared store)."
                )
            if stream_file.exists():
                n_lines = sum(1 for _ in stream_file.open(encoding="utf-8"))
                st.caption(f"Stream store: {n_lines} live signal(s) in "
                           f"`{stream_file.name}`.")
        else:
            st.info(
                "Set `TELEGRAM_API_ID` + `TELEGRAM_API_HASH` to enable Telethon "
                "streaming over the watchlist channels."
            )


# ─── Tab 6: Roadmap (placeholders — backends not built yet) ─────────────────

with tab_roadmap:
    st.caption(
        "Planned capabilities, wired as placeholders. Strategy: use Google's "
        "flash-flood model predictions as the **entry point** to constrain the "
        "social-media search space (deeper keyword/channel search at lower API "
        "cost), then use social data as validation/reinforcement for continuous "
        "model adaptation. Precision evaluated on GroundSource (found), recall "
        "on GDACS (missed)."
    )

    with st.expander("🖼️ 2-pass image geolocalisation (DINO-X → Overpass → LM)"):
        st.markdown(
            "Satellite/citizen images (−3d / +3d around the event) with damage "
            "estimation.\n\n"
            "1. **Pass 1** — DINO-X open-set segmentation of OSM-mappable objects "
            "(mosque, bridge, embankment…), then an Overpass feature-combination "
            "query (`overpass_search` in `scripts/app_helpers.py` is ready).\n"
            "2. **Pass 2** — language-model query over candidate locations to "
            "rank and verify."
        )
        st.file_uploader("Upload an image to geolocate (coming soon)",
                         disabled=True, key="ph_geoloc")

    with st.expander("📻 Radio monitoring (Bangladesh Betar · BCRA)"):
        st.markdown(
            "Keyword-identification trigger on live streams + transcript with "
            "event tags (e.g. *Person X looking for food at Y*). Sources: "
            "Bangladesh Betar, Bangladesh Community Radio Association (BCRA)."
        )
        st.text_input("Trigger keywords (BN/EN)", value="বন্যা, ত্রাণ, উদ্ধার",
                      disabled=True, key="ph_radio")

    with st.expander("🔎 Multimodal semantic search (reports · images · videos)"):
        st.markdown(
            "One query across all modalities, e.g. *“flood under a bridge”* — "
            "DMRetriever embeddings for text, joint image/video embedding for "
            "media, fused ranking."
        )
        st.text_input("Semantic query (coming soon)", value="flood under a bridge",
                      disabled=True, key="ph_msearch")

# end of app_v2.py
