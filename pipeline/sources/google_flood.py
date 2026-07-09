"""Google Flood Forecasting API (Flood Hub) client.

Wraps every public method of the v1 REST API:

  gauges
    - get                       GET  /v1/gauges/{gaugeId}
    - batchGet                  GET  /v1/gauges:batchGet?gaugeIds=...
    - searchGaugesByArea        POST /v1/gauges:searchGaugesByArea
    - queryGaugeForecasts       GET  /v1/gauges:queryGaugeForecasts?gaugeIds=...
  gaugeModels
    - get                       GET  /v1/gaugeModels/{gaugeModelId}
    - batchGet                  GET  /v1/gaugeModels:batchGet?names=...
  floodStatus
    - searchLatestFloodStatusByArea         POST /v1/floodStatus:searchLatestFloodStatusByArea
    - queryLatestFloodStatusByGaugeIds      GET  /v1/floodStatus:queryLatestFloodStatusByGaugeIds?gaugeIds=...
  flashFloods
    - search                    POST /v1/flashFloods:search
  significantEvents
    - search                    POST /v1/significantEvents:search
  serializedPolygons
    - get                       GET  /v1/serializedPolygons/{polygonId}

Auth: a Google API key passed as the `key` query parameter. Enable the
"Flood Forecasting API" in the Google Cloud project that owns the key.

Docs: https://developers.google.com/flood-forecasting/rest

All functions return parsed JSON (dicts/lists) straight from the API; the
search/query helpers transparently follow `nextPageToken` pagination. Keeping
this module UI-free lets `app.py` (or the batch pipeline) decide how to render.
"""

from __future__ import annotations

import re
import time
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import requests

BASE_URL = "https://floodforecasting.googleapis.com/v1"

# Earliest cutoffTime the area/gauge flood-status endpoints accept.
MIN_CUTOFF_TIME = "2025-08-01T00:00:00Z"

# Human-readable ordering / styling helpers shared with the UI.
SEVERITY_ORDER = {
    "EXTREME": 4,
    "SEVERE": 3,
    "ABOVE_NORMAL": 2,
    "NO_FLOODING": 1,
    "UNKNOWN": 0,
    "SEVERITY_UNSPECIFIED": 0,
}
SEVERITY_COLORS = {
    "EXTREME": "#7f1d1d",       # dark red
    "SEVERE": "#dc2626",        # red
    "ABOVE_NORMAL": "#f97316",  # orange
    "NO_FLOODING": "#16a34a",   # green
    "UNKNOWN": "#9ca3af",       # gray
    "SEVERITY_UNSPECIFIED": "#9ca3af",
}
TREND_ARROWS = {
    "RISE": "↑",
    "FALL": "↓",
    "NO_CHANGE": "→",
    "FORECAST_TREND_UNSPECIFIED": "·",
}

_RATE_LIMIT_BACKOFFS = (2, 5, 15)
_DEFAULT_TIMEOUT = 30


class FloodApiError(RuntimeError):
    """Raised when the Flood Forecasting API returns a non-2xx response."""


_SHARED_SESSION: Optional[requests.Session] = None


def _session() -> requests.Session:
    """Process-wide shared session (connection pooling / keep-alive).

    requests.Session is thread-safe for plain requests, so the parallel
    polygon fetcher can reuse it too.
    """
    global _SHARED_SESSION
    if _SHARED_SESSION is None:
        s = requests.Session()
        s.headers.update(
            {"User-Agent": "DMRetriever-spatiotemporal/0.1 (+floodforecasting)"}
        )
        # Widen the urllib3 pool so concurrent polygon fetches don't queue.
        try:
            from requests.adapters import HTTPAdapter

            adapter = HTTPAdapter(pool_connections=16, pool_maxsize=16)
            s.mount("https://", adapter)
        except Exception:  # pragma: no cover - defensive
            pass
        _SHARED_SESSION = s
    return _SHARED_SESSION


