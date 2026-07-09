"""v3 incident-monitor API — the web port of scripts/app_v3.py's dashboard.

One ReportStore over the same on-disk artefacts the Streamlit app reads/writes
(social_signals.json, stream_signals.jsonl, triage_decisions.json,
flood_extent*.geojson, bd-*.geojson, *_lastrun.txt), so triage decisions made
here are visible in Streamlit and vice versa. No new datastore.

    GET  /api/v3/health
    GET  /api/v3/reports          all reports, district-inferred, SAR-flagged
    POST /api/v3/triage           {id, state} -> triage_decisions.json
    GET  /api/v3/snapshot         flow lanes (freshness+setup), REB, missing data
    GET  /api/v3/geo/{layer}      districts | divisions | upazilas | extent

Design doc: docs/v3-web-dashboard-design.md.
"""

from __future__ import annotations

import json
import math
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
DATA_DIR = ROOT / "data"
OUT_DIR = Path(os.getenv("V3_OUTPUT_DIR", SCRIPTS_DIR / "outputs"))

# flood_keywords_bn / flood_channels_watchlist are light, dependency-free
# modules that live next to the pipeline — reuse them instead of duplicating.
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
from flood_channels_watchlist import load_watchlist  # noqa: E402
from flood_keywords_bn import PLACES  # noqa: E402

router = APIRouter(prefix="/api/v3", tags=["v3"])

# ─── constants (mirrors app_v3.py) ──────────────────────────────────────────

KPI_TARGETS = {"reports": 500, "with_images": 100, "verified": 100, "districts": 64}

FRESHNESS_WARNINGS = {  # seconds before a lane shows as stale
    "gdelt": 86_400, "reliefweb": 86_400, "rss": 21_600, "youtube": 86_400,
    "bluesky": 300, "mastodon": 3_600, "telegram": 1_800, "facebook": 3_600,
    "sar": 604_800,
}

VALID_TRIAGE_STATES = {"verified", "rejected", "need_more", "pending"}

# Old/new romanizations -> the spelling the bd-*.geojson files use.
_GEO_ALIASES = {
    "chittagong": "Chattogram",
    "comilla": "Cumilla",
    "barisal": "Barishal",
    "moulvibazar": "Maulvibazar",
    "jessore": "Jashore",
}

# (needle, canonical EN name) pairs for district inference, both scripts;
# "Bangladesh" places nothing at district level.
_DISTRICT_LOOKUP: list[tuple[str, str]] = [
    pair
    for bn, en in PLACES
    if en != "Bangladesh"
    for pair in ((en.lower(), en), (bn, en))
]


def _canonical_district(en: str) -> str:
    return _GEO_ALIASES.get(en.lower(), en)


# ─── gazetteer: all 64 districts + 544 upazilas from the local geojsons ─────
# PLACES covers only ~24 districts; the on-disk admin files carry every name
# in both scripts. Upazila hits give ~10× tighter pin placement than district
# centroids — e.g. "কোটালীপাড়া" (Kotalipara upazila) now places, where the
# old lookup returned nothing.

import re as _re


@dataclass
class GazEntry:
    needle: str          # lowercase EN name or raw BN name
    is_bn: bool
    kind: str            # "upazila" | "district"
    district: str        # canonical district (geojson spelling)
    name: str            # display name of the matched unit
    lat: float
    lon: float
    pattern: Any = None  # compiled regex for EN needles


_gazetteer_cache: list[GazEntry] | None = None
_MIN_NEEDLE_LEN = 4  # short names ("Feni" ok at 4) — below this, false hits win

# Bangla i-kar/u-kar spelling variants are pervasive in place names — news
# writes কোটালীপাড়া (long ī) where the gazetteer has কোটালিপাড়া (short i).
# Normalizing both sides to the short forms makes them comparable.
_BN_NORM = str.maketrans({"ী": "ি", "ূ": "ু"})


def _bn_norm(s: str) -> str:
    return s.translate(_BN_NORM)


def _geom_centroid(geometry: dict) -> tuple[float, float] | None:
    try:
        from shapely.geometry import shape

        c = shape(geometry).centroid
        return (float(c.y), float(c.x))
    except Exception:
        return None


