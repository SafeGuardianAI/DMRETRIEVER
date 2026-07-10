"""viirs.py — VIIRS nighttime-lights power-outage detection via Earth Engine.

Package C deliverable: flooded areas that go dark. Compares a pre-event
baseline composite of VIIRS Black Marble nighttime radiance against the
event-window composite; pixels that were reliably lit before the flood and
lost most of their radiance during it are flagged as probable outages —
an independent, physical impact signal that complements SAR inundation
(power loss often extends beyond the waterline).

Collection: ``NASA/VIIRS/002/VNP46A2`` (Black Marble daily, 500 m,
BRDF-corrected + gap-filled DNB radiance, moonlight-adjusted). Detection is
RATIO based (event/baseline), so absolute radiometric scale cancels out:

    outage := baseline >= min_lit_radiance
              AND event < (1 - drop_fraction) * baseline

Cloud contamination is handled twice: per-day poor-quality pixels are masked
via ``Mandatory_Quality_Flag``, and both sides use multi-day MEDIAN
composites so a few overcast monsoon nights don't read as an outage. Still,
during peak monsoon persistent cloud can shrink usable coverage — check
``valid_fraction`` in the result before trusting a low outage count.

Earth Engine must be authenticated once (`earthengine authenticate`) with a
registered Cloud project (``ee_project`` / ``$EE_PROJECT``). All EE imports
are lazy so importing this module never requires earthengine-api.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional
from urllib.request import urlopen

VNP46A2 = "NASA/VIIRS/002/VNP46A2"
NTL_BAND = "Gap_Filled_DNB_BRDF_Corrected_NTL"
QUALITY_BAND = "Mandatory_Quality_Flag"  # 0 good, 1 good (backup algo), 2 poor
PIXEL_SCALE_M = 500

# A pixel must average at least this radiance (dataset units, nW/cm²/sr)
# across the baseline to count as "lit" — keeps unlit floodplain and river
# char from registering as outages when noise fluctuates around zero.
DEFAULT_MIN_LIT_RADIANCE = 1.0
# Radiance must fall by at least this fraction of baseline to flag an outage.
DEFAULT_DROP_FRACTION = 0.5
DEFAULT_BASELINE_DAYS = 30


class ViirsError(RuntimeError):
    """EE not available / not authenticated / no usable nighttime scenes."""


@dataclass
class ViirsOutage:
    """Outage detection result over one event bbox + window."""
    baseline_start: str          # YYYY-MM-DD
    baseline_end: str
    event_start: str
    event_end: str
    lit_km2: float               # baseline lit area
    outage_km2: float            # lit area that went dark during the event
    outage_fraction: float       # outage_km2 / lit_km2 (0 when nothing lit)
    valid_fraction: float        # AOI fraction with usable (cloud-free) data
    thumb_png: Optional[bytes]   # side-by-side-able outage overlay thumbnail
    outage_geojson: Optional[dict]  # dissolved outage polygons (if vectorized)


def _ensure_ee(ee_project: Optional[str]):
    """Import + initialize Earth Engine idempotently. Returns the `ee` module."""
    try:
        import ee  # noqa: PLC0415  (lazy by design)
    except ImportError as exc:  # pragma: no cover - env dependent
        raise ViirsError(
            "earthengine-api not installed. `pip install earthengine-api`."
        ) from exc
    try:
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
        raise ViirsError(
            f"Earth Engine init failed: {exc}. Run `earthengine authenticate` "
            "once and pass a registered Cloud project (ee_project / $EE_PROJECT)."
        ) from exc
    return ee


def _rect(ee, bbox):
    w, s, e, n = (float(v) for v in bbox)
    return ee.Geometry.Rectangle([w, s, e, n], proj="EPSG:4326", geodesic=False)


def _median_ntl(ee, aoi, start: datetime, end: datetime):
    """Quality-masked median NTL composite over [start, end)."""
    col = (
        ee.ImageCollection(VNP46A2)
        .filterBounds(aoi)
        .filterDate(start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d"))
        .map(lambda img: img.select(NTL_BAND)
             .updateMask(img.select(QUALITY_BAND).lt(2)))
    )
    return ee.Image(col.median()), col.size()


def fetch_outage(
    bbox,
    event_start: datetime,
    event_end: datetime,
    *,
    ee_project: Optional[str] = None,
    baseline_days: int = DEFAULT_BASELINE_DAYS,
    min_lit_radiance: float = DEFAULT_MIN_LIT_RADIANCE,
    drop_fraction: float = DEFAULT_DROP_FRACTION,
    vectorize: bool = False,
    thumb: bool = True,
) -> ViirsOutage:
    """Detect nighttime-lights loss over `bbox` during the event window.

    bbox is (minx, miny, maxx, maxy) in EPSG:4326, matching batch.Event.
    Baseline = the `baseline_days` ending the day before `event_start`.
    Raises ViirsError when either side has no usable acquisitions.
    """
    ee = _ensure_ee(ee_project)
    aoi = _rect(ee, bbox)

    base_end = event_start
    base_start = base_end - timedelta(days=baseline_days)
    baseline, n_base = _median_ntl(ee, aoi, base_start, base_end)
    event, n_event = _median_ntl(ee, aoi, event_start,
                                 event_end + timedelta(days=1))
    if int(n_base.getInfo()) == 0 or int(n_event.getInfo()) == 0:
        raise ViirsError(
            f"No usable VNP46A2 acquisitions (baseline={int(n_base.getInfo())},"
            f" event={int(n_event.getInfo())}) — window too recent or fully"
            " cloud-masked."
        )

    lit = baseline.gte(min_lit_radiance)
    outage = lit.And(event.lt(baseline.multiply(1.0 - drop_fraction)))
    valid = baseline.mask().And(event.mask())

    px_km2 = ee.Image.pixelArea().divide(1e6)
    stats = ee.Dictionary(
        px_km2.addBands([
            px_km2.updateMask(lit).rename("lit"),
            px_km2.updateMask(outage).rename("outage"),
            px_km2.updateMask(valid).rename("valid"),
        ]).reduceRegion(
            reducer=ee.Reducer.sum(),
            geometry=aoi,
            scale=PIXEL_SCALE_M,
            maxPixels=1e10,
        )
    ).getInfo()
    area_km2 = float(stats.get("area") or 0.0)
    lit_km2 = float(stats.get("lit") or 0.0)
    outage_km2 = float(stats.get("outage") or 0.0)
    valid_km2 = float(stats.get("valid") or 0.0)

    thumb_png = None
    if thumb:
        # Baseline lights in grayscale, outages painted red on top.
        vis = baseline.visualize(min=0, max=30, palette=["000000", "ffffff"])
        overlay = outage.selfMask().visualize(palette=["ff3b30"])
        url = ee.ImageCollection([vis, overlay]).mosaic().getThumbURL({
            "region": aoi, "dimensions": _auto_dims(bbox), "format": "png",
        })
        with urlopen(url, timeout=120) as resp:  # noqa: S310 (EE-issued URL)
            thumb_png = resp.read()

    outage_geojson = None
    if vectorize:
        fc = outage.selfMask().reduceToVectors(
            geometry=aoi, scale=PIXEL_SCALE_M, maxPixels=1e10,
            geometryType="polygon", eightConnected=True,
        )
        outage_geojson = fc.getInfo()

    return ViirsOutage(
        baseline_start=base_start.strftime("%Y-%m-%d"),
        baseline_end=base_end.strftime("%Y-%m-%d"),
        event_start=event_start.strftime("%Y-%m-%d"),
        event_end=event_end.strftime("%Y-%m-%d"),
        lit_km2=round(lit_km2, 2),
        outage_km2=round(outage_km2, 2),
        outage_fraction=round(outage_km2 / lit_km2, 4) if lit_km2 else 0.0,
        valid_fraction=round(valid_km2 / area_km2, 4) if area_km2 else 0.0,
        thumb_png=thumb_png,
        outage_geojson=outage_geojson,
    )


def _auto_dims(bbox, gsd_m: float = PIXEL_SCALE_M, lo: int = 256,
               hi: int = 1024) -> int:
    """Thumbnail longest side (px) rendering `bbox` near native 500 m GSD."""
    w, s, e, n = (float(v) for v in bbox)
    lat = math.radians((s + n) / 2.0)
    dlon_m = abs(e - w) * 111_320.0 * max(math.cos(lat), 0.1)
    dlat_m = abs(n - s) * 111_320.0
    px = int(round(max(dlon_m, dlat_m) / max(gsd_m, 1.0)))
    return max(lo, min(hi, px))


def outage_to_row(o: ViirsOutage) -> dict:
    """Flatten a ViirsOutage into a flat dict for DataFrame/table use."""
    return {
        "baseline_start": o.baseline_start,
        "baseline_end": o.baseline_end,
        "event_start": o.event_start,
        "event_end": o.event_end,
        "lit_km2": o.lit_km2,
        "outage_km2": o.outage_km2,
        "outage_fraction": o.outage_fraction,
        "valid_fraction": o.valid_fraction,
    }
