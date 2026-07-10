"""Event Browser for the DMRetriever spatiotemporal pipeline.

Reads flood events from a GeoPackage, lets you pick one, and shows the
per-event outputs that `pipeline/batch.py` writes back into the same gpkg:
floods_hydrology, floods_weather, floods_gdelt_doc, floods_run_meta.

If an event has no rows yet for a given skill, you can trigger the batch
pipeline for that single event from the sidebar.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import numpy as np
from pandas.api.types import is_period_dtype, is_timedelta64_dtype

import geopandas as gpd
import pandas as pd
import psutil
import pyogrio
import streamlit as st

from pipeline.sources import google_flood as gf
from pipeline.sources import sentinel2 as s2
from pipeline.sources import streetview as sv

STATE_FILE = Path(__file__).resolve().parent / ".batch_state.json"
LOG_DIR = Path(__file__).resolve().parent / "batch_logs"
CONFIG_DIR = Path(__file__).resolve().parent / "config"

# Cross-project SAR (Earth Engine) flood mapping. The SAR pipeline lives in the
# FLOOD_BENGLADESH project; we shell out to its run_sar.py per event and overlay
# the resulting flood extent on the kepler map. Override the location / Python
# interpreter (the one with earthengine-api installed) via env vars.
SAR_PIPELINE_DIR = Path(
    os.getenv("SAR_PIPELINE_DIR",
              str(Path(__file__).resolve().parent / "scripts"))
)
SAR_PYTHON = os.getenv("SAR_PYTHON", sys.executable)
SAR_OUT_DIR = Path(__file__).resolve().parent / "data" / "sar"


def sanitize_dataframe_for_json(df: pd.DataFrame) -> pd.DataFrame:
    """Convert non-JSON-serializable values (datetime, period, timedelta, etc.)
    to strings so kepler.gl's JSON serializer doesn't choke."""
    out = df.copy()
    out = out.reset_index(drop=True)
    out.columns = out.columns.map(str)

    # Datetime columns → ISO 8601 with millisecond precision
    for col in out.select_dtypes(include=["datetime64[ns]"]).columns:
        dt = pd.to_datetime(out[col], errors="coerce")
        iso = dt.dt.strftime("%Y-%m-%dT%H:%M:%S.%f").str.slice(0, 23)
        out[col] = iso.where(dt.notna(), None)

    for col in list(out.columns):
        try:
            if is_period_dtype(out[col]) or is_timedelta64_dtype(out[col]):
                out[col] = out[col].astype(str)
        except Exception:
            pass

    # Object columns: convert date/time-like Python objects
    def _coerce(x):
        try:
            if pd.isna(x):
                return None
        except Exception:
            pass
        if isinstance(x, pd.Timestamp):
            return x.strftime("%Y-%m-%d %H:%M:%S")
        if isinstance(x, (_dt.datetime, _dt.date)):
            return x.isoformat()
        if isinstance(x, _dt.time):
            return x.strftime("%H:%M:%S")
        return x

    for col in out.select_dtypes(include=["object"]).columns:
        try:
            out[col] = out[col].map(_coerce)
        except Exception:
            out[col] = out[col].apply(_coerce)

    # Last sweep for any datetime-unit dtype that slipped through
    for col in list(out.columns):
        try:
            if np.issubdtype(out[col].dtype, np.datetime64):
                out[col] = pd.to_datetime(out[col], errors="coerce").dt.strftime(
                    "%Y-%m-%d %H:%M:%S"
                )
        except Exception:
            pass

    return out

DEFAULT_GPKG = os.getenv(
    "DASHBOARD_GPKG",
    str(Path(__file__).resolve().parent / "data" / "Bangladesh_Floods.gpkg"),
)
EVENT_ID_CANDIDATES = ("fid",)  # only `fid` is per-row unique in this gpkg
SKILL_TABLES = {
    "omflood": "floods_hydrology",
    "omhist": "floods_weather",
    "doc": "floods_gdelt_doc",
    "youtube": "floods_youtube",
    "gkg": "floods_gkg",
    "events": "floods_events",
    "osm": "floods_osm",
}

# Admin-boundary GeoJSONs, derived from data/bangladesh.geojson (544 upazila
# polygons) by scripts/build_admin_geojson.py. Env vars override the defaults.
DATA_DIR = Path(__file__).resolve().parent / "data"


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
    return Path(os.getenv(
        "FLOOD_EXTENT_GEOJSON",
        Path(__file__).resolve().parent / "scripts" / "outputs"
        / "flood_extent.geojson",
    ))


@st.cache_data(show_spinner="Loading boundaries…")
def load_geojson_gdf(path_str: str, mtime: float) -> gpd.GeoDataFrame:
    _ = mtime  # cache key only
    g = gpd.read_file(path_str)
    if g.crs is None:
        g.set_crs(4326, inplace=True)
    elif g.crs.to_epsg() != 4326:
        g = g.to_crs(4326)
    return g


st.set_page_config(page_title="Floods Event Browser", layout="wide")
st.title("Floods Event Browser")


@st.cache_data(show_spinner="Loading events from gpkg…")
def load_events(gpkg_path: str, layer: str, mtime: float) -> gpd.GeoDataFrame:
    _ = mtime  # cache key only
    gdf = pyogrio.read_dataframe(gpkg_path, layer=layer, fid_as_index=True).reset_index()
    if "fid" not in gdf.columns and "index" in gdf.columns:
        gdf = gdf.rename(columns={"index": "fid"})
    if gdf.crs is None:
        gdf.set_crs(4326, inplace=True)
    elif gdf.crs.to_epsg() != 4326:
        gdf = gdf.to_crs(4326)
    gdf["_start"] = pd.to_datetime(gdf["start_date"], errors="coerce")
    gdf["_end"] = pd.to_datetime(gdf["end_date"], errors="coerce")
    return gdf


@st.cache_data(show_spinner=False)
def list_layers(gpkg_path: str, mtime: float) -> list[str]:
    _ = mtime
    return [str(name) for name, _gt in pyogrio.list_layers(gpkg_path)]


def _event_id_col(gdf: gpd.GeoDataFrame) -> str:
    for col in EVENT_ID_CANDIDATES:
        if col in gdf.columns:
            return col
    raise ValueError(f"No id column found among {EVENT_ID_CANDIDATES}")


def _event_label(row: pd.Series) -> str:
    name = ""
    for c in ("NAME_4", "NAME_3", "NAME_2", "NAME_1"):
        v = row.get(c)
        if isinstance(v, str) and v.strip():
            name = v.strip()
            break
    start = row.get("_start")
    end = row.get("_end")
    win = (
        f"{start.date()}..{end.date()}"
        if pd.notna(start) and pd.notna(end)
        else "?"
    )
    return f"{row.get('id', row.name)} — {name} — {win}"


def read_table(gpkg_path: str, table: str, event_id: str) -> pd.DataFrame:
    if not Path(gpkg_path).exists():
        return pd.DataFrame()
    try:
        with sqlite3.connect(gpkg_path) as con:
            return pd.read_sql(
                f'SELECT * FROM "{table}" WHERE event_id = ?',
                con,
                params=(event_id,),
            )
    except (sqlite3.OperationalError, pd.errors.DatabaseError):
        return pd.DataFrame()


# ─── Background batch lifecycle ───────────────────────────────────────────


def read_batch_state() -> Optional[dict]:
    if not STATE_FILE.exists():
        return None
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def clear_batch_state() -> None:
    state = read_batch_state()
    if state:
        for key in ("log_path", "ids_path"):
            p = state.get(key)
            if p:
                try:
                    Path(p).unlink(missing_ok=True)
                except OSError:
                    pass
    STATE_FILE.unlink(missing_ok=True)


def is_pid_alive(pid: int) -> bool:
    try:
        p = psutil.Process(pid)
        return p.is_running() and p.status() != psutil.STATUS_ZOMBIE
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return False


def stop_batch(pid: int) -> None:
    try:
        p = psutil.Process(pid)
        for child in p.children(recursive=True):
            try:
                child.terminate()
            except psutil.NoSuchProcess:
                pass
        p.terminate()
        try:
            p.wait(timeout=5)
        except psutil.TimeoutExpired:
            p.kill()
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        pass


def cache_suffix_from_quick_pick(quick_pick: str) -> Optional[str]:
    """Map sidebar 'Monsoon YYYY' to a filename suffix; Custom → None."""
    if not quick_pick or quick_pick == "Custom":
        return None
    parts = quick_pick.split()
    if len(parts) >= 2 and parts[-1].isdigit():
        return f"monsoon_{parts[-1]}"
    return None


def load_cached_events_into_gpkg(gpkg_path: str, csv_path: Path) -> int:
    """Replace floods_events rows for the cached event_ids with rows from CSV.
    Strips metadata-merge columns (NAME_*, start_date, end_date, area_km2) so
    the table schema matches a fresh `events` skill run. Returns rows loaded."""
    df = pd.read_csv(csv_path)
    if df.empty or "event_id" not in df.columns:
        return 0
    drop_cols = [c for c in (
        "start_date", "end_date", "area_km2",
        "NAME_1", "NAME_2", "NAME_3", "NAME_4",
    ) if c in df.columns]
    df = df.drop(columns=drop_cols)
    df["event_id"] = df["event_id"].astype(str)
    with sqlite3.connect(gpkg_path) as conn:
        # Replace all rows touching the cached event_ids; non-cached events
        # stay intact.
        ids = tuple(df["event_id"].unique().tolist())
        if ids:
            placeholders = ",".join("?" * len(ids))
            try:
                conn.execute(
                    f"DELETE FROM floods_events WHERE event_id IN ({placeholders})",
                    ids,
                )
            except sqlite3.OperationalError:
                pass  # table doesn't exist yet — to_sql will create it
        df.to_sql("floods_events", conn, if_exists="append", index=False)
        # Register in gpkg_contents so QGIS sees the table.
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        conn.execute(
            "INSERT OR REPLACE INTO gpkg_contents "
            "(table_name, data_type, identifier, description, last_change, "
            " min_x, min_y, max_x, max_y, srs_id) "
            "VALUES (?, 'attributes', ?, '', ?, NULL, NULL, NULL, NULL, NULL)",
            ("floods_events", "floods_events", now),
        )
        conn.commit()
    return len(df)


def start_batch(
    gpkg_path: str,
    layer: str,
    skills: list[str],
    *,
    event_ids: Optional[list[str]] = None,
    min_date: Optional[str] = None,
    max_date: Optional[str] = None,
    rerank: bool = False,
    label: str = "",
    n_events: int = 0,
    events_csv: Optional[str] = None,
    buffer_km: float = 0.0,
    cache_suffix: Optional[str] = None,
    bilingual: bool = True,
) -> dict:
    """Launch pipeline.batch detached; persist state file; return state dict."""
    if read_batch_state() and is_pid_alive(read_batch_state().get("pid", 0)):
        raise RuntimeError("A batch is already running. Stop it first.")

    LOG_DIR.mkdir(exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    log_path = LOG_DIR / f"batch_{ts}.log"

    cmd = [
        sys.executable, "-u", "-m", "pipeline.batch",
        "--gpkg", gpkg_path,
        "--layer", layer,
        "--skills", ",".join(skills),
    ]
    if min_date:
        cmd.extend(["--min-date", min_date])
    if max_date:
        cmd.extend(["--max-date", max_date])
    ids_path: Optional[Path] = None
    if event_ids:
        f = tempfile.NamedTemporaryFile(
            mode="w", suffix=".txt", delete=False, encoding="utf-8",
            dir=str(LOG_DIR),
        )
        f.write("\n".join(str(x) for x in event_ids))
        f.close()
        ids_path = Path(f.name)
        cmd.extend(["--event-ids-file", str(ids_path)])
    if rerank:
        cmd.append("--rerank")
    if not bilingual:
        cmd.append("--no-bilingual")
    if events_csv:
        cmd.extend(["--events-csv", events_csv])
    if buffer_km and buffer_km > 0:
        cmd.extend(["--buffer-km", str(buffer_km)])
    # Always emit joined CSVs under ./data/ so the user gets flat files
    # alongside the gpkg tables.
    data_dir = Path(__file__).resolve().parent / "data"
    cmd.extend(["--export-csv-dir", str(data_dir)])
    if cache_suffix:
        cmd.extend(["--cache-suffix", cache_suffix])

    log_fh = open(log_path, "w", encoding="utf-8", errors="replace")
    log_fh.write(f"$ {' '.join(cmd)}\n")
    log_fh.flush()

    creationflags = 0
    if sys.platform == "win32":
        creationflags = (
            subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        )

    # Promote selected Streamlit secrets into the subprocess env — the batch
    # runs detached and cannot read st.secrets directly.
    extra_env: dict[str, str] = {}
    try:
        for k in ("YOUTUBE_API_KEY", "GCP_PROJECT_ID", "TRANSCRIPT_API_KEY"):
            if k in st.secrets and not os.environ.get(k):
                extra_env[k] = str(st.secrets[k])
    except Exception:
        # No secrets.toml or read error — fall back to os.environ alone.
        pass

    proc = subprocess.Popen(
        cmd,
        stdout=log_fh,
        stderr=subprocess.STDOUT,
        cwd=str(Path(__file__).resolve().parent),
        env={**os.environ, "PYTHONIOENCODING": "utf-8", **extra_env},
        creationflags=creationflags,
        start_new_session=(sys.platform != "win32"),
    )
    log_fh.close()  # subprocess keeps its own fd

    state = {
        "pid": proc.pid,
        "log_path": str(log_path),
        "ids_path": str(ids_path) if ids_path else None,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "label": label,
        "n_events": n_events,
        "skills": skills,
        "cmd": cmd,
    }
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")
    return state


def tail_log(path: str, max_lines: int = 50) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
        return "".join(lines[-max_lines:]) or "(no output yet)"
    except OSError:
        return "(log not readable)"


_PROGRESS_RE = __import__("re").compile(r"\[progress (\d+)/(\d+)\]")


def latest_progress(path: str) -> Optional[tuple[int, int]]:
    """Scan the log for the most recent [progress i/n] line."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return None
    matches = _PROGRESS_RE.findall(text)
    if not matches:
        return None
    i, n = matches[-1]
    return int(i), int(n)