def _gazetteer() -> list[GazEntry]:
    """Upazilas first (most specific), then districts. Built once."""
    global _gazetteer_cache
    if _gazetteer_cache is not None:
        return _gazetteer_cache
    entries: list[GazEntry] = []

    def add(en: str | None, bn: str | None, kind: str, district: str,
            name: str, lat: float, lon: float) -> None:
        if en and len(en) >= _MIN_NEEDLE_LEN:
            low = en.lower()
            entries.append(GazEntry(
                needle=low, is_bn=False, kind=kind, district=district,
                name=name, lat=lat, lon=lon,
                pattern=_re.compile(r"\b" + _re.escape(low) + r"\b"),
            ))
        if bn and len(bn) >= _MIN_NEEDLE_LEN:
            entries.append(GazEntry(
                needle=_bn_norm(bn), is_bn=True, kind=kind, district=district,
                name=name, lat=lat, lon=lon,
            ))

    upz = DATA_DIR / "bd-upazilas.geojson"
    if upz.exists():
        try:
            gj = json.loads(upz.read_text(encoding="utf-8"))
            for f in gj.get("features", []):
                p = f.get("properties", {})
                cen = _geom_centroid(f.get("geometry") or {})
                if not cen or not p.get("district_name"):
                    continue
                add(p.get("name"), p.get("bn_name"), "upazila",
                    p["district_name"], str(p.get("name")), cen[0], cen[1])
        except Exception:
            pass

    for name, (lat, lon) in _district_centroids().items():
        add(name, None, "district", name, name, lat, lon)
    # BN district names + old romanizations come from PLACES (Chittagong,
    # Comilla, Barisal, … map onto the geojson spellings via _GEO_ALIASES).
    for bn, en in PLACES:
        if en == "Bangladesh":
            continue
        canon = _canonical_district(en)
        cen = _district_centroids().get(canon)
        if cen is None:
            continue
        add(en if en != canon else None, bn, "district", canon,
            canon, cen[0], cen[1])

    entries.sort(key=lambda e: (e.kind != "upazila", -len(e.needle)))
    _gazetteer_cache = entries
    return entries


def _infer_location(text: str | None) -> GazEntry | None:
    """Most specific gazetteer hit in the text (upazila beats district)."""
    if not text:
        return None
    low = text.lower()
    bn_text = _bn_norm(text)
    for e in _gazetteer():
        if e.is_bn:
            if e.needle in bn_text:
                return e
        elif e.pattern.search(low):
            return e
    return None


# ─── small ports from app_v3.py ─────────────────────────────────────────────