def _request(
    method: str,
    path: str,
    api_key: str,
    *,
    params: Optional[List[Tuple[str, str]]] = None,
    json_body: Optional[dict] = None,
    timeout: int = _DEFAULT_TIMEOUT,
    session: Optional[requests.Session] = None,
) -> dict:
    """Single request with API-key injection and 429 back-off."""
    if not api_key:
        raise FloodApiError("Missing Google Flood Forecasting API key.")
    sess = session or _session()
    url = f"{BASE_URL}/{path.lstrip('/')}"
    query: List[Tuple[str, str]] = list(params or [])
    query.append(("key", api_key))

    last: Optional[requests.Response] = None
    for backoff in (*_RATE_LIMIT_BACKOFFS, None):
        last = sess.request(
            method, url, params=query, json=json_body, timeout=timeout
        )
        if last.status_code != 429:
            break
        if backoff is None:
            break
        time.sleep(backoff)

    resp = last
    if resp is None:  # pragma: no cover - defensive
        raise FloodApiError("No response from Flood Forecasting API.")
    if not resp.ok:
        # Surface the API's error message (key not enabled, bad arg, etc.)
        detail = resp.text[:500]
        try:
            detail = resp.json().get("error", {}).get("message", detail)
        except ValueError:
            pass
        raise FloodApiError(f"{resp.status_code} {resp.reason}: {detail}")
    try:
        return resp.json() if resp.text.strip() else {}
    except ValueError as e:
        raise FloodApiError(
            f"Non-JSON response: {resp.text[:200]!r}"
        ) from e


# ─── geometry helpers ──────────────────────────────────────────────────────


def loop_from_bounds(
    minx: float, miny: float, maxx: float, maxy: float
) -> dict:
    """Build a Loop (CCW spherical polygon) from a lon/lat bounding box.

    LatLng uses {latitude, longitude}; the first vertex implicitly closes to
    the last, so we emit four corners only.
    """
    return {
        "vertices": [
            {"latitude": miny, "longitude": minx},
            {"latitude": miny, "longitude": maxx},
            {"latitude": maxy, "longitude": maxx},
            {"latitude": maxy, "longitude": minx},
        ]
    }


def loop_from_coords(coords: Sequence[Tuple[float, float]]) -> dict:
    """Build a Loop from an iterable of (lon, lat) tuples (e.g. polygon ring)."""
    return {
        "vertices": [
            {"latitude": float(lat), "longitude": float(lon)}
            for lon, lat in coords
        ]
    }


def _area_body(
    region_code: Optional[str], loop: Optional[dict]
) -> Dict[str, Any]:
    if bool(region_code) == bool(loop):
        raise ValueError("Pass exactly one of region_code or loop.")
    return {"regionCode": region_code} if region_code else {"loop": loop}


def _repeated(name: str, values: Iterable[str]) -> List[Tuple[str, str]]:
    return [(name, str(v)) for v in values]


# ─── gauges ────────────────────────────────────────────────────────────────


def get_gauge(api_key: str, gauge_id: str, **kw) -> dict:
    """gauges.get — metadata for a single gauge."""
    return _request("GET", f"gauges/{gauge_id}", api_key, **kw)


def batch_get_gauges(
    api_key: str, gauge_ids: Sequence[str], **kw
) -> List[dict]:
    """gauges.batchGet — metadata for up to a few thousand gauges."""
    out: List[dict] = []
    # batchGet caps the request; chunk defensively at 1000 ids.
    for i in range(0, len(gauge_ids), 1000):
        chunk = gauge_ids[i : i + 1000]
        data = _request(
            "GET",
            "gauges:batchGet",
            api_key,
            params=_repeated("gaugeIds", chunk),
            **kw,
        )
        out.extend(data.get("gauges", []))
    return out