# ─── Google Flood Forecasting (Flood Hub) ──────────────────────────────────


def google_flood_key() -> Optional[str]:
    """Read GOOGLE_FLOOD_API_KEY from st.secrets, falling back to env."""
    try:
        if "GOOGLE_FLOOD_API_KEY" in st.secrets:
            v = str(st.secrets["GOOGLE_FLOOD_API_KEY"]).strip()
            if v and v != "REPLACE_ME":
                return v
    except Exception:
        pass
    v = os.environ.get("GOOGLE_FLOOD_API_KEY", "").strip()
    return v or None


def google_maps_key() -> Optional[str]:
    """GOOGLE_MAPS_API_KEY (Street View / Maps Embed) from secrets/env, falling
    back to the Flood Hub key since they're usually the same Cloud project. The
    Street View Static API + Maps Embed API must be enabled on that project."""
    try:
        if "GOOGLE_MAPS_API_KEY" in st.secrets:
            v = str(st.secrets["GOOGLE_MAPS_API_KEY"]).strip()
            if v and v != "REPLACE_ME":
                return v
    except Exception:
        pass
    v = os.environ.get("GOOGLE_MAPS_API_KEY", "").strip()
    return v or google_flood_key()


@st.cache_data(ttl=300, show_spinner="Fetching live flood status…")
def fetch_flood_status(
    api_key: str,
    region_code: Optional[str],
    loop_bounds: Optional[tuple],
    include_non_verified: bool,
) -> list[dict]:
    """floodStatus.searchLatestFloodStatusByArea → flat rows. Cached 5 min so
    the auto-refresh fragment pulls fresh data on each tick but in-tick reruns
    reuse the result."""
    loop = gf.loop_from_bounds(*loop_bounds) if loop_bounds else None
    statuses = gf.search_latest_flood_status_by_area(
        api_key,
        region_code=region_code,
        loop=loop,
        include_non_quality_verified=include_non_verified,
    )
    return [gf.flood_status_to_row(s) for s in statuses]


@st.cache_data(ttl=300, show_spinner=False)
def fetch_gauge_forecasts(api_key: str, gauge_ids: tuple) -> dict:
    """gauges.queryGaugeForecasts for a tuple of gauge ids (hashable cache key)."""
    return gf.query_gauge_forecasts(api_key, list(gauge_ids))


@st.cache_data(ttl=900, show_spinner=False)
def fetch_polygon_rings(api_key: str, polygon_id: str) -> list:
    """serializedPolygons.get → list of (lat, lon) rings, cached 15 min."""
    data = gf.get_serialized_polygon(api_key, polygon_id)
    return gf.kml_to_rings(data.get("kml", ""))


@st.cache_data(ttl=900, show_spinner=False)
def fetch_gauge_meta(api_key: str, gauge_id: str) -> dict:
    """gauges.get → gauge metadata, cached 15 min."""
    return gf.get_gauge(api_key, gauge_id)


@st.cache_data(ttl=900, show_spinner=False)
def fetch_gauge_model(api_key: str, gauge_id: str) -> dict:
    """gaugeModels.get → flood thresholds + value unit, cached 15 min. The gauge
    id doubles as the model path id (confirmed against the live API)."""
    return gf.get_gauge_model(api_key, gauge_id)


# Google Flood Hub GaugeValueUnit enum → human y-axis label.
GAUGE_UNIT_LABELS = {
    "CUBIC_METERS_PER_SECOND": "Discharge (m³/s)",
    "METERS": "Stage (m)",
    "GAUGE_VALUE_UNIT_UNSPECIFIED": "Value",
}

# Threshold field → (label, color). Colors reuse the severity palette so the
# forecast chart's danger line is the same red as that gauge's map marker.
_THRESHOLD_STYLE = (
    ("warningLevel", "Warning", gf.SEVERITY_COLORS["ABOVE_NORMAL"]),
    ("dangerLevel", "Danger", gf.SEVERITY_COLORS["SEVERE"]),
    ("extremeDangerLevel", "Extreme", gf.SEVERITY_COLORS["EXTREME"]),
)


def forecast_threshold_chart(fcdf: pd.DataFrame, thresholds: dict, unit_label: str):
    """Altair forecast line + horizontal warning/danger/extreme rules.

    `fcdf` has `time` (datetime) and `value` (float). Thresholds absent from the
    model are simply skipped. The shared y-scale auto-expands to include any
    threshold above the forecast so you can see how much headroom remains."""
    import altair as alt

    line = (
        alt.Chart(fcdf)
        .mark_line(point=True, color="#2563eb")
        .encode(
            x=alt.X("time:T", title=None),
            y=alt.Y("value:Q", title=unit_label),
            tooltip=[
                alt.Tooltip("time:T", title="time"),
                alt.Tooltip("value:Q", title=unit_label, format=".1f"),
            ],
        )
    )
    layers = [line]
    for key, label, color in _THRESHOLD_STYLE:
        lvl = (thresholds or {}).get(key)
        if lvl is None:
            continue
        rdf = pd.DataFrame({"y": [float(lvl)], "label": [f"{label} ({lvl:.0f})"]})
        layers.append(
            alt.Chart(rdf).mark_rule(color=color, strokeDash=[6, 4], size=1.5)
            .encode(y="y:Q")
        )
        layers.append(
            alt.Chart(rdf).mark_text(
                color=color, align="left", baseline="bottom",
                dx=4, dy=-2, fontSize=11,
            ).encode(y="y:Q", x=alt.value(4), text="label:N")
        )
    return alt.layer(*layers).properties(height=320).interactive()


@st.cache_data(ttl=300, show_spinner="Fetching flash floods…")
def fetch_flash_floods(api_key: str, country_codes: tuple) -> list[dict]:
    """flashFloods.search → flat rows (geometry kept as polygon ids)."""
    evs = gf.search_flash_floods(
        api_key, country_codes=list(country_codes) if country_codes else None
    )
    return [gf.flash_flood_to_row(e) for e in evs]


@st.cache_data(ttl=300, show_spinner="Fetching significant events…")
def fetch_significant_events(api_key: str) -> list[dict]:
    """significantEvents.search → flat rows (geometry via eventPolygonId)."""
    evs = gf.search_significant_events(api_key)
    return [gf.significant_event_to_row(e) for e in evs]


@st.cache_data(ttl=900, show_spinner=False)
def fetch_polygon_shape(api_key: str, polygon_id: str):
    """serializedPolygons.get → a shapely (Multi)Polygon in lon/lat, cached."""
    from shapely.geometry import MultiPolygon, Polygon

    rings = gf.kml_to_rings(
        gf.get_serialized_polygon(api_key, polygon_id).get("kml", "")
    )
    polys = [
        Polygon([(lon, lat) for lat, lon in ring])
        for ring in rings
        if len(ring) >= 3
    ]
    if not polys:
        return None
    return polys[0] if len(polys) == 1 else MultiPolygon(polys)


def run_sar_for_event(
    event_id: str,
    bbox: tuple[float, float, float, float],
    start_date,
    end_date,
    *,
    mock: bool = False,
    ee_project: Optional[str] = None,
    timeout: int = 1800,
) -> dict:
    """Shell out to the FLOOD_BENGLADESH SAR pipeline (run_sar.py) for one event.

    Derives a pre-event reference window (start-30d .. start-7d) and an
    after-window (event start .. end), runs Earth Engine SAR change detection,
    and returns the parsed JSON summary (with `flood_extent` = path to the
    written GeoJSON). `mock=True` skips Earth Engine for wiring tests.
    """
    from datetime import timedelta

    script = SAR_PIPELINE_DIR / "run_sar.py"
    if not script.exists():
        raise RuntimeError(
            f"run_sar.py not found at {script}. Set SAR_PIPELINE_DIR to the "
            "FLOOD_BENGLADESH/scripts directory."
        )
    minx, miny, maxx, maxy = (float(b) for b in bbox)
    start = pd.to_datetime(start_date)
    end = pd.to_datetime(end_date)
    if pd.isna(start) or pd.isna(end):
        raise RuntimeError("event has unparseable start/end dates")
    out_dir = SAR_OUT_DIR / str(event_id)
    cmd = [
        SAR_PYTHON, str(script),
        "--bbox", str(minx), str(miny), str(maxx), str(maxy),
        "--before-start", (start - timedelta(days=30)).date().isoformat(),
        "--before-end", (start - timedelta(days=7)).date().isoformat(),
        "--after-start", start.date().isoformat(),
        "--after-end", end.date().isoformat(),
        "--out-dir", str(out_dir),
    ]
    if ee_project:
        cmd.extend(["--ee-project", ee_project])
    if mock:
        cmd.append("--mock")
    proc = subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=str(SAR_PIPELINE_DIR), timeout=timeout,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"run_sar exit {proc.returncode}: {(proc.stderr or '')[-800:]}"
        )
    lines = [ln for ln in (proc.stdout or "").splitlines() if ln.strip()]
    if not lines:
        raise RuntimeError(f"run_sar produced no output. stderr: {proc.stderr[-400:]}")
    return json.loads(lines[-1])


def flood_legend_html() -> str:
    """Floating severity legend for the folium map."""
    items = "".join(
        f'<div style="margin:2px 0;"><span style="display:inline-block;'
        f'width:12px;height:12px;border-radius:50%;background:{gf.SEVERITY_COLORS[s]};'
        f'margin-right:6px;"></span>{s.replace("_"," ").title()}</div>'
        for s in ("EXTREME", "SEVERE", "ABOVE_NORMAL", "NO_FLOODING", "UNKNOWN")
    )
    return (
        '<div style="position:fixed;bottom:24px;left:24px;z-index:9999;'
        'background:rgba(255,255,255,0.92);padding:8px 10px;border-radius:6px;'
        'box-shadow:0 1px 4px rgba(0,0,0,0.3);font-size:12px;color:#111;">'
        '<b>Flood severity</b>' + items + '</div>'
    )


