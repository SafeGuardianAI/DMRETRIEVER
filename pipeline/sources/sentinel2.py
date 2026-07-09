"""sentinel2.py — Sentinel-2 true-color (RGB) before/after thumbnails via Earth Engine.

Companion to the SAR change-detection overlay. Where SAR answers "did the area
inundate?", these optical thumbnails let a human eyeball the scene just before
and just after the flood window — a sanity check that the polygon is over real
land/water and not, say, permanent river.

Scene selection ("first sunny day"):
  * before -> the acquisition NEAREST to (but on/before) the event start with
    scene cloud cover < ``max_cloud`` percent;
  * after  -> the acquisition NEAREST to (but on/after) the event end with
    scene cloud cover < ``max_cloud`` percent.
The search window starts at ``search_days`` and auto-widens (×2, ×3) when no
clear scene is found close to the event.

Collection: ``COPERNICUS/S2_SR_HARMONIZED`` (Level-2A surface reflectance, with
the 2022 processing-baseline offset harmonized away). True color = B4/B3/B2.

Earth Engine must be authenticated once (`earthengine authenticate`) and a
registered Cloud project supplied (``ee_project`` / ``$EE_PROJECT``). All EE
imports are lazy so importing this module never requires earthengine-api.

Cloud filter is SCENE-level (``CLOUDY_PIXEL_PERCENTAGE``), not AOI-clipped, so a
tile flagged cloudy may still be clear over a small AOI (and vice versa). Good
enough for an eyeball check; tighten ``max_cloud`` if scenes look hazy.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional
from urllib.request import urlopen

# Sentinel-2 Level-2A surface reflectance, harmonized across processing
# baselines. SR coverage is global from ~2019; older events may return nothing.
S2_COLLECTION = "COPERNICUS/S2_SR_HARMONIZED"
RGB_BANDS = ["B4", "B3", "B2"]
# True-color stretch for SR (reflectance ×10000). 0..3000 is a good monsoon-
# season default; gamma lifts the mid-tones so flooded/vegetated land reads.
DEFAULT_VIS = {"min": 0, "max": 3000, "gamma": 1.1}
S2_EPOCH = datetime(2019, 1, 1)  # below this, SR_HARMONIZED is sparse/absent

# Sentinel-2 true-color native ground sample distance. We size thumbnails to
# this so a large AOI keeps full detail and a small AOI isn't asked to render
# below native (which bakes blocky 10 m pixels into the PNG).
NATIVE_GSD_M = 10.0
# Thumbnail pixel bounds: floor keeps tiny upazila AOIs from arriving as a
# postage stamp; ceiling caps the EE download / browser memory for huge AOIs.
MIN_THUMB_PX = 512
MAX_THUMB_PX = 2048

# Dynamic World (GOOGLE/DYNAMICWORLD/V1) — 10 m near-real-time land cover derived
# from Sentinel-2, so it aligns with our scenes. We overlay surface water: the
# mean per-pixel `water` probability over a window bracketing the scene, masked
# below a threshold so only water paints (everything else stays transparent).
DW_COLLECTION = "GOOGLE/DYNAMICWORLD/V1"
DW_WATER_HEX = "#419BDF"  # Dynamic World's canonical water blue
DW_WATER_WINDOW_DAYS = 16  # ± around the scene date (a few S2 revisits)
DW_WATER_THRESHOLD = 0.5   # min mean water probability to paint a pixel


class Sentinel2Error(RuntimeError):
    """EE not available / not authenticated / no clear scene found."""


@dataclass
class S2Scene:
    """One resolved true-color acquisition (static thumbnail)."""
    side: str               # "before" | "after"
    date: str               # YYYY-MM-DD (acquisition date, UTC)
    cloud: Optional[float]  # scene CLOUDY_PIXEL_PERCENTAGE
    png: bytes              # rendered RGB thumbnail
    days_from_event: int    # |acquisition - anchor| in days (how far we searched)


@dataclass
class S2TileScene:
    """One resolved acquisition as an interactive XYZ tile layer (zoomable to
    native 10 m, no thumbnail pixel cap)."""
    side: str               # "before" | "after"
    date: str               # YYYY-MM-DD (acquisition date, UTC)
    cloud: Optional[float]  # scene CLOUDY_PIXEL_PERCENTAGE
    tile_url: str           # XYZ template …/{z}/{x}/{y}
    days_from_event: int    # |acquisition - anchor| in days
    water_tile_url: Optional[str] = None  # Dynamic World water overlay (XYZ)


def _ensure_ee(ee_project: Optional[str]):
    """Import + initialize Earth Engine idempotently. Returns the `ee` module."""
    try:
        import ee  # noqa: PLC0415  (lazy by design)
    except ImportError as exc:  # pragma: no cover - env dependent
        raise Sentinel2Error(
            "earthengine-api not installed. `pip install earthengine-api`."
        ) from exc
    try:
        # Cheap probe: succeeds only if already initialized + authed.
        ee.Number(1).getInfo()
        return ee
    except Exception:
        pass
    try:
        if ee_project:
            ee.Initialize(project=ee_project)
        else:
            ee.Initialize()
    except Exception as exc:
        raise Sentinel2Error(
            f"Earth Engine init failed: {exc}. Run `earthengine authenticate` "
            "once and pass a registered Cloud project (ee_project / $EE_PROJECT)."
        ) from exc
    return ee


def _rect(ee, bbox):
    w, s, e, n = (float(v) for v in bbox)
    return ee.Geometry.Rectangle([w, s, e, n], proj="EPSG:4326", geodesic=False)


def _auto_dims(bbox, gsd_m: float = NATIVE_GSD_M) -> int:
    """Thumbnail longest-side pixels to render `bbox` at ~`gsd_m` per pixel.

    Converts the bbox's wider span (deg) to metres at the AOI latitude, divides
    by the target GSD, and clamps to [MIN_THUMB_PX, MAX_THUMB_PX]. Sizing to
    native 10 m means large AOIs keep detail and small AOIs aren't rendered
    below native (which is what made the old fixed 640 px look blocky).
    """
    w, s, e, n = (float(v) for v in bbox)
    lat = math.radians((s + n) / 2.0)
    dlon_m = abs(e - w) * 111_320.0 * max(math.cos(lat), 0.1)
    dlat_m = abs(n - s) * 111_320.0
    span_m = max(dlon_m, dlat_m)
    px = int(round(span_m / max(gsd_m, 1.0)))
    return max(MIN_THUMB_PX, min(MAX_THUMB_PX, px))


def _nearest_clear_scene(ee, aoi, anchor, side, max_cloud, search_days):
    """Nearest clear S2 image to `anchor` on the given side, widening the window.

    Returns (ee.Image, widen_days) or (None, None) if nothing clear was found
    even after widening to 3× search_days.
    """
    anchor_ms = ee.Date(anchor.strftime("%Y-%m-%d"))
    for mult in (1, 2, 3):
        days = search_days * mult
        if side == "before":
            lo, hi = anchor_ms.advance(-days, "day"), anchor_ms
            sort_desc = True   # latest first => nearest to start
        else:
            lo, hi = anchor_ms, anchor_ms.advance(days, "day")
            sort_desc = False  # earliest first => nearest to end
        coll = (
            ee.ImageCollection(S2_COLLECTION)
            .filterBounds(aoi)
            .filterDate(lo, hi)
            .filter(ee.Filter.lt("CLOUDY_PIXEL_PERCENTAGE", float(max_cloud)))
            .sort("system:time_start", not sort_desc)
        )
        if coll.size().getInfo() > 0:
            return ee.Image(coll.first()), days
    return None, None


def _render(ee, img, aoi, dimensions, vis) -> bytes:
    # Bilinear resampling smooths the up/down-scale to the requested thumbnail
    # size — without it EE uses nearest-neighbour and the 10 m pixels render as
    # hard blocky squares. Must be set on the reflectance image before visualize.
    visual = img.resample("bilinear").visualize(bands=RGB_BANDS, **vis)
    url = visual.getThumbURL(
        {"region": aoi, "dimensions": int(dimensions), "format": "png"}
    )
    with urlopen(url, timeout=120) as resp:  # noqa: S310 (EE-signed URL)
        return resp.read()


def _tile_url(ee, img, vis) -> str:
    """XYZ tile-URL template (`…/{z}/{x}/{y}`) for an interactive slippy map.

    Unlike a thumbnail this has no fixed pixel budget — Leaflet/folium requests
    only the tiles for the current view, so zooming in serves native 10 m
    everywhere. Bilinear resampling keeps zoomed-out tiles smooth.
    """
    params = {"bands": RGB_BANDS, **vis}
    mapid = img.resample("bilinear").getMapId(params)
    return mapid["tile_fetcher"].url_format


def _dw_water_tile_url(
    ee, aoi, center_date: str, *, window_days: int, threshold: float
) -> Optional[str]:
    """Dynamic World surface-water XYZ tiles for a window bracketing
    `center_date` (YYYY-MM-DD). Mean per-pixel `water` probability over the
    window, masked below `threshold` so only water paints (DW blue) and the rest
    is transparent — meant to sit on top of the true-color scene. Returns None
    when no DW imagery covers the window."""
    d = ee.Date(center_date)
    coll = (
        ee.ImageCollection(DW_COLLECTION)
        .filterBounds(aoi)
        .filterDate(d.advance(-window_days, "day"), d.advance(window_days, "day"))
        .select("water")
    )
    if coll.size().getInfo() == 0:
        return None
    mean_water = coll.reduce(ee.Reducer.mean())
    water = mean_water.updateMask(mean_water.gte(float(threshold)))
    mapid = water.visualize(
        min=float(threshold), max=1.0, palette=[DW_WATER_HEX]
    ).getMapId({})
    return mapid["tile_fetcher"].url_format


def _scene_meta(ee, img, anchor) -> tuple[str, Optional[float], int]:
    """One round-trip for (date, scene cloud %, |days from anchor|)."""
    meta = ee.Dictionary({
        "date": img.date().format("YYYY-MM-dd"),
        "cloud": img.get("CLOUDY_PIXEL_PERCENTAGE"),
        "ms": img.date().millis(),
    }).getInfo()
    acq = datetime.utcfromtimestamp(meta["ms"] / 1000.0)
    return (
        str(meta["date"]),
        (None if meta["cloud"] is None else float(meta["cloud"])),
        abs((acq.date() - anchor.date()).days),
    )


def _resolve_side(
    ee, aoi, anchor, side, *, max_cloud, search_days, dimensions, vis
) -> Optional[S2Scene]:
    img, _days = _nearest_clear_scene(ee, aoi, anchor, side, max_cloud, search_days)
    if img is None:
        return None
    date, cloud, days_from = _scene_meta(ee, img, anchor)
    return S2Scene(
        side=side, date=date, cloud=cloud,
        png=_render(ee, img, aoi, dimensions, vis),
        days_from_event=days_from,
    )


def fetch_before_after(
    bbox,
    start_date,
    end_date,
    *,
    max_cloud: float = 20.0,
    search_days: int = 30,
    dimensions: Optional[int] = None,
    ee_project: Optional[str] = None,
    vis: Optional[dict] = None,
) -> dict:
    """Resolve nearest-clear true-color scenes before `start_date` and after
    `end_date` for the AOI `bbox` (W, S, E, N in EPSG:4326).

    ``dimensions`` is the thumbnail's longest side in pixels; when ``None`` it is
    auto-sized to Sentinel-2's native 10 m (clamped to [512, 2048]) so the image
    is neither downsampled below native (blurry) nor rendered above it (blocky).

    Returns ``{"before": S2Scene|None, "after": S2Scene|None}``. Raises
    ``Sentinel2Error`` only on EE/auth failure — a missing clear scene yields a
    ``None`` for that side, not an exception.
    """
    start = start_date if isinstance(start_date, datetime) else _to_dt(start_date)
    end = end_date if isinstance(end_date, datetime) else _to_dt(end_date)
    if start is None or end is None:
        raise Sentinel2Error("event has unparseable start/end dates")

    ee = _ensure_ee(ee_project)
    aoi = _rect(ee, bbox)
    vis = vis or DEFAULT_VIS
    dims = int(dimensions) if dimensions else _auto_dims(bbox)

    out: dict = {"before": None, "after": None}
    for side, anchor in (("before", start), ("after", end)):
        if anchor < S2_EPOCH:
            continue  # pre-Sentinel-2-SR; leave None
        out[side] = _resolve_side(
            ee, aoi, anchor, side,
            max_cloud=max_cloud, search_days=search_days,
            dimensions=dims, vis=vis,
        )
    return out


def fetch_before_after_tiles(
    bbox,
    start_date,
    end_date,
    *,
    max_cloud: float = 20.0,
    search_days: int = 30,
    ee_project: Optional[str] = None,
    vis: Optional[dict] = None,
    with_water: bool = True,
    water_window_days: int = DW_WATER_WINDOW_DAYS,
    water_threshold: float = DW_WATER_THRESHOLD,
) -> dict:
    """Like ``fetch_before_after`` but returns interactive XYZ tile layers
    instead of static PNGs — so a slippy map can zoom each scene to native 10 m
    without any thumbnail size cap.

    With ``with_water`` (default), each scene also carries a ``water_tile_url``:
    a Dynamic World surface-water overlay for a ±``water_window_days`` window
    around that scene, so the before/after comparison shows the change in water
    extent (the flood) on top of the optical imagery.

    Returns::

        {
          "before": S2TileScene | None,
          "after":  S2TileScene | None,
          "center": (lat, lon),          # AOI centroid, for map init
          "bounds": [[s, w], [n, e]],    # for fit_bounds
        }

    Raises ``Sentinel2Error`` only on EE/auth failure.
    """
    start = start_date if isinstance(start_date, datetime) else _to_dt(start_date)
    end = end_date if isinstance(end_date, datetime) else _to_dt(end_date)
    if start is None or end is None:
        raise Sentinel2Error("event has unparseable start/end dates")

    ee = _ensure_ee(ee_project)
    aoi = _rect(ee, bbox)
    vis = vis or DEFAULT_VIS
    w, s, e, n = (float(v) for v in bbox)

    out: dict = {
        "before": None,
        "after": None,
        "center": ((s + n) / 2.0, (w + e) / 2.0),
        "bounds": [[s, w], [n, e]],
    }
    for side, anchor in (("before", start), ("after", end)):
        if anchor < S2_EPOCH:
            continue  # pre-Sentinel-2-SR; leave None
        img, _days = _nearest_clear_scene(
            ee, aoi, anchor, side, max_cloud, search_days
        )
        if img is None:
            continue
        date, cloud, days_from = _scene_meta(ee, img, anchor)
        water_url = None
        if with_water:
            try:
                water_url = _dw_water_tile_url(
                    ee, aoi, date,
                    window_days=water_window_days, threshold=water_threshold,
                )
            except Exception:
                water_url = None  # DW is optional — never fail a scene over it
        out[side] = S2TileScene(
            side=side, date=date, cloud=cloud,
            tile_url=_tile_url(ee, img, vis), days_from_event=days_from,
            water_tile_url=water_url,
        )
    return out


# 3-color water-change palette (pixel-difference classes).
WATER_CHANGE_PALETTE = {
    1: ("#ffffff", "receded",   "water only in BEFORE image"),
    2: ("#38bdf8", "new_water", "additional water only in AFTER image"),
    3: ("#1e3a8a", "permanent", "water present in BOTH images"),
}


def fetch_water_change(
    bbox,
    start_date,
    end_date,
    *,
    ee_project: Optional[str] = None,
    threshold: float = DW_WATER_THRESHOLD,
    before_days: int = 30,
    after_pad_days: int = 3,
    scale_m: float = 10.0,
    thumb_dimensions: Optional[int] = None,
) -> dict:
    """Merged 3-color water-change image from Dynamic World probabilities.

    Preprocessing (pixel differences):
      1. BEFORE composite — mean per-pixel ``water`` probability over
         ``[start - before_days, start)``; binarized at ``threshold``.
      2. AFTER composite — mean over ``[start, end + after_pad_days]``;
         binarized at ``threshold``.
      3. Class image = before + 2*after →
         1 = water only BEFORE (receded; white),
         2 = water only AFTER  (new flood water; clear blue),
         3 = water in BOTH     (permanent water; navy blue),
         0 = no water (masked / transparent).

    Per-class areas come from an unweighted frequencyHistogram at ``scale_m``
    (pixel count × pixel area), the same pattern as the Dynamic World
    statistics tutorial.

    Returns::

        {
          "tile_url": str,                # XYZ template for folium
          "stats_ha": {"receded": float, "new_water": float, "permanent": float},
          "before_window": (iso, iso),
          "after_window":  (iso, iso),
          "center": (lat, lon),
          "bounds": [[s, w], [n, e]],
          "threshold": float,
        }

    Raises ``Sentinel2Error`` on EE/auth failure or when no Dynamic World
    imagery covers one of the windows.
    """
    start = start_date if isinstance(start_date, datetime) else _to_dt(start_date)
    end = end_date if isinstance(end_date, datetime) else _to_dt(end_date)
    if start is None or end is None:
        raise Sentinel2Error("event has unparseable start/end dates")

    ee = _ensure_ee(ee_project)
    aoi = _rect(ee, bbox)
    w, s, e, n = (float(v) for v in bbox)

    b0 = ee.Date(start.strftime("%Y-%m-%d")).advance(-int(before_days), "day")
    b1 = ee.Date(start.strftime("%Y-%m-%d"))
    a0 = b1
    a1 = ee.Date(end.strftime("%Y-%m-%d")).advance(int(after_pad_days), "day")

    def _mean_water(lo, hi, label: str):
        coll = (
            ee.ImageCollection(DW_COLLECTION)
            .filterBounds(aoi)
            .filterDate(lo, hi)
            .select("water")
        )
        if coll.size().getInfo() == 0:
            raise Sentinel2Error(
                f"No Dynamic World imagery in the {label} window — widen "
                "before_days / after_pad_days."
            )
        return coll.reduce(ee.Reducer.mean())

    before_bin = _mean_water(b0, b1, "before").gte(float(threshold))
    after_bin = _mean_water(a0, a1, "after").gte(float(threshold))

    # 0 none · 1 before-only · 2 after-only · 3 both — then mask the 0s.
    cls = before_bin.add(after_bin.multiply(2)).rename("water_change")
    cls_masked = cls.selfMask().clip(aoi)

    palette = [WATER_CHANGE_PALETTE[v][0] for v in (1, 2, 3)]
    vis_img = cls_masked.visualize(min=1, max=3, palette=palette)
    mapid = vis_img.getMapId({})
    tile_url = mapid["tile_fetcher"].url_format
    # Static PNG variant for non-tile consumers (the v3 SVG map overlays a
    # single georeferenced <image> instead of slippy tiles).
    thumb_url = (
        vis_img.getThumbURL(
            {"region": aoi, "dimensions": int(thumb_dimensions), "format": "png"}
        )
        if thumb_dimensions
        else None
    )

    # Unweighted pixel counts per class → hectares (count × scale² / 10⁴).
    stats_ha = {name: 0.0 for _, (_c, name, _d) in WATER_CHANGE_PALETTE.items()}
    try:
        hist = cls_masked.reduceRegion(
            reducer=ee.Reducer.frequencyHistogram().unweighted(),
            geometry=aoi,
            scale=float(scale_m),
            maxPixels=1e10,
            bestEffort=True,
        ).get("water_change").getInfo() or {}
        px_to_ha = (scale_m * scale_m) / 10_000.0
        for key, count in hist.items():
            try:
                _color, name, _desc = WATER_CHANGE_PALETTE[int(float(key))]
            except (KeyError, ValueError):
                continue
            stats_ha[name] = round(float(count) * px_to_ha, 1)
    except Exception:
        pass  # stats are best-effort; the tile layer is the deliverable

    fmt = "%Y-%m-%d"
    return {
        "tile_url": tile_url,
        "thumb_url": thumb_url,
        "stats_ha": stats_ha,
        "before_window": (
            (start - timedelta(days=before_days)).strftime(fmt),
            start.strftime(fmt),
        ),
        "after_window": (
            start.strftime(fmt),
            (end + timedelta(days=after_pad_days)).strftime(fmt),
        ),
        "center": ((s + n) / 2.0, (w + e) / 2.0),
        "bounds": [[s, w], [n, e]],
        "threshold": float(threshold),
    }


def _to_dt(value) -> Optional[datetime]:
    """Best-effort parse of a date string / pandas Timestamp to datetime."""
    if value is None:
        return None
    try:
        import pandas as pd  # noqa: PLC0415
        ts = pd.to_datetime(value, errors="coerce")
        if pd.isna(ts):
            return None
        return ts.to_pydatetime()
    except Exception:
        try:
            return datetime.fromisoformat(str(value)[:19])
        except ValueError:
            return None