def search_gauges_by_area(
    api_key: str,
    *,
    region_code: Optional[str] = None,
    loop: Optional[dict] = None,
    include_non_quality_verified: bool = False,
    include_gauges_without_hydro_model: bool = False,
    page_size: int = 50000,
    max_pages: int = 50,
    **kw,
) -> List[dict]:
    """gauges.searchGaugesByArea — every gauge inside a region or loop."""
    body = _area_body(region_code, loop)
    body.update(
        {
            "pageSize": page_size,
            "includeNonQualityVerified": include_non_quality_verified,
            "includeGaugesWithoutHydroModel": include_gauges_without_hydro_model,
        }
    )
    out: List[dict] = []
    token: Optional[str] = None
    for _ in range(max_pages):
        if token:
            body["pageToken"] = token
        data = _request(
            "POST", "gauges:searchGaugesByArea", api_key, json_body=body, **kw
        )
        out.extend(data.get("gauges", []))
        token = data.get("nextPageToken")
        if not token:
            break
    return out


def query_gauge_forecasts(
    api_key: str,
    gauge_ids: Sequence[str],
    *,
    issued_time_start: Optional[str] = None,
    issued_time_end: Optional[str] = None,
    **kw,
) -> Dict[str, dict]:
    """gauges.queryGaugeForecasts — forecast time-series per gauge.

    Returns the `forecasts` map: {gaugeId: {"forecasts": [...]}}. Caps at 500
    ids per the API; chunks larger inputs.
    """
    merged: Dict[str, dict] = {}
    ids = list(gauge_ids)
    for i in range(0, len(ids), 500):
        chunk = ids[i : i + 500]
        params = _repeated("gaugeIds", chunk)
        if issued_time_start:
            params.append(("issuedTimeStart", issued_time_start))
        if issued_time_end:
            params.append(("issuedTimeEnd", issued_time_end))
        data = _request(
            "GET",
            "gauges:queryGaugeForecasts",
            api_key,
            params=params,
            **kw,
        )
        merged.update(data.get("forecasts", {}))
    return merged


# ─── gaugeModels ───────────────────────────────────────────────────────────


def get_gauge_model(api_key: str, gauge_model_id: str, **kw) -> dict:
    """gaugeModels.get — thresholds/units for a single gauge model."""
    return _request("GET", f"gaugeModels/{gauge_model_id}", api_key, **kw)


def batch_get_gauge_models(
    api_key: str, names: Sequence[str], **kw
) -> List[dict]:
    """gaugeModels.batchGet — models for a list of `gaugeModels/{id}` names."""
    out: List[dict] = []
    for i in range(0, len(names), 1000):
        chunk = names[i : i + 1000]
        data = _request(
            "GET",
            "gaugeModels:batchGet",
            api_key,
            params=_repeated("names", chunk),
            **kw,
        )
        out.extend(data.get("gaugeModels", []))
    return out


# ─── floodStatus ───────────────────────────────────────────────────────────


def search_latest_flood_status_by_area(
    api_key: str,
    *,
    region_code: Optional[str] = None,
    loop: Optional[dict] = None,
    cutoff_time: Optional[str] = None,
    include_non_quality_verified: bool = False,
    page_size: int = 20000,
    max_pages: int = 50,
    **kw,
) -> List[dict]:
    """floodStatus.searchLatestFloodStatusByArea — latest status per gauge in
    a region or loop. This is the primary real-time visualization feed."""
    body = _area_body(region_code, loop)
    body.update(
        {
            "pageSize": page_size,
            "includeNonQualityVerified": include_non_quality_verified,
        }
    )
    if cutoff_time:
        body["cutoffTime"] = cutoff_time
    out: List[dict] = []
    token: Optional[str] = None
    for _ in range(max_pages):
        if token:
            body["pageToken"] = token
        data = _request(
            "POST",
            "floodStatus:searchLatestFloodStatusByArea",
            api_key,
            json_body=body,
            **kw,
        )
        out.extend(data.get("floodStatuses", []))
        token = data.get("nextPageToken")
        if not token:
            break
    return out