# ─── Sidebar ──────────────────────────────────────────────────────────────

with st.sidebar:
    st.subheader("Data source")
    gpkg_path = st.text_input("GeoPackage path", value=DEFAULT_GPKG)
    if not Path(gpkg_path).exists():
        st.error("File not found.")
        st.stop()
    mtime = Path(gpkg_path).stat().st_mtime
    layers = list_layers(gpkg_path, mtime)
    layer = st.selectbox("Layer", layers, index=0)

    gdf = load_events(gpkg_path, layer, mtime)
    id_col = _event_id_col(gdf)

    st.subheader("Filters")
    min_d = pd.to_datetime(gdf["_start"].min()).date() if gdf["_start"].notna().any() else None
    max_d = pd.to_datetime(gdf["_end"].max()).date() if gdf["_end"].notna().any() else None

    # Bangladesh SW monsoon ≈ June 1 → October 31 (flood-relevant window).
    from datetime import date as _date
    MONSOON_START_MMDD = (6, 1)
    MONSOON_END_MMDD = (10, 31)
    quick_options = ["Custom"] + [
        f"Monsoon {y}" for y in (2023, 2024, 2025, 2026)
        if (min_d is None or _date(y, *MONSOON_END_MMDD) >= min_d)
        and (max_d is None or _date(y, *MONSOON_START_MMDD) <= max_d)
    ]
    quick_pick = st.radio(
        "Quick range",
        quick_options,
        horizontal=True,
        help="Monsoon = Jun 1 → Oct 31 (Bangladesh SW monsoon, flood-relevant window).",
    )
    if quick_pick == "Custom":
        date_range = st.date_input(
            "Event window overlaps",
            value=(max(min_d, pd.Timestamp("2024-01-01").date()) if min_d else min_d, max_d),
            min_value=min_d,
            max_value=max_d,
        )
    else:
        year = int(quick_pick.split()[-1])
        d0 = max(_date(year, *MONSOON_START_MMDD), min_d) if min_d else _date(year, *MONSOON_START_MMDD)
        d1 = min(_date(year, *MONSOON_END_MMDD), max_d) if max_d else _date(year, *MONSOON_END_MMDD)
        date_range = (d0, d1)
        st.caption(f"Monsoon {year}: **{d0} → {d1}**")
    # Hierarchical admin filters — each multiselect's options are narrowed by
    # selections at coarser levels (Division → District → Upazila).
    with st.expander("Admin filters", expanded=False):
        sub = gdf
        admin_sel: dict[str, list[str]] = {}
        for col, label_text in (
            ("NAME_1", "Division (NAME_1)"),
            ("NAME_2", "District / older (NAME_2)"),
            ("NAME_3", "District (NAME_3)"),
            ("NAME_4", "Upazila / Subdistrict (NAME_4)"),
        ):
            if col not in sub.columns:
                continue
            opts = sorted(x for x in sub[col].dropna().unique() if str(x).strip())
            sel = st.multiselect(label_text, opts, key=f"admin_sel_{col}")
            admin_sel[col] = sel
            if sel:
                sub = sub[sub[col].isin(sel)]
    name_filter = any(admin_sel.values())  # truthy iff any admin level filters

    mask = pd.Series(True, index=gdf.index)
    if isinstance(date_range, tuple) and len(date_range) == 2 and all(date_range):
        d0, d1 = pd.Timestamp(date_range[0]), pd.Timestamp(date_range[1])
        mask &= gdf["_end"] >= d0
        mask &= gdf["_start"] <= d1
    for col, sel in admin_sel.items():
        if sel:
            mask &= gdf[col].isin(sel)

    filtered_all = gdf[mask].copy()
    n_match = len(filtered_all)

    if n_match == 0:
        st.warning("No events match current filters.")
        st.stop()

    # Slider scales with the filtered set (no point offering 2000 when 50 match,
    # or capping at 2000 when 50k match).
    if n_match <= 20:
        list_cap = n_match
        st.caption(f"{n_match:,} events match (showing all).")
    else:
        slider_step = max(1, n_match // 100)
        list_cap = st.slider(
            "Max events in picker",
            min_value=20,
            max_value=n_match,
            value=n_match,  # default = all matching events
            step=slider_step,
            help=f"Up to {n_match:,} events match the current filters.",
        )
        st.caption(f"{n_match:,} events match (picker shows first {list_cap:,}).")
    filtered = filtered_all.head(list_cap)

    labels = filtered.apply(_event_label, axis=1)
    selected_label = st.selectbox("Event", labels.tolist())
    sel_idx = labels[labels == selected_label].index[0]
    event = filtered.loc[sel_idx]
    event_id = str(event[id_col])

    st.subheader("Run pipeline")
    run_skills = st.multiselect(
        "Skills to run",
        list(SKILL_TABLES.keys()),
        default=["omflood", "omhist", "doc"],
    )
    use_rerank = st.checkbox("DMRetriever rerank (DOC only)", value=False)
    use_bilingual = st.checkbox(
        "Bilingual (Bangla) queries — DOC + YouTube",
        value=True,
        help="Expand flood term and place name into English+Bangla so "
             "Bangla-only news/videos aren't missed. Affects the `doc` and "
             "`youtube` skills.",
    )

    needs_events = "events" in run_skills or "gkg" in run_skills
    events_csv_path = ""
    buffer_km_val = 0.0
    if needs_events:
        default_csv = str(
            Path(__file__).resolve().parent / "data" / "flood_2020_2025.csv"
        )
        events_csv_path = st.text_input(
            "Local CSV for `events` skill (leave blank → use BigQuery)",
            value=default_csv if Path(default_csv).exists() else "",
            help="Must include ActionGeo_Lat / ActionGeo_Long. BigQuery path "
                 "requires $GCP_PROJECT_ID set in the environment.",
        )
        buffer_km_val = st.number_input(
            "Polygon buffer (km)",
            min_value=0.0, max_value=200.0, value=20.0, step=5.0,
            help="Dilate event polygons by N km before geo filter. Use 10–25 "
                 "for sub-km upazila polygons against GDELT city-centroid geocoding.",
        )

    n_all = len(filtered_all)
    est_sec = n_all * len(run_skills) * 3  # rough: ~3s/event/skill
    est_label = (
        f"{est_sec // 3600}h{(est_sec % 3600) // 60}m" if est_sec >= 3600
        else f"{est_sec // 60}m" if est_sec >= 60
        else f"{est_sec}s"
    )

    _state = read_batch_state()
    batch_busy = bool(_state and is_pid_alive(_state.get("pid", 0)))

    run_one = st.button(
        "Run pipeline for selected event",
        use_container_width=True,
        disabled=batch_busy or not run_skills,
    )
    run_all = st.button(
        f"Run pipeline for ALL {n_all:,} filtered events (≈{est_label})"
        if n_all else "Run pipeline for ALL filtered events",
        type="primary",
        use_container_width=True,
        disabled=batch_busy or (not run_skills) or n_all == 0,
        help=(
            "Runs detached in the background — UI stays responsive and the "
            "batch survives page reloads. Routes via --event-ids-file when a "
            "name filter is active, otherwise via --min-date/--max-date."
        ),
    )
    if batch_busy:
        st.caption("⏳ Batch running — see status panel in main area.")

# ─── Main ─────────────────────────────────────────────────────────────────

geom = event.geometry
minx, miny, maxx, maxy = geom.bounds
# Bounds midpoint avoids the "centroid in geographic CRS" warning — fine for
# map-centering at country scale (sub-km error vs. exact ellipsoidal centroid).
cen_x, cen_y = (minx + maxx) / 2, (miny + maxy) / 2
admin = " > ".join(
    [str(event.get(c, "")) for c in ("NAME_1", "NAME_2", "NAME_3", "NAME_4") if event.get(c)]
)

c1, c2, c3, c4 = st.columns(4)
c1.metric("Event id", event_id)
c2.metric("Admin", admin or "—")
c3.metric(
    "Window",
    f"{event['_start'].date() if pd.notna(event['_start']) else '?'} → "
    f"{event['_end'].date() if pd.notna(event['_end']) else '?'}",
)
c4.metric("Area (km²)", f"{event.get('area_km2', float('nan')):.1f}")

if run_one or run_all:
    if run_one:
        ids_to_run: Optional[list[str]] = [event_id]
        min_d_arg = max_d_arg = None
        n_target = 1
        label = f"event {event_id}"
        active_cache_suffix: Optional[str] = None  # per-event runs never cache
    else:
        n_target = n_all
        if not name_filter and isinstance(date_range, tuple) and len(date_range) == 2 and all(date_range):
            ids_to_run = None
            min_d_arg = date_range[0].isoformat()
            max_d_arg = date_range[1].isoformat()
        else:
            ids_to_run = [str(x) for x in filtered_all["fid"].tolist()]
            min_d_arg = max_d_arg = None
        label = f"{n_target:,} filtered events"
        # Cache key only valid when no admin filter narrows the event set.
        active_cache_suffix = (
            None if name_filter else cache_suffix_from_quick_pick(quick_pick)
        )

    # Cache hit path: if events is the only requested skill (or sole expensive
    # one) AND a cached CSV exists for the picked monsoon, load it directly
    # instead of running the subprocess.
    skills_to_run = list(run_skills)
    if (
        active_cache_suffix
        and "events" in skills_to_run
        and run_all  # never use cache for single-event clicks
    ):
        cache_csv = Path(__file__).resolve().parent / "data" / f"joined_floods_events_{active_cache_suffix}.csv"
        if cache_csv.exists():
            try:
                n_loaded = load_cached_events_into_gpkg(gpkg_path, cache_csv)
                st.success(
                    f"Loaded {n_loaded:,} cached `events` rows from "
                    f"`{cache_csv.name}` (no recompute)."
                )
                skills_to_run = [s for s in skills_to_run if s != "events"]
                st.cache_data.clear()
            except Exception as e:
                st.warning(f"Cache load failed, falling back to recompute: {e}")

    if not skills_to_run:
        st.info("All requested skills were satisfied from cache — nothing to run.")
    else:
        try:
            start_batch(
                gpkg_path, layer, skills_to_run,
                event_ids=ids_to_run, min_date=min_d_arg, max_date=max_d_arg,
                rerank=use_rerank, label=label, n_events=n_target,
                events_csv=(events_csv_path or None) if needs_events else None,
                buffer_km=buffer_km_val if needs_events else 0.0,
                cache_suffix=active_cache_suffix,
                bilingual=use_bilingual,
            )
            st.rerun()
        except RuntimeError as e:
            st.error(str(e))


@st.fragment(run_every=2)
def batch_status_panel() -> None:
    state = read_batch_state()
    if not state:
        return
    pid = state.get("pid", 0)
    alive = is_pid_alive(pid)
    started = datetime.fromisoformat(state["started_at"])
    elapsed = datetime.now(timezone.utc) - started
    elapsed_str = str(elapsed).split(".")[0]

    if alive:
        st.info(
            f"⏳ **Batch running** — {state.get('label', '?')} · "
            f"skills: `{','.join(state.get('skills', []))}` · "
            f"elapsed: **{elapsed_str}** · pid: {pid}"
        )
    else:
        st.success(
            f"{state.get('label', '?')} · "
            f"ran for {elapsed_str}"
        )

    progress = latest_progress(state["log_path"])
    if progress:
        i, n = progress
        frac = i / n if n else 0.0
        if alive and n:
            rate = i / max(elapsed.total_seconds(), 1)
            eta_sec = int((n - i) / rate) if rate > 0 else 0
            eta = (
                f"{eta_sec // 3600}h{(eta_sec % 3600) // 60}m" if eta_sec >= 3600
                else f"{eta_sec // 60}m{eta_sec % 60}s" if eta_sec >= 60
                else f"{eta_sec}s"
            )
            st.progress(frac, text=f"Event {i:,} / {n:,} · ETA ≈ {eta}")
        else:
            st.progress(frac, text=f"Event {i:,} / {n:,}")

    col_a, col_b = st.columns([1, 1])
    if alive:
        if col_a.button("⛔ Stop batch", key="stop_batch"):
            stop_batch(pid)
            st.rerun()
    else:
        if col_a.button("Dismiss & refresh data", key="dismiss_batch", type="primary"):
            clear_batch_state()
            st.cache_data.clear()
            st.rerun()

    with st.expander("Live log", expanded=False):
        st.code(tail_log(state["log_path"], max_lines=40), language="text")


batch_status_panel()

(
    tab_map,
    tab_flood,
    tab_hydro,
    tab_weather,
    tab_doc,
    tab_youtube,
    tab_osm,
    tab_meta,
) = st.tabs(
    [
        "Spatio-temporal map",
        "Flood Hub (live)",
        "Hydrology",
        "Weather",
        "GDELT articles",
        "YouTube",
        "OSM landmarks",
        "Runs",
    ]
)


def _expand_to_daily_features(
    gdf: gpd.GeoDataFrame, selected_fid, max_days_per_event: int = 60
) -> list[dict]:
    """One feature per (event, day in [start, end]) so a daily time-slider
    shows the polygons that were active on each date."""
    features: list[dict] = []
    for _, r in gdf.iterrows():
        s, e = r["_start"], r["_end"]
        if pd.isna(s) or pd.isna(e):
            continue
        days = pd.date_range(s.normalize(), e.normalize(), freq="D")
        if len(days) > max_days_per_event:
            days = days[:max_days_per_event]
        is_sel = r["fid"] == selected_fid
        color = "#ef4444" if is_sel else "#1e90ff"
        admin = next(
            (str(r.get(c)) for c in ("NAME_4", "NAME_3", "NAME_2", "NAME_1") if r.get(c)),
            "",
        )
        geom_geojson = gpd.GeoSeries([r.geometry], crs=4326).__geo_interface__[
            "features"
        ][0]["geometry"]
        for d in days:
            features.append(
                {
                    "type": "Feature",
                    "geometry": geom_geojson,
                    "properties": {
                        "time": d.strftime("%Y-%m-%dT00:00:00"),
                        "style": {
                            "color": color,
                            "weight": 3 if is_sel else 1,
                            "fillColor": color,
                            "fillOpacity": 0.45 if is_sel else 0.15,
                        },
                        "popup": (
                            f"<b>fid {r['fid']}</b> — {admin}<br>"
                            f"{s.date()} → {e.date()}<br>"
                            f"area {r.get('area_km2', 0):.1f} km²"
                        ),
                    },
                }
            )
    return features


with tab_map:
    map_events = filtered  # same cap as the sidebar picker
    st.caption(
        f"Time-animated map over **{len(map_events):,} events**. "
        f"Selected event highlighted in red. Each polygon appears on the days "
        f"its `[start_date, end_date]` window covers."
    )
    _bc1, _bc2 = st.columns([1, 1])
    admin_level = _bc1.selectbox(
        "Admin boundaries",
        ["None", "Divisions", "Districts", "Upazilas"],
        index=0, key="map_admin_level",
        help="Outlines from data/bd-*.geojson (derived from "
             "bangladesh.geojson by scripts/build_admin_geojson.py).",
    )
    show_pipeline_extent = _bc2.checkbox(
        "SAR pipeline flood extent", value=False, key="map_pipeline_extent",
        help=f"Overlay {flood_extent_path().name} from the batch SAR pipeline "
             "(scripts/outputs).",
    )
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
    pipeline_extent_gdf = None
    if show_pipeline_extent:
        _fp = flood_extent_path()
        if _fp.exists():
            pipeline_extent_gdf = load_geojson_gdf(str(_fp), _fp.stat().st_mtime)
        else:
            st.warning(
                f"Flood extent not found at `{_fp}` — run the SAR pipeline "
                "(`python scripts/bangladesh_flood_signal_pipeline.py`) first."
            )
    # Optional live Google Flood Hub overlay on the kepler map: gauge points
    # colored by severity + flash-flood / significant-event areas.
    _map_api_key = google_flood_key()
    overlay_flood = False
    overlay_country = "BD"
    overlay_center = False
    if _map_api_key:
        _ofc1, _ofc2, _ofc3 = st.columns([2, 1, 2])
        overlay_flood = _ofc1.checkbox(
            "Overlay live Flood Hub (gauges + flood areas)",
            value=True,
            key="map_overlay_flood",
            help="Adds Google Flood Hub layers to this map. Refreshes when the "
                 "page reruns; the 'Flood Hub (live)' tab has the 5-min auto-tick.",
        )
        overlay_country = (
            _ofc2.text_input(
                "Country (ISO)", value="BD", key="map_overlay_country",
                help="ISO 3166-1 alpha-2 code for the live overlay (BD, US, BR, "
                     "IN…). The event polygons stay as loaded; only the live "
                     "gauge / flood-area layers re-scope.",
            ).strip().upper()
            or "BD"
        )
        overlay_center = _ofc3.checkbox(
            "Center map on overlay country",
            value=False,
            key="map_overlay_center",
            help="Recenter and zoom the map to fit the selected country's "
                 "gauges — handy for countries far from the Bangladesh events "
                 "(US, BR…). Off = keep the map framed on your events.",
        )
    # SAR flood-extent overlay (Earth Engine, via the FLOOD_BENGLADESH pipeline).
    # Runs change detection for the selected event's bbox + window, then overlays
    # the flood polygons as a verification layer ("does the reported area show
    # inundation?"). Heavy + needs GEE auth, so it's behind an explicit button.
    with st.expander("🛰️ SAR flood extent (Earth Engine)", expanded=False):
        sar_mock = st.checkbox(
            "Mock run (no Earth Engine — wiring test)", value=False, key="sar_mock",
            help="Emits a synthetic polygon so you can verify the overlay path "
                 "without a working earthengine-api install.",
        )
        _ee_default = os.getenv("EE_PROJECT", "")
        try:
            if not _ee_default and "EE_PROJECT" in st.secrets:
                _ee_default = str(st.secrets["EE_PROJECT"])
        except Exception:
            pass
        sar_project = st.text_input(
            "Earth Engine Cloud project", value=_ee_default, key="sar_ee_project",
            help="Required for a live run. A registered EE Cloud project ID — "
                 "register at developers.google.com/earth-engine/guides/access, "
                 "then run `earthengine authenticate` once.",
        )
        if st.button("Run SAR for selected event", key="run_sar_btn"):
            try:
                bx = tuple(float(v) for v in event.geometry.bounds)
                with st.spinner("Running SAR change detection… (minutes for live GEE)"):
                    summ = run_sar_for_event(
                        event_id, bx, event["start_date"], event["end_date"],
                        mock=sar_mock, ee_project=(sar_project or None),
                    )
                st.session_state[f"sar_path_{event_id}"] = summ.get("flood_extent")
                st.success(
                    f"SAR done — {summ.get('n_features')} polygon(s)"
                    + (" · MOCK" if summ.get("mock") else
                       f" · ~{summ.get('flood_area_ha')} ha")
                )
            except Exception as e:
                st.error(f"SAR run failed: {e}")
        _sar_path = st.session_state.get(f"sar_path_{event_id}")
        overlay_sar = st.checkbox(
            "Overlay SAR flood extent on the map below",
            value=bool(_sar_path), key="overlay_sar", disabled=not _sar_path,
            help="Run SAR first; the extent is cached per event for this session.",
        )

    features = _expand_to_daily_features(map_events, event["fid"])

    # Overlay GDELT event points for the SELECTED event so the map shows
    # what matched in floods_events alongside the polygon. Time-aligned with
    # the slider via the same TimestampedGeoJson layer. Color = AvgTone
    # (diverging red→amber→green: GDELT tone is roughly [-100,+100] with
    # typical news in [-10,+10]; we saturate at ±5 for visual contrast).
    def _tone_color(tone: float) -> str:
        if tone <= -5: return "#dc2626"  # dark red — strongly negative
        if tone <= -2: return "#f97316"  # orange — negative
        if tone <  2:  return "#facc15"  # amber — neutral
        if tone <  5:  return "#84cc16"  # lime — positive
        return "#16a34a"                 # green — strongly positive

    gdelt_pts = read_table(gpkg_path, SKILL_TABLES["events"], event_id)
    if not gdelt_pts.empty and {"ActionGeo_Lat", "ActionGeo_Long", "SQLDATE"}.issubset(gdelt_pts.columns):
        for _, r in gdelt_pts.iterrows():
            try:
                lat = float(r["ActionGeo_Lat"])
                lon = float(r["ActionGeo_Long"])
                sqld = str(int(r["SQLDATE"]))
                tstamp = f"{sqld[:4]}-{sqld[4:6]}-{sqld[6:8]}T00:00:00"
            except (ValueError, TypeError):
                continue
            try:
                tone = float(r.get("AvgTone") or 0)
            except (ValueError, TypeError):
                tone = 0.0
            url = str(r.get("SOURCEURL") or "")
            place = str(r.get("ActionGeo_FullName") or "")
            fill = _tone_color(tone)
            features.append({
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [lon, lat]},
                "properties": {
                    "time": tstamp,
                    "icon": "circle",
                    "iconstyle": {
                        "fillColor": fill,
                        "fillOpacity": 0.85,
                        "stroke": "true",
                        "color": "#1f2937",
                        "weight": 1,
                        "radius": 6,
                    },
                    "popup": (
                        f"<b>GDELT event</b><br>{place}<br>"
                        f"{sqld[:4]}-{sqld[4:6]}-{sqld[6:8]} · "
                        f"ec={r.get('EventCode', '?')} · "
                        f"tone={tone:+.1f}<br>"
                        f"<a href='{url}' target='_blank'>{url[:60]}</a>"
                    ),
                },
            })
        st.caption(
            f"{len(gdelt_pts)} GDELT event points overlaid · color = AvgTone "
            "(🔴 ≤−5 · 🟠 −5…−2 · 🟡 −2…+2 · 🟢 +2…+5 · 🟢 ≥+5)"
        )

    # ── Kepler.gl map ─────────────────────────────────────────────────────
    from keplergl import KeplerGl
    from streamlit_keplergl import keplergl_static

    # Polygons: one row per event with geometry + admin name + dates + selected flag.
    # Keep start_date / end_date as real Timestamps so sanitize_dataframe_for_json
    # emits ISO 8601 with ms precision — required for kepler's time-range filter.
    poly_rows = []
    for _, r in map_events.iterrows():
        if r.geometry is None or r.geometry.is_empty:
            continue
        admin = next(
            (str(r.get(c)) for c in ("NAME_4", "NAME_3", "NAME_2", "NAME_1") if r.get(c)),
            "",
        )
        poly_rows.append({
            "fid": int(r["fid"]),
            "name": admin,
            "start_date": r["_start"] if pd.notna(r["_start"]) else None,
            "end_date": r["_end"] if pd.notna(r["_end"]) else None,
            "area_km2": float(r.get("area_km2", 0) or 0),
            "is_selected": bool(r["fid"] == event["fid"]),
            "geometry": r.geometry,
        })
    poly_gdf = gpd.GeoDataFrame(poly_rows, crs=4326) if poly_rows else None
    if poly_gdf is not None and len(poly_gdf):
        poly_gdf["start_date"] = pd.to_datetime(poly_gdf["start_date"], errors="coerce")
        poly_gdf["end_date"] = pd.to_datetime(poly_gdf["end_date"], errors="coerce")

    # Point overlay for the SELECTED event — prefer GKG (theme-filtered for
    # flood/disaster) over CAMEO events (which are protest-coded and were
    # found to be off-topic for flood queries).
    gkg_pts_raw = read_table(gpkg_path, SKILL_TABLES["gkg"], event_id)
    pts_df = None
    pts_source = None
    if not gkg_pts_raw.empty and {"lat", "lon", "date"}.issubset(gkg_pts_raw.columns):
        pts_df = gkg_pts_raw.rename(columns={
            "location_name": "place",
            "document_url": "url",
        }).copy()
        pts_df["date"] = pd.to_datetime(
            pts_df["date"].astype(str).str.slice(0, 8),
            format="%Y%m%d", errors="coerce",
        )
        # Extract avg_tone (first comma-separated value in V2Tone string)
        if "tone" in pts_df.columns:
            pts_df["avg_tone"] = pd.to_numeric(
                pts_df["tone"].astype(str).str.split(",").str[0],
                errors="coerce",
            )
        keep_cols = [c for c in (
            "date", "lat", "lon", "place", "avg_tone",
            "themes", "domain", "url",
        ) if c in pts_df.columns]
        pts_df = pts_df[keep_cols].dropna(subset=["lat", "lon", "date"])
        pts_source = "gkg"
    elif not gdelt_pts.empty and {"ActionGeo_Lat", "ActionGeo_Long", "SQLDATE"}.issubset(gdelt_pts.columns):
        # Fallback to CAMEO events when no GKG data is loaded for this event.
        pts_df = gdelt_pts.rename(columns={
            "ActionGeo_Lat": "lat",
            "ActionGeo_Long": "lon",
            "ActionGeo_FullName": "place",
            "AvgTone": "avg_tone",
            "SOURCEURL": "url",
        }).copy()
        pts_df["date"] = pd.to_datetime(
            pts_df["SQLDATE"].astype("Int64").astype(str),
            format="%Y%m%d", errors="coerce",
        )
        keep_cols = [c for c in (
            "date", "lat", "lon", "place", "avg_tone",
            "EventCode", "NumMentions", "Actor1Name", "Actor2Name", "url",
        ) if c in pts_df.columns]
        pts_df = pts_df[keep_cols].dropna(subset=["lat", "lon", "date"])
        pts_source = "events (CAMEO — may contain off-topic protests)"

    if (poly_gdf is None or not len(poly_gdf)) and (pts_df is None or not len(pts_df)):
        st.info("No data to render.")
    else:
        # Center: union of filtered events with Bangladesh national bbox
        BD_BBOX = (88.0, 20.5, 92.7, 26.7)
        ebx0, eby0, ebx1, eby1 = map_events.total_bounds
        cy = (max(eby1, BD_BBOX[3]) + min(eby0, BD_BBOX[1])) / 2
        cx = (max(ebx1, BD_BBOX[2]) + min(ebx0, BD_BBOX[0])) / 2

        # Compose base + overlay configs (see config/*.kgl). Base = polygons
        # with a real mapState/mapStyle; overlay extends layers + filters.
        with open(CONFIG_DIR / "flood_polygons.kgl", encoding="utf-8") as f:
            base_config = json.load(f)
        with open(CONFIG_DIR / "gdelt_points.kgl", encoding="utf-8") as f:
            overlay = json.load(f)

        base_config["config"]["mapState"]["latitude"] = float(cy)
        base_config["config"]["mapState"]["longitude"] = float(cx)
        base_config["config"]["visState"]["layers"].extend(
            overlay["config"]["visState"]["layers"]
        )
        # Auto-add time filters so sliders appear without manual setup.
        # Points: filter on `date`. Polygons: filter on `start_date` (kepler's
        # timeRange filter accepts one column per filter; for a true window
        # filter on [start_date, end_date] users can add a second filter on
        # `end_date` via the Filters panel).
        # Filter settings that make kepler render the time slider docked at
        # the bottom of the map *and* start auto-playback (speed=1 day/tick
        # via animationWindow=incremental). `view: enlarged` is the modern
        # equivalent of `enlarged: true`; keeping both for older kepler builds.
        def _time_filter(data_id: str, fid: str, col: str, primary: bool) -> dict:
            return {
                "dataId": [data_id],
                "id": fid,
                "name": [col],
                "type": "timeRange",
                "enlarged": primary,
                "view": "enlarged" if primary else "side",
                "plotType": "histogram",
                "isAnimating": True,
                "speed": 1,
                "animationWindow": "incremental",
            }

        # GDELT points slider removed by request — only the polygon
        # `start_date` slider auto-appears. Users can add a `gdelt_points.date`
        # filter manually via the Filters panel if needed.
        if poly_gdf is not None and len(poly_gdf) and poly_gdf["start_date"].notna().any():
            base_config["config"]["visState"]["filters"].append(
                _time_filter("polygons", "auto_poly_start", "start_date", primary=True)
            )

        # Global animation defaults — visible playback control + 1s/tick.
        base_config["config"]["visState"]["animationConfig"] = {
            "currentTime": None,
            "speed": 1,
        }

        # ── live Google Flood Hub overlay (optional) ──
        gauge_kdf = None
        flood_area_gdf = None
        inund_gdf = None
        if overlay_flood and _map_api_key:
            try:
                _gs = fetch_flood_status(_map_api_key, overlay_country, None, False)
            except gf.FloodApiError as e:
                _gs = []
                st.warning(f"Flood Hub gauges unavailable: {e}")
            if _gs:
                gk = pd.DataFrame(_gs).dropna(subset=["lat", "lon"]).copy()
                gk["lat"] = gk["lat"].astype(float)
                gk["lon"] = gk["lon"].astype(float)
                gk["severity_rank"] = (
                    gk["severity"].map(gf.SEVERITY_ORDER).fillna(0).astype(int)
                )
                gauge_kdf = gk[
                    ["gaugeId", "severity", "severity_rank",
                     "forecastTrend", "issuedTime", "lat", "lon"]
                ]

            area_rows: list[dict] = []
            try:
                for ev in fetch_flash_floods(_map_api_key, (overlay_country,))[:40]:
                    for pid, kind, lbl in (
                        (ev.get("highlyLikelyAffectedPolygonId"),
                         "flash_high", "Flash flood (highly likely)"),
                        (ev.get("likelyAffectedPolygonId"),
                         "flash_likely", "Flash flood (likely)"),
                    ):
                        if not pid:
                            continue
                        shp = fetch_polygon_shape(_map_api_key, pid)
                        if shp is not None:
                            area_rows.append(
                                {"kind": kind, "label": lbl, "geometry": shp}
                            )
            except gf.FloodApiError as e:
                st.warning(f"Flash floods unavailable: {e}")
            try:
                _sig = [
                    ev for ev in fetch_significant_events(_map_api_key)
                    if overlay_country in {
                        c.strip().upper()
                        for c in (ev.get("affectedCountryCodes") or "").split(",")
                        if c.strip()
                    }
                ]
                for ev in _sig[:40]:
                    pid = ev.get("eventPolygonId")
                    shp = fetch_polygon_shape(_map_api_key, pid) if pid else None
                    if shp is not None:
                        area_rows.append(
                            {"kind": "significant", "label": "Significant event",
                             "geometry": shp}
                        )
            except gf.FloodApiError as e:
                st.warning(f"Significant events unavailable: {e}")
            if area_rows:
                flood_area_gdf = gpd.GeoDataFrame(area_rows, crs=4326)

            # Per-gauge inundation extent (the modeled flood area for flooding
            # gauges) — the richest geometry in the floodStatus feed, previously
            # only on the folium tab. Most-severe gauges first, capped at 25 to
            # bound the extra per-polygon fetches.
            inund_rows: list[dict] = []
            _flooding = sorted(
                (r for r in _gs if r.get("serializedPolygonIds")),
                key=lambda r: gf.SEVERITY_ORDER.get(r.get("severity"), 0),
                reverse=True,
            )
            _drawn = 0
            for r in _flooding:
                if _drawn >= 25:
                    break
                for pid in str(r["serializedPolygonIds"]).split(","):
                    if _drawn >= 25 or not pid:
                        break
                    try:
                        shp = fetch_polygon_shape(_map_api_key, pid)
                    except gf.FloodApiError:
                        continue
                    if shp is not None:
                        inund_rows.append({
                            "gaugeId": r.get("gaugeId"),
                            "severity": r.get("severity"),
                            "geometry": shp,
                        })
                        _drawn += 1
            if inund_rows:
                inund_gdf = gpd.GeoDataFrame(inund_rows, crs=4326)

        # ── SAR flood-extent overlay (Earth Engine, per selected event) ──
        sar_gdf = None
        _sar_path = st.session_state.get(f"sar_path_{event_id}")
        if st.session_state.get("overlay_sar") and _sar_path and Path(_sar_path).exists():
            try:
                sar_gdf = gpd.read_file(_sar_path)
                if sar_gdf.crs is None:
                    sar_gdf.set_crs(4326, inplace=True)
                elif sar_gdf.crs.to_epsg() != 4326:
                    sar_gdf = sar_gdf.to_crs(4326)
                if "label" not in sar_gdf.columns:
                    sar_gdf["label"] = "SAR flood extent"
            except Exception as e:
                st.warning(f"Could not load SAR extent: {e}")
                sar_gdf = None

        _tt = base_config["config"]["visState"]["interactionConfig"]["tooltip"][
            "fieldsToShow"
        ]
        # One fixed-color point layer per severity present. Literal colors taken
        # straight from gf.SEVERITY_COLORS (the same palette as the folium legend)
        # mean the kepler gauge colors match exactly and never drift with the
        # snapshot — the previous single layer used a data-driven `quantize`
        # scale that mis-binned ranks and rendered UNKNOWN as green. Ascending
        # severity order => EXTREME added last => drawn on top; radius grows with
        # severity.
        _gauge_sublayers: list[tuple[str, pd.DataFrame]] = []
        if gauge_kdf is not None and len(gauge_kdf):
            for _sev in sorted(
                gauge_kdf["severity"].dropna().unique(),
                key=lambda s: gf.SEVERITY_ORDER.get(s, 0),
            ):
                _sub = gauge_kdf[gauge_kdf["severity"] == _sev]
                if not len(_sub):
                    continue
                _hex = gf.SEVERITY_COLORS.get(_sev, "#9ca3af")
                _rgb = [int(_hex[i : i + 2], 16) for i in (1, 3, 5)]
                _rank = gf.SEVERITY_ORDER.get(_sev, 0)
                _dn = f"flood_gauges_{_sev}"
                _gauge_sublayers.append((_dn, _sub))
                base_config["config"]["visState"]["layers"].append({
                    "id": _dn,
                    "type": "point",
                    "config": {
                        "dataId": _dn,
                        "label": f"Gauges · {_sev.replace('_', ' ').title()}",
                        "color": _rgb,
                        "highlightColor": [252, 242, 26, 255],
                        "columns": {"lat": "lat", "lng": "lon", "altitude": None},
                        "isVisible": True,
                        "visConfig": {
                            "radius": 8 + 4 * _rank, "fixedRadius": False,
                            "opacity": 0.9, "outline": True, "thickness": 1,
                            "strokeColor": [31, 41, 55], "filled": True,
                        },
                        "hidden": False,
                    },
                    "visualChannels": {},  # literal color — no scale to drift
                })
                _tt[_dn] = [
                    {"name": n, "format": None}
                    for n in ("gaugeId", "severity", "forecastTrend", "issuedTime")
                ]
        if flood_area_gdf is not None and len(flood_area_gdf):
            # GeoJSON layer colored by `kind`; ordinal sorts kinds
            # alphabetically (flash_high, flash_likely, significant) so the
            # palette is ordered to match.
            base_config["config"]["visState"]["layers"].append({
                "id": "flood_areas",
                "type": "geojson",
                "config": {
                    "dataId": "flood_areas",
                    "label": "Flood areas (flash / significant)",
                    "color": [168, 85, 247],
                    "highlightColor": [252, 242, 26, 255],
                    "columns": {"geojson": "_geojson"},
                    "isVisible": True,
                    "visConfig": {
                        "opacity": 0.3, "strokeOpacity": 0.6, "thickness": 0.5,
                        "strokeColor": [88, 28, 135],
                        "colorRange": {
                            "name": "Flood area kind",
                            "type": "custom", "category": "Custom",
                            "colors": ["#7e22ce", "#a855f7", "#f59e0b"],
                        },
                        "filled": True, "stroked": True, "enable3d": False,
                    },
                    "hidden": False,
                },
                "visualChannels": {
                    "colorField": {"name": "kind", "type": "string"},
                    "colorScale": "ordinal",
                },
            })
            _tt["flood_areas"] = [
                {"name": n, "format": None} for n in ("kind", "label")
            ]
        if inund_gdf is not None and len(inund_gdf):
            # Modeled inundation extent per flooding gauge. Single blue fill so it
            # reads as "water" and stays distinct from the purple flash / amber
            # significant areas and cyan SAR extent; severity is in the tooltip.
            base_config["config"]["visState"]["layers"].append({
                "id": "flood_inundation",
                "type": "geojson",
                "config": {
                    "dataId": "flood_inundation",
                    "label": "Gauge inundation extent",
                    "color": [37, 99, 235],
                    "highlightColor": [252, 242, 26, 255],
                    "columns": {"geojson": "_geojson"},
                    "isVisible": True,
                    "visConfig": {
                        "opacity": 0.35, "strokeOpacity": 0.85, "thickness": 0.5,
                        "strokeColor": [29, 78, 216],
                        "filled": True, "stroked": True, "enable3d": False,
                    },
                    "hidden": False,
                },
                "visualChannels": {},
            })
            _tt["flood_inundation"] = [
                {"name": n, "format": None} for n in ("gaugeId", "severity")
            ]
        if sar_gdf is not None and len(sar_gdf):
            # Cyan filled polygons drawn under the live overlays.
            base_config["config"]["visState"]["layers"].append({
                "id": "sar_flood_extent",
                "type": "geojson",
                "config": {
                    "dataId": "sar_flood_extent",
                    "label": "SAR flood extent",
                    "color": [34, 211, 238],
                    "highlightColor": [252, 242, 26, 255],
                    "columns": {"geojson": "_geojson"},
                    "isVisible": True,
                    "visConfig": {
                        "opacity": 0.45, "strokeOpacity": 0.85, "thickness": 0.5,
                        "strokeColor": [8, 145, 178],
                        "filled": True, "stroked": True, "enable3d": False,
                    },
                    "hidden": False,
                },
                "visualChannels": {},
            })
            _tt["sar_flood_extent"] = [{"name": "label", "format": None}]

        # Optional: recenter/zoom the map onto the overlay country's gauges
        # (handy when it's far from the BD events). Overriding mapState here —
        # after the gauges are known but before KeplerGl reads the config — and
        # disabling keplergl_static's auto-fit lets our framing win.
        _recentered = False
        if overlay_center and gauge_kdf is not None and len(gauge_kdf):
            _glat = gauge_kdf["lat"].astype(float)
            _glon = gauge_kdf["lon"].astype(float)
            _la0, _la1, _lo0, _lo1 = _glat.min(), _glat.max(), _glon.min(), _glon.max()
            base_config["config"]["mapState"]["latitude"] = float((_la0 + _la1) / 2)
            base_config["config"]["mapState"]["longitude"] = float((_lo0 + _lo1) / 2)
            _span = max(float(_la1 - _la0), float(_lo1 - _lo0)) or 0.1
            # world ≈ z1, country ≈ z4–6, city ≈ z10.
            base_config["config"]["mapState"]["zoom"] = float(
                max(2.0, min(9.0, np.log2(360.0 / _span) - 1.0))
            )
            _recentered = True

        # ── admin boundaries + pipeline flood extent (data/bd-*.geojson) ──
        if admin_gdf is not None and len(admin_gdf):
            _adm_id = f"admin_{admin_level.lower()}"
            base_config["config"]["visState"]["layers"].append({
                "id": _adm_id,
                "type": "geojson",
                "config": {
                    "dataId": _adm_id,
                    "label": f"{admin_level} boundaries",
                    "color": [107, 114, 128],
                    "highlightColor": [252, 242, 26, 255],
                    "columns": {"geojson": "_geojson"},
                    "isVisible": True,
                    "visConfig": {
                        "opacity": 0.0, "strokeOpacity": 0.8, "thickness": 0.8,
                        "strokeColor": [55, 65, 81],
                        "filled": False, "stroked": True, "enable3d": False,
                    },
                    "hidden": False,
                },
                "visualChannels": {},
            })
            _tt[_adm_id] = [
                {"name": n, "format": None} for n in ("name", "bn_name")
            ]
        if pipeline_extent_gdf is not None and len(pipeline_extent_gdf):
            base_config["config"]["visState"]["layers"].append({
                "id": "pipeline_flood_extent",
                "type": "geojson",
                "config": {
                    "dataId": "pipeline_flood_extent",
                    "label": "Flood extent (SAR pipeline)",
                    "color": [16, 185, 129],
                    "highlightColor": [252, 242, 26, 255],
                    "columns": {"geojson": "_geojson"},
                    "isVisible": True,
                    "visConfig": {
                        "opacity": 0.4, "strokeOpacity": 0.8, "thickness": 0.5,
                        "strokeColor": [4, 120, 87],
                        "filled": True, "stroked": True, "enable3d": False,
                    },
                    "hidden": False,
                },
                "visualChannels": {},
            })

        kmap = KeplerGl(height=640, config=base_config)
        if poly_gdf is not None and len(poly_gdf):
            kmap.add_data(data=sanitize_dataframe_for_json(poly_gdf), name="polygons")
        if pts_df is not None and len(pts_df):
            kmap.add_data(data=sanitize_dataframe_for_json(pts_df), name="gdelt_points")
        for _dn, _sub in _gauge_sublayers:
            kmap.add_data(data=sanitize_dataframe_for_json(_sub), name=_dn)
        if flood_area_gdf is not None and len(flood_area_gdf):
            kmap.add_data(data=flood_area_gdf, name="flood_areas")
        if inund_gdf is not None and len(inund_gdf):
            kmap.add_data(data=inund_gdf, name="flood_inundation")
        if sar_gdf is not None and len(sar_gdf):
            kmap.add_data(data=sar_gdf, name="sar_flood_extent")
        if admin_gdf is not None and len(admin_gdf):
            _adm_keep = [c for c in ("name", "bn_name", "district_name",
                                     "division_name", "geometry")
                         if c in admin_gdf.columns]
            kmap.add_data(data=admin_gdf[_adm_keep],
                          name=f"admin_{admin_level.lower()}")
        if pipeline_extent_gdf is not None and len(pipeline_extent_gdf):
            kmap.add_data(data=pipeline_extent_gdf, name="pipeline_flood_extent")

        keplergl_static(kmap, center_map=not _recentered)
        src_label = f" · points: **{pts_source}**" if pts_source else ""
        flood_label = ""
        if overlay_flood and _map_api_key:
            n_g = 0 if gauge_kdf is None else len(gauge_kdf)
            n_a = 0 if flood_area_gdf is None else len(flood_area_gdf)
            n_i = 0 if inund_gdf is None else len(inund_gdf)
            flood_label = (
                f" · 🟢→🔴 **{n_g}** {overlay_country} gauges · 🟣🟠 **{n_a}** "
                f"flood-area polygons · 🟦 **{n_i}** inundation polygons"
            )
        if sar_gdf is not None and len(sar_gdf):
            flood_label += f" · 🛰️ **{len(sar_gdf)}** SAR flood polygons"
        st.caption(
            f"Polygon `start_date` slider docked at the bottom (auto-playing){src_label}"
            f"{flood_label}. "
            "Use the Filters panel (top-right) to add a `gdelt_points.date` "
            "slider or filters on `end_date`, `avg_tone`, etc."
        )

        if not gdelt_pts.empty:
            st.subheader(f"GDELT events for fid {event_id} ({len(gdelt_pts)})")
            display_df = gdelt_pts.copy()
            # SQLDATE int → ISO string for readability
            if "SQLDATE" in display_df.columns:
                display_df["SQLDATE"] = pd.to_datetime(
                    display_df["SQLDATE"].astype("Int64").astype(str),
                    format="%Y%m%d", errors="coerce",
                ).dt.date
            # Lead with the columns the user is most likely to scan.
            lead = [c for c in (
                "SQLDATE", "ActionGeo_FullName",
                "ActionGeo_Lat", "ActionGeo_Long",
                "EventCode", "EventRootCode", "NumMentions", "AvgTone",
                "Actor1Name", "Actor2Name", "SOURCEURL",
            ) if c in display_df.columns]
            tail = [c for c in display_df.columns if c not in lead]
            display_df = display_df[lead + tail]
            st.dataframe(
                display_df,
                hide_index=True,
                use_container_width=True,
                column_config={
                    "SOURCEURL": st.column_config.LinkColumn("SOURCEURL"),
                },
            )
            st.download_button(
                "Download CSV",
                display_df.to_csv(index=False).encode(),
                f"floods_events_{event_id}.csv",
                "text/csv",
            )

    # ── Sentinel-2 true-color before/after (optical, Earth Engine) ──────────
    # Complements the SAR overlay: eyeball the optical scene just before the
    # flood window and just after it. Picks the nearest low-cloud Sentinel-2
    # L2A acquisition on each side. Per selected event; cached in session_state
    # so it survives reruns without re-querying Earth Engine.
    st.divider()
    with st.expander("🌍 Sentinel-2 before/after (true-color RGB)", expanded=False):
        st.caption(
            "Nearest low-cloud Sentinel-2 scene **before the event start** and "
            "**after the event end**, for the selected event's bounding box, as "
            "a **synced zoomable** before/after map (pan/zoom one side, both "
            "follow; zoom in for native 10 m). Needs Earth Engine auth (same as "
            "the SAR overlay)."
        )
        sc1, sc2, sc3 = st.columns(3)
        s2_cloud = sc1.slider(
            "Max scene cloud %", 0, 100, 20, 5, key="s2_cloud",
            help="Skip scenes whose CLOUDY_PIXEL_PERCENTAGE exceeds this.",
        )
        s2_window = sc2.number_input(
            "Search window (days)", min_value=5, max_value=120, value=30, step=5,
            key="s2_window",
            help="How far before start / after end to look for a clear scene. "
                 "Auto-widens ×2 then ×3 if nothing clear is found nearby.",
        )
        # Reuse the SAR Earth Engine project box if it was filled; else env/secrets.
        _s2_proj_default = (
            locals().get("sar_project") or locals().get("_ee_default") or ""
        )
        s2_project = sc3.text_input(
            "Earth Engine project", value=_s2_proj_default, key="s2_ee_project",
            help="Registered EE Cloud project (same value the SAR overlay uses).",
        )
        wc1, wc2 = st.columns([1, 2])
        s2_water = wc1.checkbox(
            "Overlay Dynamic World water", value=True, key="s2_water",
            help="Layer Google Dynamic World surface water (10 m) on top of each "
                 "scene. Before vs after water extent = the flood.",
        )
        s2_water_thr = wc2.slider(
            "Water probability threshold", 0.1, 0.9, 0.5, 0.05, key="s2_water_thr",
            disabled=not s2_water,
            help="Paint a pixel as water only where mean Dynamic World water "
                 "probability is at least this. Lower = more (noisier) water.",
        )
        if st.button("Fetch Sentinel-2 before/after", key="fetch_s2_btn"):
            try:
                bx = tuple(float(v) for v in event.geometry.bounds)
                with st.spinner("Querying Earth Engine for clear scenes…"):
                    st.session_state[f"s2_result_{event_id}"] = (
                        s2.fetch_before_after_tiles(
                            bx, event["start_date"], event["end_date"],
                            max_cloud=float(s2_cloud), search_days=int(s2_window),
                            ee_project=(s2_project or None),
                            with_water=bool(s2_water),
                            water_threshold=float(s2_water_thr),
                        )
                    )
            except s2.Sentinel2Error as e:
                st.error(f"Sentinel-2 fetch failed: {e}")
            except Exception as e:  # noqa: BLE001 — surface any EE/network error
                st.error(f"Sentinel-2 fetch failed: {e}")

    _s2_res = st.session_state.get(f"s2_result_{event_id}")
    if _s2_res:
        _before, _after = _s2_res.get("before"), _s2_res.get("after")
        if not _before and not _after:
            st.info(
                "No clear Sentinel-2 scene found near this event — raise the "
                "cloud % or widen the search window. Events before ~2019 "
                "predate reliable Sentinel-2 surface reflectance."
            )
        else:
            def _s2_cap(scene, miss_label: str) -> str:
                if scene is None:
                    return f"⚠️ No clear scene {miss_label}."
                cloud = "n/a" if scene.cloud is None else f"{scene.cloud:.0f}%"
                return (
                    f"**{scene.date}** · cloud {cloud} · "
                    f"{scene.days_from_event}d from event"
                )

            _bcap, _acap = st.columns(2)
            _bcap.markdown("**BEFORE (pre-flood)** — " + _s2_cap(_before, "before start"))
            _acap.markdown("**AFTER (post-flood)** — " + _s2_cap(_after, "after end"))

            # Synced before/after slippy map backed by Earth Engine XYZ tiles:
            # zooming either pane pulls native-10 m tiles for the current view
            # (no thumbnail cap) and the other pane follows.
            import folium
            from folium.plugins import DualMap
            from streamlit_folium import folium_static

            _attr = "Copernicus / Google Earth Engine"
            _dual = DualMap(
                location=_s2_res.get("center") or [cen_y, cen_x],
                zoom_start=11,
                tiles="CartoDB positron",
            )
            _any_water = False
            for _scene, _pane in ((_before, _dual.m1), (_after, _dual.m2)):
                if _scene is None:
                    continue
                folium.TileLayer(
                    tiles=_scene.tile_url, attr=_attr,
                    name=f"S2 {_scene.side}", overlay=True, control=False,
                    max_zoom=20,
                ).add_to(_pane)
                # Dynamic World surface water on top, translucent so the optical
                # scene still shows through. Toggleable via the layer control.
                if getattr(_scene, "water_tile_url", None):
                    folium.TileLayer(
                        tiles=_scene.water_tile_url, attr="Google Dynamic World",
                        name="Dynamic World water", overlay=True, control=True,
                        max_zoom=20, opacity=0.6,
                    ).add_to(_pane)
                    folium.LayerControl(collapsed=False).add_to(_pane)
                    _any_water = True
            _bounds = _s2_res.get("bounds")
            if _bounds:
                _dual.fit_bounds(_bounds)
            folium_static(_dual, width=1100, height=560)
            _water_note = (
                " · 🟦 Dynamic World water overlaid (before vs after extent = "
                "the flood)" if _any_water else ""
            )
            st.caption(
                "True-color (B4/B3/B2) Sentinel-2 L2A · nearest low-cloud scene "
                "to the event window · zoom in for native 10 m"
                f"{_water_note} · source: Copernicus / Google Dynamic World / "
                "Earth Engine."
            )