def _parse_signal_date(raw: str | None) -> datetime | None:
    if not raw:
        return None
    raw = raw.strip()
    for fmt in ("%Y%m%dT%H%M%SZ", "%Y%m%d%H%M%S"):
        try:
            return datetime.strptime(raw, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    try:
        d = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _signal_report_id(s: dict[str, Any]) -> str:
    return s.get("url") or (s.get("source", "") + "::" + (s.get("title") or "")[:80])


def _infer_district(text: str | None) -> str | None:
    if not text:
        return None
    low = text.lower()
    for needle, en in _DISTRICT_LOOKUP:
        if needle in low or needle in text:
            return _canonical_district(en)
    return None


def _load_signals() -> list[dict[str, Any]]:
    """Stream entries take precedence over batch entries with the same id."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    stream = OUT_DIR / "stream_signals.jsonl"
    if stream.exists():
        for ln in stream.read_text(encoding="utf-8").splitlines():
            try:
                s = json.loads(ln)
            except ValueError:
                continue  # half-written tail line while the stream is live
            rid = _signal_report_id(s)
            if rid not in seen:
                seen.add(rid)
                out.append(s)
    batch = OUT_DIR / "social_signals.json"
    if batch.exists():
        try:
            for s in json.loads(batch.read_text(encoding="utf-8")).get("signals", []):
                rid = _signal_report_id(s)
                if rid not in seen:
                    seen.add(rid)
                    out.append(s)
        except ValueError:
            pass
    return out


def _triage_path() -> Path:
    return OUT_DIR / "triage_decisions.json"


def _load_triage_decisions() -> dict[str, Any]:
    p = _triage_path()
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


# ─── geo: district centroids + SAR containment ─────────────────────────────


_centroids_cache: dict[str, tuple[float, float]] | None = None


def _district_centroids() -> dict[str, tuple[float, float]]:
    """name -> (lat, lon) from bd-districts.geojson properties."""
    global _centroids_cache
    if _centroids_cache is None:
        out: dict[str, tuple[float, float]] = {}
        p = DATA_DIR / "bd-districts.geojson"
        if p.exists():
            try:
                gj = json.loads(p.read_text(encoding="utf-8"))
                for f in gj.get("features", []):
                    pr = f.get("properties", {})
                    if pr.get("name") and pr.get("lat") and pr.get("lon"):
                        out[pr["name"]] = (float(pr["lat"]), float(pr["lon"]))
            except Exception:
                pass
        _centroids_cache = out
    return _centroids_cache


def _extent_source_path() -> Path | None:
    for name in ("flood_extent_simplified.geojson", "flood_extent.geojson"):
        p = OUT_DIR / name
        if p.exists():
            return p
    return None


_extent_cache: tuple[float, Any] | None = None  # (src mtime, prepared union)
_extent_lock = __import__("threading").Lock()


def _extent_union():
    """Prepared shapely union of the *web* flood extent, cached by mtime.

    Containment is checked against the same simplified geometry the browser
    renders, so the inside/outside flag always matches what the operator sees
    on the map — and the union stays cheap (the raw vectorization takes
    minutes to union; the web extent takes well under a second). The lock
    keeps concurrent first requests from recomputing it in parallel.
    """
    global _extent_cache
    src = _web_extent_path()
    if src is None:
        return None
    mtime = src.stat().st_mtime
    with _extent_lock:
        if _extent_cache is not None and _extent_cache[0] == mtime:
            return _extent_cache[1]
        try:
            from shapely import prepare, union_all
            from shapely.geometry import shape

            gj = json.loads(src.read_text(encoding="utf-8"))
            geoms = []
            for f in gj.get("features", []):
                try:
                    geoms.append(shape(f["geometry"]))
                except Exception:
                    continue
            if not geoms:
                return None
            union = union_all(geoms)
            prepare(union)
            _extent_cache = (mtime, union)
            return union
        except Exception:
            return None


def _sar_flag(lat: float | None, lon: float | None) -> str:
    if lat is None or lon is None:
        return "no_location"
    union = _extent_union()
    if union is None:
        return "no_extent"
    from shapely.geometry import Point

    return "inside" if union.intersects(Point(lon, lat)) else "outside"


_WEB_EXTENT_TOLERANCE = 0.004  # ~400 m — coarse but honest at country zoom


def _web_extent_path() -> Path | None:
    """A browser-light SAR extent: simplify + drop slivers, cached next to the
    source and rebuilt when the source changes."""
    src = _extent_source_path()
    if src is None:
        return None
    cache = OUT_DIR / "flood_extent_web.geojson"
    if cache.exists() and cache.stat().st_mtime >= src.stat().st_mtime:
        return cache
    try:
        from shapely import get_parts, set_precision
        from shapely.geometry import mapping, shape

        gj = json.loads(src.read_text(encoding="utf-8"))
        feats = []
        for f in gj.get("features", []):
            try:
                g = shape(f["geometry"])
            except Exception:
                continue
            # Explode multipolygons: most of the size is thousands of tiny
            # detection patches that are invisible at country zoom.
            for part in get_parts(g) if g.geom_type.startswith("Multi") else [g]:
                if part.area < 5e-5:  # ≈ 0.5 km²
                    continue
                part = set_precision(
                    part.simplify(_WEB_EXTENT_TOLERANCE), 1e-4)
                if part.is_empty:
                    continue
                feats.append({"type": "Feature", "properties": {},
                              "geometry": mapping(part)})
        cache.write_text(
            json.dumps({"type": "FeatureCollection", "features": feats},
                       separators=(",", ":")),
            encoding="utf-8")
        return cache
    except Exception:
        return None


# ─── report store ───────────────────────────────────────────────────────────


_YT_ID_RE = __import__("re").compile(
    r"(?:youtube\.com/watch\?v=|youtu\.be/)([A-Za-z0-9_-]{11})")


def _derive_media_url(s: dict[str, Any]) -> str | None:
    """Explicit media_url, else a derivable one (YouTube thumbnail)."""
    if s.get("media_url"):
        return s["media_url"]
    m = _YT_ID_RE.search(s.get("url") or "")
    if m:
        return f"https://i.ytimg.com/vi/{m.group(1)}/hqdefault.jpg"
    return None


def _build_reports() -> list[dict[str, Any]]:
    decisions = _load_triage_decisions()
    signals = sorted(
        _load_signals(),
        key=lambda s: _parse_signal_date(s.get("date"))
        or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )
    reports: list[dict[str, Any]] = []
    placed_at: dict[str, int] = {}  # jitter counter per placement unit
    for s in signals:
        rid = _signal_report_id(s)
        d = _parse_signal_date(s.get("date"))
        hit = _infer_location(
            (s.get("title") or "") + " " + (s.get("snippet") or ""))
        district = hit.district if hit else None
        lat, lon, placement = s.get("lat"), s.get("lon"), None
        if lat is not None and lon is not None:
            placement = "exact"
            district = district or s.get("place_name")
        elif hit:
            # Spread same-unit pins slightly so they stay clickable.
            n = placed_at.get(hit.name, 0)
            placed_at[hit.name] = n + 1
            jitter = 0.012 if hit.kind == "district" else 0.004
            lat = hit.lat + (n % 9 - 4) * jitter
            lon = hit.lon + ((n * 7) % 9 - 4) * jitter
            placement = hit.kind  # "upazila" | "district"
        else:
            lat = lon = None
        reports.append({
            "id": rid,
            "source": s.get("source", "?"),
            "title": s.get("title") or "",
            "snippet": s.get("snippet") or "",
            "publisher": s.get("publisher") or "",
            "url": s.get("url"),
            "media_url": _derive_media_url(s),
            "date": d.isoformat() if d else None,
            "ts": d.timestamp() if d else None,
            "district": district,
            "place_name": hit.name if hit else None,
            "lat": lat,
            "lon": lon,
            "placement": placement,
            "state": (decisions.get(rid) or {}).get("state") or "pending",
            "sar": _sar_flag(lat, lon),
        })
    return reports


# ─── flow lanes: ingest health + setup state ────────────────────────────────


def _lane_setup(platform: str, watch_counts: dict[str, int]) -> dict[str, Any]:
    """Setup status surfaced *in the lane* (design rule: missing ≠ zero)."""
    if platform == "telegram":
        creds = bool(os.getenv("TELEGRAM_API_ID") and os.getenv("TELEGRAM_API_HASH"))
        session = (SCRIPTS_DIR / "bd_flood_telegram.session").exists()
        if not creds:
            return {"status": "off", "message": "no credentials",
                    "fix": "set TELEGRAM_API_ID / TELEGRAM_API_HASH"}
        if not session:
            return {"status": "action", "message": "login required",
                    "fix": "python scripts/app_v3.py --telegram-login"}
        if not watch_counts.get("telegram"):
            return {"status": "action", "message": "0 channels watched",
                    "fix": "add telegram rows to scripts/flood_channels_watchlist.csv"}
        return {"status": "ok", "message": f"{watch_counts['telegram']} channels"}
    if platform == "facebook":
        if not os.getenv("META_SYSTEM_USER_TOKEN"):
            return {"status": "off", "message": "not configured",
                    "fix": "set META_SYSTEM_USER_TOKEN, then "
                           "python scripts/app_v3.py --fb-pages"}
        if not watch_counts.get("facebook"):
            return {"status": "action", "message": "0 pages watched",
                    "fix": "python scripts/app_v3.py --fb-pages >> watchlist"}
        return {"status": "ok", "message": f"{watch_counts['facebook']} pages"}
    if platform in ("youtube", "bluesky", "mastodon"):
        n = watch_counts.get(platform, 0)
        return {"status": "ok",
                "message": f"{n} watched" if n else "keyword search"}
    return {"status": "ok", "message": "keyword search"}


def _freshness_ts(platform: str, by_source: dict[str, int]) -> float | None:
    """Heartbeat file if present; else the batch artefact mtime — but only for
    lanes that actually produced rows (sources that never ran stay None)."""
    f = OUT_DIR / f"{platform}_lastrun.txt"
    if f.exists():
        return f.stat().st_mtime
    if platform == "sar":
        src = _extent_source_path()
        return src.stat().st_mtime if src else None
    batch = OUT_DIR / "social_signals.json"
    if batch.exists() and any(k.startswith(platform) for k in by_source):
        return batch.stat().st_mtime
    return None


def _reb_state() -> str:
    reb_file = DATA_DIR / "compliance" / "reb_state.json"
    if not reb_file.exists():
        return "unknown"
    try:
        reb = json.loads(reb_file.read_text(encoding="utf-8"))
        expiry = reb.get("expiry_date")
        if expiry and datetime.fromisoformat(expiry) < datetime.now():
            return "expired"
        return "amendment_pending" if reb.get("amendments") else "approved"
    except Exception:
        return "unknown"


# ─── endpoints ──────────────────────────────────────────────────────────────


@router.get("/health")
def health():
    return {
        "ok": True,
        "out_dir": str(OUT_DIR),
        "batch_store": (OUT_DIR / "social_signals.json").exists(),
        "stream_store": (OUT_DIR / "stream_signals.jsonl").exists(),
        "extent": _extent_source_path() is not None,
    }


@router.get("/reports")
def reports():
    window = {}
    batch = OUT_DIR / "social_signals.json"
    if batch.exists():
        try:
            b = json.loads(batch.read_text(encoding="utf-8"))
            window = {"start": b.get("window_start"), "end": b.get("window_end")}
        except ValueError:
            pass
    items = _build_reports()
    return {
        "window": window,
        "count": len(items),
        "reports": items,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


class TriageBody(BaseModel):
    id: str
    state: str


@router.post("/triage")
def triage(body: TriageBody):
    if body.state not in VALID_TRIAGE_STATES:
        raise HTTPException(422, f"state must be one of {sorted(VALID_TRIAGE_STATES)}")
    decisions = _load_triage_decisions()
    if body.state == "pending":
        decisions.pop(body.id, None)  # undo
    else:
        decisions[body.id] = {
            "state": body.state,
            "decided_at": datetime.now(timezone.utc).isoformat(),
        }
    p = _triage_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(decisions, indent=2, ensure_ascii=False),
                 encoding="utf-8")
    return {"ok": True, "id": body.id, "state": body.state}


@router.get("/snapshot")
def snapshot():
    """Everything that is NOT derivable from the reports list client-side:
    lane freshness + setup, REB, missing-data, targets, event state."""
    missing: list[str] = []
    by_source: dict[str, int] = {}
    for s in _load_signals():
        src = s.get("source", "?")
        by_source[src] = by_source.get(src, 0) + 1

    batch = OUT_DIR / "social_signals.json"
    stream = OUT_DIR / "stream_signals.jsonl"
    if not batch.exists() and not stream.exists():
        missing.append(
            f"no report store: neither {batch.name} nor {stream.name} in "
            f"{OUT_DIR} — run `python scripts/app_v3.py --social-only`")

    watch_counts: dict[str, int] = {}
    for row in load_watchlist():
        p = (row.get("platform") or "").strip().lower()
        if p:
            watch_counts[p] = watch_counts.get(p, 0) + 1

    lanes = []
    for platform in ("gdelt", "reliefweb", "rss", "youtube",
                     "bluesky", "mastodon", "telegram", "facebook"):
        lanes.append({
            "key": platform,
            "freshness_ts": _freshness_ts(platform, by_source),
            "warn_after": FRESHNESS_WARNINGS.get(platform, 86_400),
            "setup": _lane_setup(platform, watch_counts),
        })

    for layer in ("districts", "divisions", "upazilas"):
        if not (DATA_DIR / f"bd-{layer}.geojson").exists():
            missing.append(
                f"bd-{layer}.geojson missing — run "
                "`python scripts/build_admin_geojson.py`")
    if _extent_source_path() is None:
        missing.append(f"flood extent geojson missing in {OUT_DIR}")

    return {
        "targets": KPI_TARGETS,
        "lanes": lanes,
        "sar": {"freshness_ts": _freshness_ts("sar", by_source),
                "warn_after": FRESHNESS_WARNINGS["sar"]},
        "event_state": os.getenv("V3_EVENT_STATE", "steady_state"),
        "reb_state": _reb_state(),
        "missing_data": missing,
        "watchlist_rows": sum(watch_counts.values()),
    }


# ─── satellite imagery (Sentinel-1 SAR / Sentinel-2 optical / DW water) ────
# Static georeferenced thumbnails (EE-signed URLs the browser fetches
# directly) — the v3 SVG map overlays one <image>, triage cards show strips.

EE_PROJECT = os.getenv("EARTHENGINE_PROJECT", "disasterrescueai")
S1_COLLECTION = "COPERNICUS/S1_GRD"
S1_VIS = {"min": -25.0, "max": 0.0}  # VV backscatter, dB
S1_BEFORE_DAYS = 45  # pre-event compositing window
S1_AFTER_PAD_DAYS = 10  # extend past event end to catch the next pass
_IMG_THUMB_PX = 1024
_IMG_CACHE: dict[str, tuple[float, dict]] = {}
_IMG_CACHE_TTL_S = 3000  # EE-signed thumb URLs expire; stay well under


def _s1_window_thumb(ee, aoi, lo: str, hi: str) -> dict | None:
    """Median VV backscatter composite over [lo, hi); None when no scenes."""
    coll = (
        ee.ImageCollection(S1_COLLECTION)
        .filterBounds(aoi)
        .filterDate(lo, hi)
        .filter(ee.Filter.listContains("transmitterReceiverPolarisation", "VV"))
        .filter(ee.Filter.eq("instrumentMode", "IW"))
        .select("VV")
    )
    n = coll.size().getInfo()
    if n == 0:
        return None
    url = (
        coll.median()
        .visualize(**S1_VIS)
        .getThumbURL({"region": aoi, "dimensions": _IMG_THUMB_PX, "format": "png"})
    )
    return {"url": url, "window": [lo, hi], "scenes": n}


def _s2_side_thumb(ee, aoi, anchor: datetime, side: str) -> dict | None:
    """Nearest-clear S2 true-color thumb on one side of the anchor date."""
    from pipeline.sources import sentinel2 as s2

    img, _days = s2._nearest_clear_scene(ee, aoi, anchor, side,
                                         max_cloud=20.0, search_days=30)
    if img is None:
        return None
    date, cloud, days_from = s2._scene_meta(ee, img, anchor)
    url = (
        img.resample("bilinear")
        .visualize(bands=s2.RGB_BANDS, **s2.DEFAULT_VIS)
        .getThumbURL({"region": aoi, "dimensions": _IMG_THUMB_PX, "format": "png"})
    )
    return {"url": url, "date": date, "cloud": cloud,
            "days_from_anchor": days_from}


@router.get("/imagery")
def imagery(bbox: str, start: str, end: str, layers: str = "s1,s2,water"):
    """Per-AOI before/after satellite thumbnails.

    bbox = "w,s,e,n" (EPSG:4326) · start/end = YYYY-MM-DD event window ·
    layers ⊆ {s1, s2, water}. Each layer is best-effort: failures land in
    `errors`, never fail the response. Without working EE auth returns
    {"available": false, "reason": ...} so the UI can degrade honestly.
    """
    key = f"{bbox}|{start}|{end}|{layers}"
    now = datetime.now(timezone.utc).timestamp()
    hit = _IMG_CACHE.get(key)
    if hit and now - hit[0] < _IMG_CACHE_TTL_S:
        return hit[1]

    try:
        w, s, e, n = (float(v) for v in bbox.split(","))
    except ValueError:
        raise HTTPException(422, "bbox must be 'w,s,e,n'")
    try:
        start_dt = datetime.fromisoformat(start)
        end_dt = datetime.fromisoformat(end)
    except ValueError:
        raise HTTPException(422, "start/end must be YYYY-MM-DD")

    from pipeline.sources import sentinel2 as s2

    try:
        ee = s2._ensure_ee(EE_PROJECT)
    except Exception as exc:
        return {"available": False, "reason": str(exc)[:300]}

    aoi = s2._rect(ee, (w, s, e, n))
    want = {p.strip() for p in layers.split(",") if p.strip()}
    out: dict[str, Any] = {"available": True, "bbox": [w, s, e, n],
                           "layers": {}, "errors": {}}
    from datetime import timedelta as _td

    if "s1" in want:
        try:
            pre_lo = (start_dt - _td(days=S1_BEFORE_DAYS)).strftime("%Y-%m-%d")
            post_hi = (end_dt + _td(days=S1_AFTER_PAD_DAYS)).strftime("%Y-%m-%d")
            out["layers"]["s1_before"] = _s1_window_thumb(ee, aoi, pre_lo, start)
            out["layers"]["s1_after"] = _s1_window_thumb(ee, aoi, start, post_hi)
        except Exception as exc:
            out["errors"]["s1"] = str(exc)[:200]
    if "s2" in want:
        for side, anchor in (("s2_before", start_dt), ("s2_after", end_dt)):
            try:
                out["layers"][side] = _s2_side_thumb(
                    ee, aoi, anchor, side.split("_")[1])
            except Exception as exc:
                out["errors"][side] = str(exc)[:200]
    if "water" in want:
        try:
            wc = s2.fetch_water_change(
                (w, s, e, n), start_dt, end_dt,
                ee_project=EE_PROJECT, thumb_dimensions=_IMG_THUMB_PX)
            out["layers"]["water_change"] = {
                "url": wc["thumb_url"], "stats_ha": wc["stats_ha"],
                "before_window": wc["before_window"],
                "after_window": wc["after_window"],
            }
        except Exception as exc:
            out["errors"]["water_change"] = str(exc)[:200]

    _IMG_CACHE[key] = (now, out)
    return out


# ─── VLM image geolocation (Bellingcat OSM workflow, automated) ─────────────


class GeolocateBody(BaseModel):
    image_url: str
    lat: float
    lon: float
    span_deg: float = 0.18  # half-width of the candidate search box


@router.post("/geolocate")
def geolocate(body: GeolocateBody):
    """Extract OSM-style features from a report image (Claude vision) and
    rank nearby cached Overpass landmarks against them.

    Degrades honestly: without the anthropic SDK or credentials returns
    {"available": false, "reason": ...} instead of failing.
    """
    from pipeline.geolocate import (
        GeolocateError, extract_image_features, match_landmarks,
    )
    from pipeline.sources.osm import presets_to_tags, search_overpass

    try:
        extraction = extract_image_features(body.image_url)
    except GeolocateError as exc:
        return {"available": False, "reason": str(exc)[:300]}

    # Candidate landmarks around the report's coarse location — served from
    # the osm_cache when this box was queried before.
    tags = presets_to_tags(sorted(
        {f["preset"] for f in extraction.get("features", [])
         if f.get("preset") and f["preset"] != "other"}
    ) or ["mosque", "bridge", "school", "hospital", "marketplace"])
    bbox = (body.lat - body.span_deg * 0.75, body.lon - body.span_deg,
            body.lat + body.span_deg * 0.75, body.lon + body.span_deg)
    try:
        results = search_overpass(tags, bbox)
    except Exception as exc:
        results = []
        overpass_error = str(exc)[:200]
    else:
        overpass_error = None

    landmarks = []
    for r in results:
        raw = r.raw or {}
        d = None
        if r.lat is not None and r.lon is not None:
            d = round(math.hypot(
                (r.lat - body.lat) * 111.0,
                (r.lon - body.lon) * 111.0 * math.cos(math.radians(body.lat)),
            ), 2)
        landmarks.append({
            "name": raw.get("name"), "name_en": raw.get("name_en"),
            "name_bn": raw.get("name_bn"), "feature": raw.get("feature"),
            "lat": r.lat, "lon": r.lon, "url": r.url, "dist_km": d,
        })

    candidates = match_landmarks(extraction, landmarks)
    return {
        "available": True,
        "extraction": extraction,
        "n_landmarks_searched": len(landmarks),
        "overpass_error": overpass_error,
        "candidates": [c.__dict__ for c in candidates],
    }


@router.get("/geo/{layer}")
def geo(layer: str):
    if layer == "extent":
        p = _web_extent_path()
        if p is None:
            raise HTTPException(404, "no flood extent available")
        return FileResponse(p, media_type="application/geo+json")
    if layer in ("districts", "divisions", "upazilas"):
        p = DATA_DIR / f"bd-{layer}.geojson"
        if not p.exists():
            raise HTTPException(
                404, f"{p.name} missing — run scripts/build_admin_geojson.py")
        return FileResponse(p, media_type="application/geo+json")
    raise HTTPException(404, "layer must be districts|divisions|upazilas|extent")