def query_latest_flood_status_by_gauge_ids(
    api_key: str,
    gauge_ids: Sequence[str],
    *,
    cutoff_time: Optional[str] = None,
    **kw,
) -> List[dict]:
    """floodStatus.queryLatestFloodStatusByGaugeIds — latest status for an
    explicit list of gauges."""
    out: List[dict] = []
    ids = list(gauge_ids)
    for i in range(0, len(ids), 20000):
        chunk = ids[i : i + 20000]
        params = _repeated("gaugeIds", chunk)
        if cutoff_time:
            params.append(("cutoffTime", cutoff_time))
        data = _request(
            "GET",
            "floodStatus:queryLatestFloodStatusByGaugeIds",
            api_key,
            params=params,
            **kw,
        )
        out.extend(data.get("floodStatuses", []))
    return out


# ─── flashFloods / significantEvents ───────────────────────────────────────


def search_flash_floods(
    api_key: str,
    *,
    country_codes: Optional[Sequence[str]] = None,
    page_size: int = 10000,
    max_pages: int = 20,
    **kw,
) -> List[dict]:
    """flashFloods.search — latest active/forecast flash-flood events. Each
    event references areas via serializedPolygon ids (no point geometry)."""
    body: Dict[str, Any] = {"pageSize": page_size}
    if country_codes:
        body["countryCodes"] = list(country_codes)
    out: List[dict] = []
    token: Optional[str] = None
    for _ in range(max_pages):
        if token:
            body["pageToken"] = token
        data = _request(
            "POST", "flashFloods:search", api_key, json_body=body, **kw
        )
        out.extend(data.get("flashFloodEvents", []))
        token = data.get("nextPageToken")
        if not token:
            break
    return out


def search_significant_events(
    api_key: str,
    *,
    page_size: int = 1000,
    max_pages: int = 20,
    **kw,
) -> List[dict]:
    """significantEvents.search — high-probability/high-impact flood events,
    covering areas without quality-verified gauges. Geometry via polygon id."""
    body: Dict[str, Any] = {"pageSize": page_size}
    out: List[dict] = []
    token: Optional[str] = None
    for _ in range(max_pages):
        if token:
            body["pageToken"] = token
        data = _request(
            "POST", "significantEvents:search", api_key, json_body=body, **kw
        )
        out.extend(data.get("significantEvents", []))
        token = data.get("nextPageToken")
        if not token:
            break
    return out


# ─── serializedPolygons ────────────────────────────────────────────────────


def get_serialized_polygon(api_key: str, polygon_id: str, **kw) -> dict:
    """serializedPolygons.get — KML for an inundation/notification polygon."""
    return _request(
        "GET", f"serializedPolygons/{polygon_id}", api_key, **kw
    )