with tab_flood:
    st.caption(
        "Live gauge **flood status** from the Google Flood Forecasting API "
        "(Flood Hub). Markers are colored by forecast severity and the map "
        "auto-refreshes every 5 minutes."
    )
    _api_key = google_flood_key()
    if not _api_key:
        st.info(
            "No API key configured. Add `GOOGLE_FLOOD_API_KEY` to "
            "`.streamlit/secrets.toml` (or the environment), then enable the "
            "**Flood Forecasting API** in your Google Cloud project. "
            "See https://developers.google.com/flood-forecasting/rest"
        )
    else:
        # ── area + refresh controls (outside the auto-refreshing fragment so
        #    widget state survives each 5-min tick) ──
        cc1, cc2, cc3 = st.columns([2, 1, 1])
        area_mode = cc1.radio(
            "Search area",
            ["Bangladesh (BD)", "Selected event bbox", "Custom region code"],
            horizontal=True,
            key="ff_area_mode",
            help="Area-based search uses either an ISO region code or the "
                 "selected event's bounding box as a spherical loop.",
        )
        ff_region: Optional[str] = None
        ff_loop_bounds: Optional[tuple] = None
        if area_mode == "Bangladesh (BD)":
            ff_region = "BD"
        elif area_mode == "Custom region code":
            ff_region = (
                cc1.text_input("ISO region code", value="BD", key="ff_region")
                .strip()
                .upper()
                or "BD"
            )
        else:
            buf = cc1.slider(
                "bbox buffer (°)", 0.0, 2.0, 0.5, 0.1, key="ff_buf",
                help="Upazila polygons are tiny; pad the bbox so it catches "
                     "nearby river gauges.",
            )
            ff_loop_bounds = (minx - buf, miny - buf, maxx + buf, maxy + buf)

        ff_include_nv = cc2.checkbox(
            "Include non-verified", value=False, key="ff_nv",
            help="Also return gauges whose model is not quality-verified.",
        )
        ff_auto = cc2.checkbox("Auto-refresh (5 min)", value=True, key="ff_auto")
        ff_overlay = cc3.checkbox(
            "Inundation polygons", value=False, key="ff_overlay",
            help="Overlay flood-extent polygons for flooding gauges "
                 "(one extra API call per polygon; capped at 25).",
        )
        ff_flash = cc3.checkbox(
            "Flash floods", value=True, key="ff_flash",
            help="Overlay flashFloods.search areas (likely / highly-likely).",
        )
        ff_sig = cc3.checkbox(
            "Significant events", value=True, key="ff_sig",
            help="Overlay significantEvents.search areas (high prob/impact, "
                 "incl. ungauged regions).",
        )
        if cc3.button("🔄 Refresh now", key="ff_refresh", use_container_width=True):
            fetch_flood_status.clear()
            fetch_flash_floods.clear()
            fetch_significant_events.clear()
            st.rerun()
        # Country codes for the country-scoped flash/significant searches.
        ff_countries = (ff_region,) if ff_region else ("BD",)

        # ── live map fragment ──
        @st.fragment(run_every=(300 if ff_auto else None))
        def flood_live_panel() -> None:
            fetched_at = datetime.now(timezone.utc)
            try:
                rows = fetch_flood_status(
                    _api_key, ff_region, ff_loop_bounds, ff_include_nv
                )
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
                f"Auto-refresh {'**on** (every 5 min)' if ff_auto else 'off'} · "
                f"last fetch **{fetched_at:%Y-%m-%d %H:%M:%S} UTC**"
            )

            import folium
            from streamlit_folium import folium_static

            geo = df.dropna(subset=["lat", "lon"]).copy()
            if geo.empty:
                st.info("Gauges returned but none had coordinates to plot.")
                st.dataframe(df, hide_index=True, use_container_width=True)
                return
            geo["lat"] = geo["lat"].astype(float)
            geo["lon"] = geo["lon"].astype(float)
            geo["_ord"] = geo["severity"].map(gf.SEVERITY_ORDER).fillna(0)

            fmap = folium.Map(
                location=[geo["lat"].mean(), geo["lon"].mean()],
                zoom_start=6,
                tiles="CartoDB positron",
            )

            # Optional inundation polygons for the most severe gauges first.
            if ff_overlay:
                flooding = geo[geo["serializedPolygonIds"].notna()].sort_values(
                    "_ord", ascending=False
                )
                drawn = 0
                for _, r in flooding.iterrows():
                    if drawn >= 25:
                        break
                    color = gf.SEVERITY_COLORS.get(r["severity"], "#9ca3af")
                    for pid in str(r["serializedPolygonIds"]).split(","):
                        if drawn >= 25 or not pid:
                            break
                        try:
                            rings = fetch_polygon_rings(_api_key, pid)
                        except gf.FloodApiError:
                            continue
                        for ring in rings:
                            folium.Polygon(
                                locations=ring,
                                color=color,
                                weight=1,
                                fill=True,
                                fill_color=color,
                                fill_opacity=0.25,
                            ).add_to(fmap)
                        drawn += 1
                if drawn:
                    st.caption(f"Overlaid inundation polygons for {drawn} gauge(s).")

            # Flash-flood areas (country-scoped). Each event references polygon
            # ids; draw highly-likely (darker) over likely (lighter purple).
            flash_rows: list[dict] = []
            if ff_flash:
                try:
                    flash_rows = fetch_flash_floods(_api_key, ff_countries)
                except gf.FloodApiError as e:
                    st.warning(f"Flash floods unavailable: {e}")
                for ev in flash_rows[:50]:
                    for pid, col, op in (
                        (ev.get("likelyAffectedPolygonId"), "#a855f7", 0.12),
                        (ev.get("highlyLikelyAffectedPolygonId"), "#7e22ce", 0.30),
                    ):
                        if not pid:
                            continue
                        try:
                            rings = fetch_polygon_rings(_api_key, pid)
                        except gf.FloodApiError:
                            continue
                        tip = (
                            f"⚡ Flash flood · issued "
                            f"{ev.get('forecastIssueTime', '?')} · valid "
                            f"{ev.get('forecastPeriodHours', '?')}h"
                        )
                        for ring in rings:
                            folium.Polygon(
                                locations=ring, color=col, weight=1, fill=True,
                                fill_color=col, fill_opacity=op, tooltip=tip,
                            ).add_to(fmap)

            # Significant events (high prob/impact, may be ungauged). The search
            # is global, so filter to the focus country before fetching polygons.
            sig_rows: list[dict] = []
            if ff_sig:
                try:
                    sig_all = fetch_significant_events(_api_key)
                except gf.FloodApiError as e:
                    st.warning(f"Significant events unavailable: {e}")
                    sig_all = []
                wanted = {c.upper() for c in ff_countries}
                sig_rows = [
                    ev
                    for ev in sig_all
                    if wanted & {
                        c.strip().upper()
                        for c in (ev.get("affectedCountryCodes") or "").split(",")
                        if c.strip()
                    }
                ]
                for ev in sig_rows[:50]:
                    pid = ev.get("eventPolygonId")
                    if not pid:
                        continue
                    try:
                        rings = fetch_polygon_rings(_api_key, pid)
                    except gf.FloodApiError:
                        continue
                    tip = (
                        f"⚠ Significant event · {ev.get('startTime', '?')} → "
                        f"{ev.get('endTime', '?')} · pop "
                        f"{ev.get('affectedPopulation', '?')}"
                    )
                    for ring in rings:
                        folium.Polygon(
                            locations=ring, color="#b45309", weight=1, fill=True,
                            fill_color="#f59e0b", fill_opacity=0.20, tooltip=tip,
                        ).add_to(fmap)

            # Draw least-severe first so EXTREME markers sit on top.
            for _, r in geo.sort_values("_ord").iterrows():
                sev = r["severity"]
                color = gf.SEVERITY_COLORS.get(sev, "#9ca3af")
                trend = r.get("forecastTrend") or ""
                arrow = gf.TREND_ARROWS.get(trend, "")
                popup = folium.Popup(
                    html=(
                        f"<b>{r['gaugeId']}</b><br>"
                        f"Severity: <b>{sev}</b> {arrow}<br>"
                        f"Trend: {trend or '?'}<br>"
                        f"Issued: {r.get('issuedTime') or '?'}<br>"
                        f"Forecast: {r.get('forecastStart') or '?'} → "
                        f"{r.get('forecastEnd') or '?'}<br>"
                        f"Quality-verified: {r.get('qualityVerified')}<br>"
                        f"Source: {r.get('source') or '?'}"
                    ),
                    max_width=320,
                )
                folium.CircleMarker(
                    location=[r["lat"], r["lon"]],
                    radius=4 + 2 * float(r["_ord"]),
                    color=color,
                    weight=1,
                    fill=True,
                    fill_color=color,
                    fill_opacity=0.85,
                    popup=popup,
                    tooltip=f"{r['gaugeId']} · {sev} {arrow}",
                ).add_to(fmap)

            fmap.get_root().html.add_child(folium.Element(flood_legend_html()))
            folium_static(fmap, width=1100, height=560)

            overlay_bits = []
            if ff_flash:
                overlay_bits.append(
                    f"🟣 **{len(flash_rows)}** flash-flood event(s)"
                )
            if ff_sig:
                overlay_bits.append(
                    f"🟠 **{len(sig_rows)}** significant event(s)"
                )
            if overlay_bits:
                st.caption("Polygon overlays: " + " · ".join(overlay_bits))

            with st.expander(f"Flood-status rows ({len(df)})", expanded=False):
                st.dataframe(df, hide_index=True, use_container_width=True)
                st.download_button(
                    "Download CSV",
                    df.to_csv(index=False).encode(),
                    "flood_status.csv",
                    "text/csv",
                    key="ff_status_dl",
                )
            if ff_flash and flash_rows:
                with st.expander(f"Flash-flood events ({len(flash_rows)})"):
                    st.dataframe(
                        pd.DataFrame(flash_rows),
                        hide_index=True, use_container_width=True,
                    )
            if ff_sig and sig_rows:
                with st.expander(f"Significant events ({len(sig_rows)})"):
                    st.dataframe(
                        pd.DataFrame(sig_rows),
                        hide_index=True, use_container_width=True,
                    )

        flood_live_panel()

        # ── forecast explorer (interactive, not auto-refreshed) ──
        st.divider()
        st.subheader("Gauge forecast explorer")
        try:
            _rows = fetch_flood_status(
                _api_key, ff_region, ff_loop_bounds, ff_include_nv
            )
        except gf.FloodApiError:
            _rows = []
        if not _rows:
            st.caption("No gauges to explore yet.")
        else:
            _fdf = pd.DataFrame(_rows)
            _fdf["_ord"] = _fdf["severity"].map(gf.SEVERITY_ORDER).fillna(0)
            ids = (
                _fdf.sort_values("_ord", ascending=False)["gaugeId"]
                .dropna()
                .tolist()
            )
            pick = st.selectbox("Gauge (flooding first)", ids, key="ff_fc_gauge")
            if pick:
                try:
                    fc = fetch_gauge_forecasts(_api_key, (pick,))
                except gf.FloodApiError as e:
                    st.error(f"Forecast error: {e}")
                    fc = {}
                series = fc.get(pick, {}).get("forecasts", [])
                if not series:
                    st.info("No forecast returned for this gauge.")
                else:
                    latest = max(series, key=lambda f: f.get("issuedTime", ""))
                    recs = [
                        {
                            "time": rg.get("forecastStartTime"),
                            "value": rg.get("value"),
                        }
                        for rg in latest.get("forecastRanges", [])
                    ]
                    fcdf = pd.DataFrame(recs)
                    if not fcdf.empty:
                        fcdf["time"] = pd.to_datetime(fcdf["time"], errors="coerce")
                        fcdf = fcdf.dropna(subset=["time"]).sort_values("time")

                        # Gauge model → thresholds + unit so the chart has
                        # warning/danger/extreme reference lines and a real
                        # y-axis label (colored to match the map severity palette).
                        thresholds: dict = {}
                        unit_label = "Value"
                        try:
                            _model = fetch_gauge_model(_api_key, pick)
                            thresholds = _model.get("thresholds") or {}
                            unit_label = GAUGE_UNIT_LABELS.get(
                                _model.get("gaugeValueUnit"), "Value"
                            )
                        except gf.FloodApiError as e:
                            st.caption(f"(model thresholds unavailable: {e})")

                        st.altair_chart(
                            forecast_threshold_chart(fcdf, thresholds, unit_label),
                            use_container_width=True,
                        )

                        # Highest threshold the forecast peak reaches.
                        _peak = float(fcdf["value"].max())
                        _crossed = None
                        for _k, _lbl, _c in _THRESHOLD_STYLE:
                            _lv = thresholds.get(_k)
                            if _lv is not None and _peak >= _lv:
                                _crossed = _lbl
                        if thresholds:
                            _cross_txt = (
                                f" · crosses **{_crossed.upper()}**" if _crossed
                                else " · stays below warning"
                            )
                        else:
                            _cross_txt = ""
                        _unit_short = unit_label.split(" (")[0].lower()
                        st.caption(
                            f"Forecast issued **{latest.get('issuedTime', '?')}** · "
                            f"peak **{_peak:.1f}** {_unit_short}{_cross_txt} · "
                            "Google Flood Hub."
                        )
                    else:
                        st.info("Latest issuance had no forecast ranges.")
                    with st.expander("Gauge metadata"):
                        try:
                            st.json(fetch_gauge_meta(_api_key, pick))
                        except gf.FloodApiError as e:
                            st.warning(str(e))

    # ── Street View panel (own Maps key; independent of the Flood Hub key) ──
    st.divider()
    with st.expander(
        "🛣️ Street View — click the map to load ground-level imagery",
        expanded=False,
    ):
        _sv_key = google_maps_key()
        if not _sv_key:
            st.info(
                "No Maps key. Add `GOOGLE_MAPS_API_KEY` to "
                "`.streamlit/secrets.toml` (or reuse the Flood Hub key) and "
                "enable **Street View Static API** + **Maps Embed API** on the "
                "Google Cloud project."
            )
        else:
            st.caption(
                "Click anywhere on the map to drop a pin and load the nearest "
                "panorama. ⚠️ Street View coverage is **sparse in Bangladesh** — "
                "it works best in well-mapped countries (US, BR, much of Europe)."
            )
            from streamlit_folium import st_folium
            import streamlit.components.v1 as components
            import folium as _folium

            _sv_center = st.session_state.get("sv_center", [cen_y, cen_x])
            _pick = st.session_state.get("sv_pick")
            _svm = _folium.Map(
                location=_sv_center, zoom_start=13, tiles="CartoDB positron"
            )
            if _pick:
                _folium.Marker(
                    location=list(_pick), tooltip="Street View point"
                ).add_to(_svm)
            _ret = st_folium(
                _svm, height=350, width=720, key="sv_map",
                returned_objects=["last_clicked"],
            )
            _click = (_ret or {}).get("last_clicked")
            if _click:
                _pick = (
                    round(float(_click["lat"]), 6),
                    round(float(_click["lng"]), 6),
                )
                st.session_state["sv_pick"] = _pick
                st.session_state["sv_center"] = [_pick[0], _pick[1]]

            if not _pick:
                st.caption("No point selected yet — click the map above.")
            else:
                _la, _lo = _pick
                try:
                    _meta = sv.metadata(_sv_key, _la, _lo, radius=80)
                    _status = _meta.get("status")
                except Exception as e:  # noqa: BLE001 — surface any HTTP error
                    _status, _meta = "ERROR", {"error": str(e)}
                if _status == "OK":
                    st.caption(
                        f"📍 {_la:.5f}, {_lo:.5f} · pano date "
                        f"**{_meta.get('date', '?')}** · "
                        f"{_meta.get('copyright', '')}"
                    )
                    components.html(
                        '<iframe width="100%" height="430" style="border:0;'
                        'border-radius:8px" loading="lazy" allowfullscreen '
                        'referrerpolicy="no-referrer-when-downgrade" '
                        f'src="{sv.embed_url(_sv_key, _la, _lo)}"></iframe>',
                        height=450,
                    )
                elif _status == "ZERO_RESULTS":
                    st.info(
                        f"No Street View imagery within ~80 m of "
                        f"{_la:.5f}, {_lo:.5f}. Try a road/urban area or a "
                        "better-covered country."
                    )
                else:
                    _err = _meta.get("error_message") or _meta.get("error", "")
                    st.warning(
                        f"Street View lookup failed ({_status}): {_err}. "
                        "Enable the **Street View Static API** + **Maps Embed "
                        "API** on the Cloud project, and make sure the key isn't "
                        "HTTP-referrer restricted (the coverage probe runs "
                        "server-side)."
                    )

with tab_hydro:
    df_h = read_table(gpkg_path, SKILL_TABLES["omflood"], event_id)
    if df_h.empty:
        st.info("No hydrology data for this event. Run omflood from the sidebar.")
    else:
        df_h["date"] = pd.to_datetime(df_h["date"])
        st.line_chart(df_h.set_index("date")[["river_discharge"]])
        st.caption("River discharge (m³/s) at event centroid — Open-Meteo GloFAS.")
        with st.expander(f"Raw rows ({len(df_h)})"):
            st.dataframe(df_h, hide_index=True, use_container_width=True)

with tab_weather:
    df_w = read_table(gpkg_path, SKILL_TABLES["omhist"], event_id)
    if df_w.empty:
        st.info("No weather data for this event. Run omhist from the sidebar.")
    else:
        df_w["date"] = pd.to_datetime(df_w["date"])
        st.line_chart(
            df_w.set_index("date")[["precipitation_sum", "et0_fao_evapotranspiration"]]
        )
        st.caption("Daily precipitation (mm) + reference ET (mm) — Open-Meteo ERA5.")
        with st.expander(f"Raw rows ({len(df_w)})"):
            st.dataframe(df_w, hide_index=True, use_container_width=True)

with tab_doc:
    df_d = read_table(gpkg_path, SKILL_TABLES["doc"], event_id)
    if df_d.empty:
        st.info(
            "No GDELT articles for this event. Run doc from the sidebar "
            "(only works for events ending on or after 2015-02-18)."
        )
    else:
        if "published_at" in df_d.columns:
            df_d["published_at"] = pd.to_datetime(df_d["published_at"], errors="coerce")
        df_d = df_d.sort_values(
            "score", ascending=False, na_position="last"
        ).reset_index(drop=True)
        st.dataframe(
            df_d,
            hide_index=True,
            use_container_width=True,
            column_config={
                "url": st.column_config.LinkColumn("url"),
                "published_at": st.column_config.DatetimeColumn(
                    "published_at", format="YYYY-MM-DD HH:mm Z"
                ),
                "score": st.column_config.NumberColumn("score", format="%.4f"),
            },
        )
        st.download_button(
            "Download CSV",
            df_d.to_csv(index=False).encode(),
            f"gdelt_{event_id}.csv",
            "text/csv",
        )