def get_polygons_batch(
    api_key: str,
    polygon_ids: Iterable[str],
    *,
    max_workers: int = 8,
    **kw,
) -> Dict[str, List[List[Tuple[float, float]]]]:
    """Fetch many serialized polygons concurrently → {polygon_id: rings}.

    Polygons that fail (404, throttled past back-off, …) are silently skipped
    so one bad id never blocks a map render. Order-preserving and de-duped.
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed

    ids = [p for p in dict.fromkeys(polygon_ids) if p]
    out: Dict[str, List[List[Tuple[float, float]]]] = {}
    if not ids:
        return out

    def _one(pid: str):
        data = get_serialized_polygon(api_key, pid, **kw)
        return pid, kml_to_rings(data.get("kml", ""))

    with ThreadPoolExecutor(max_workers=min(max_workers, len(ids))) as ex:
        futures = [ex.submit(_one, pid) for pid in ids]
        for fut in as_completed(futures):
            try:
                pid, rings = fut.result()
            except FloodApiError:
                continue
            if rings:
                out[pid] = rings
    return out


_KML_COORD_RE = re.compile(r"<coordinates>\s*(.*?)\s*</coordinates>", re.S)


def kml_to_rings(kml: str) -> List[List[Tuple[float, float]]]:
    """Parse a serialized-polygon KML string into rings of (lat, lon) points
    (folium order). Handles multiple <coordinates> blocks (multi-polygon)."""
    rings: List[List[Tuple[float, float]]] = []
    for block in _KML_COORD_RE.findall(kml or ""):
        ring: List[Tuple[float, float]] = []
        for tok in block.replace("\n", " ").split():
            parts = tok.split(",")
            if len(parts) >= 2:
                try:
                    lon, lat = float(parts[0]), float(parts[1])
                except ValueError:
                    continue
                ring.append((lat, lon))
        if len(ring) >= 3:
            rings.append(ring)
    return rings


# ─── flattening helpers (API JSON → flat dict rows for tables/maps) ─────────


def flood_status_to_row(fs: dict) -> dict:
    """Flatten a FloodStatus object into a flat dict for DataFrame/map use."""
    loc = fs.get("gaugeLocation", {}) or {}
    rng = fs.get("forecastTimeRange", {}) or {}
    change = (fs.get("forecastChange", {}) or {}).get("valueChange", {}) or {}
    imap_set = fs.get("inundationMapSet", {}) or {}
    polygon_ids = [
        m.get("serializedPolygonId")
        for m in imap_set.get("inundationMaps", [])
        if m.get("serializedPolygonId")
    ]
    return {
        "gaugeId": fs.get("gaugeId"),
        "severity": fs.get("severity", "UNKNOWN"),
        "forecastTrend": fs.get("forecastTrend"),
        "qualityVerified": fs.get("qualityVerified"),
        "lat": loc.get("latitude"),
        "lon": loc.get("longitude"),
        "issuedTime": fs.get("issuedTime"),
        "forecastStart": rng.get("start"),
        "forecastEnd": rng.get("end"),
        "changeLower_m": change.get("lowerBound"),
        "changeUpper_m": change.get("upperBound"),
        "mapInferenceType": fs.get("mapInferenceType"),
        "inundationMapType": imap_set.get("inundationMapType"),
        "source": fs.get("source"),
        "serializedPolygonIds": ",".join(polygon_ids) if polygon_ids else None,
        "serializedNotificationPolygonId": fs.get(
            "serializedNotificationPolygonId"
        ),
    }


def flash_flood_to_row(ev: dict) -> dict:
    """Flatten a FlashFloodEvent into a flat dict (geometry stays as polygon ids)."""
    return {
        "forecastIssueTime": ev.get("forecastIssueTime"),
        "forecastPeriodHours": ev.get("forecastPeriodHours"),
        "affectedCountryCodes": ",".join(ev.get("affectedCountryCodes", []) or []),
        "likelyAffectedPolygonId": ev.get("likelyAffectedPolygonId"),
        "highlyLikelyAffectedPolygonId": ev.get("highlyLikelyAffectedPolygonId"),
        "eventPolygonId": ev.get("eventPolygonId"),
    }


def significant_event_to_row(ev: dict) -> dict:
    """Flatten a SignificantEvent into a flat dict (geometry via eventPolygonId)."""
    interval = ev.get("eventInterval", {}) or {}
    end = interval.get("endTime") or interval.get("minimumEndTime")
    return {
        "startTime": interval.get("startTime"),
        "endTime": end,
        "endIsMinimum": bool(
            interval.get("minimumEndTime") and not interval.get("endTime")
        ),
        "affectedCountryCodes": ",".join(ev.get("affectedCountryCodes", []) or []),
        "affectedPopulation": ev.get("affectedPopulation"),
        "areaKm2": ev.get("areaKm2"),
        "gaugeIds": ",".join(ev.get("gaugeIds", []) or []),
        "eventPolygonId": ev.get("eventPolygonId"),
    }


def gauge_to_row(g: dict) -> dict:
    """Flatten a Gauge object into a flat dict."""
    loc = g.get("location", {}) or {}
    return {
        "gaugeId": g.get("gaugeId"),
        "siteName": g.get("siteName"),
        "river": g.get("river"),
        "source": g.get("source"),
        "countryCode": g.get("countryCode"),
        "qualityVerified": g.get("qualityVerified"),
        "hasModel": g.get("hasModel"),
        "lat": loc.get("latitude"),
        "lon": loc.get("longitude"),
    }