with tab_youtube:
    df_y = read_table(gpkg_path, SKILL_TABLES["youtube"], event_id)
    if df_y.empty:
        st.info(
            "No YouTube videos for this event. Run `youtube` from the sidebar "
            "(needs `YOUTUBE_API_KEY` in `.streamlit/secrets.toml` or env — "
            "100 quota units per event call)."
        )
    else:
        df_y = df_y.sort_values("rank").reset_index(drop=True)
        st.dataframe(
            df_y,
            hide_index=True,
            use_container_width=True,
            column_config={
                "url": st.column_config.LinkColumn("url"),
                "has_captions": st.column_config.CheckboxColumn("captions"),
            },
        )
        st.download_button(
            "Download CSV",
            df_y.to_csv(index=False).encode(),
            f"youtube_{event_id}.csv",
            "text/csv",
        )

with tab_osm:
    df_o = read_table(gpkg_path, SKILL_TABLES["osm"], event_id)
    if df_o.empty:
        st.info(
            "No OSM landmarks for this event. Run `osm` from the sidebar — it "
            "queries the Overpass API for mosques, bridges, rivers, schools and "
            "other reference features inside the event bbox (no API key needed). "
            "These are geolocation anchors for matching flood photos/videos."
        )
    else:
        if "dist_km" in df_o.columns:
            df_o = df_o.sort_values("dist_km", na_position="last").reset_index(drop=True)
        feats = sorted(x for x in df_o.get("feature", pd.Series(dtype=str)).dropna().unique())
        if feats:
            picked = st.multiselect(
                "Feature classes", feats, default=feats, key="osm_feature_filter"
            )
            if picked:
                df_o = df_o[df_o["feature"].isin(picked)].reset_index(drop=True)
        st.caption(f"{len(df_o):,} landmarks within the event bounding box")
        st.dataframe(
            df_o,
            hide_index=True,
            use_container_width=True,
            column_config={
                "url": st.column_config.LinkColumn("url"),
                "dist_km": st.column_config.NumberColumn("dist_km", format="%.2f"),
            },
        )
        map_pts = df_o.dropna(subset=["lat", "lon"])
        if not map_pts.empty:
            st.map(map_pts[["lat", "lon"]])
        st.download_button(
            "Download CSV",
            df_o.to_csv(index=False).encode(),
            f"osm_{event_id}.csv",
            "text/csv",
        )

with tab_meta:
    try:
        with sqlite3.connect(gpkg_path) as con:
            df_m = pd.read_sql(
                "SELECT * FROM floods_run_meta WHERE event_id = ? ORDER BY ran_at DESC",
                con,
                params=(event_id,),
            )
    except (sqlite3.OperationalError, pd.errors.DatabaseError):
        df_m = pd.DataFrame()
    if df_m.empty:
        st.info("No run history for this event yet.")
    else:
        st.dataframe(df_m, hide_index=True, use_container_width=True)
