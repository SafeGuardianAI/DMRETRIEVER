"""OpenStreetMap Overpass source — per-event landmark retrieval.

Given an event bounding box, query the Overpass API for physical landmarks
(mosques, bridges, rivers, schools, embankments …) that a flood photo or video
might show. These are the reference features the Bellingcat OSM Search workflow
uses to geolocate citizen imagery; surfacing them per event gives an analyst a
ready candidate list to match against footage.

No authentication required. The public Overpass instance enforces a fair-use
policy and rejects requests without a descriptive User-Agent (HTTP 406), so one
is always sent. See wiki/tools/bellingcat-osm-search.md and
wiki/datasets/openstreetmap.md.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Tuple

import requests

from .base import SourceResult

OVERPASS = "https://overpass-api.de/api/interpreter"
_USER_AGENT = "DMRetriever-spatiotemporal/0.1 (OSM landmark geolocation)"
_RATE_LIMIT_BACKOFFS = (5, 15, 30)

# Disk cache for Overpass responses (same pattern as gkg_cache/). The events
# gpkg has ~111k polygons drawn from only 544 upazilas, so events in the same
# upazila query identical bboxes — and landmarks (mosques, bridges, schools)
# change on month-to-year timescales, far slower than the cache TTL.
OSM_CACHE_DIR = Path(
    os.getenv("OSM_CACHE_DIR",
              str(Path(__file__).resolve().parents[2] / "osm_cache"))
)
OSM_CACHE_TTL_DAYS = float(os.getenv("OSM_CACHE_TTL_DAYS", "30"))


def _cache_path(
    feature_tags: List[Tuple[str, str, str]],
    bbox: Tuple[float, float, float, float],
) -> Path:
    """Cache key = bbox rounded to 4 dp (~11 m, absorbs float jitter while
    distinct upazila bboxes never collide) + the sorted feature-tag set."""
    key = json.dumps(
        {"bbox": [round(float(c), 4) for c in bbox],
         "tags": sorted(feature_tags)},
        sort_keys=True,
    )
    return OSM_CACHE_DIR / f"{hashlib.sha1(key.encode()).hexdigest()}.json"

# Curated feature presets for Bangladesh citizen-photo geolocation. Each maps a
# short label to an OSM (key, value) tag pair.
BANGLADESH_FEATURE_PRESETS: dict[str, Tuple[str, str]] = {
    "mosque":      ("amenity", "place_of_worship"),  # narrow with religion=muslim if needed
    "school":      ("amenity", "school"),
    "bridge":      ("man_made", "bridge"),
    "railway":     ("railway", "rail"),
    "river":       ("waterway", "river"),
    "lake":        ("natural", "water"),
    "embankment":  ("man_made", "embankment"),
    "tower":       ("man_made", "tower"),
    "minaret":     ("man_made", "minaret"),
    "marketplace": ("amenity", "marketplace"),
    "hospital":    ("amenity", "hospital"),
    "fuel":        ("amenity", "fuel"),
}


def presets_to_tags(labels: list[str]) -> list[Tuple[str, str, str]]:
    """Map preset labels to (label, key, value) triples, skipping unknown labels."""
    out: list[Tuple[str, str, str]] = []
    for label in labels:
        tag = BANGLADESH_FEATURE_PRESETS.get(label.strip())
        if tag:
            out.append((label.strip(), tag[0], tag[1]))
    return out


def _element_name(tags: dict) -> Tuple[str, Optional[str], Optional[str]]:
    """Return (display_name, name_en, name_bn) from an OSM element's tags."""
    name_en = tags.get("name:en")
    name_bn = tags.get("name:bn")
    display = tags.get("name") or name_en or name_bn or ""
    return display, name_en, name_bn


def search_overpass(
    feature_tags: List[Tuple[str, str, str]],
    bbox: Tuple[float, float, float, float],
    *,
    timeout: int = 60,
    use_cache: bool = True,
    refresh: bool = False,
) -> List[SourceResult]:
    """Find OSM nodes/ways carrying any of *feature_tags* inside *bbox*.

    feature_tags: list of (label, key, value) triples, e.g.
        [("mosque", "amenity", "place_of_worship"), ("bridge", "man_made", "bridge")]
    bbox: (south, west, north, east) in decimal degrees.

    Responses are cached on disk (OSM_CACHE_DIR, TTL OSM_CACHE_TTL_DAYS days)
    keyed by bbox+tags — repeat events in the same upazila skip Overpass
    entirely. ``refresh=True`` forces a refetch; ``use_cache=False`` bypasses
    read AND write. Empty results are cached too (a bbox with no landmarks
    stays empty until the TTL expires).

    Returns a list of SourceResult, one per OSM element, with the matched
    preset label stored in ``raw['feature']``.
    """
    if not feature_tags:
        return []
    # Map (key, value) -> label so we can tag each returned element.
    tag_to_label = {(k, v): label for label, k, v in feature_tags}

    cache_file = _cache_path(feature_tags, bbox)
    if use_cache and not refresh and cache_file.exists():
        age_days = (time.time() - cache_file.stat().st_mtime) / 86_400
        if age_days <= OSM_CACHE_TTL_DAYS:
            try:
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                return _parse_elements(cached["elements"], tag_to_label)
            except (ValueError, KeyError, OSError):
                pass  # corrupt cache entry → fall through to a live fetch

    south, west, north, east = bbox
    bbox_str = f"{south},{west},{north},{east}"
    parts: list[str] = []
    for _label, key, value in feature_tags:
        parts.append(f'node["{key}"="{value}"]({bbox_str});')
        parts.append(f'way["{key}"="{value}"]({bbox_str});')
    query = f"[out:json][timeout:{timeout}];({''.join(parts)});out center tags;"

    last_resp: Optional[requests.Response] = None
    for backoff in (*_RATE_LIMIT_BACKOFFS, None):
        last_resp = requests.post(
            OVERPASS,
            data={"data": query},
            headers={"User-Agent": _USER_AGENT},
            timeout=timeout + 10,
        )
        # Retry only on 429 (rate limit) / 504 (gateway timeout) / 5xx.
        if last_resp.status_code not in (429, 504) and last_resp.status_code < 500:
            break
        if backoff is None:
            break
        time.sleep(backoff)
    resp = last_resp
    resp.raise_for_status()

    try:
        elements = resp.json().get("elements", [])
    except ValueError as e:
        raise RuntimeError(f"Overpass returned non-JSON: {resp.text[:200]!r}") from e

    if use_cache:
        try:
            OSM_CACHE_DIR.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(
                json.dumps(
                    {
                        "fetched_at": datetime.now(timezone.utc).isoformat(),
                        "bbox": list(bbox),
                        "tags": sorted(feature_tags),
                        "elements": elements,
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
        except OSError:
            pass  # cache write failure (e.g. disk full) never fails the fetch

    return _parse_elements(elements, tag_to_label)


def _parse_elements(
    elements: list[dict],
    tag_to_label: dict[Tuple[str, str], str],
) -> List[SourceResult]:
    """Overpass `elements` (live or cached) -> SourceResults."""
    out: List[SourceResult] = []
    for e in elements:
        tags = e.get("tags", {}) or {}
        lat = e.get("lat")
        lon = e.get("lon")
        if lat is None or lon is None:  # ways carry a 'center'
            center = e.get("center", {}) or {}
            lat = center.get("lat")
            lon = center.get("lon")
        if lat is None or lon is None:
            continue
        # Identify which requested feature this element matched.
        label = ""
        for (k, v), lbl in tag_to_label.items():
            if tags.get(k) == v:
                label = lbl
                break
        display, name_en, name_bn = _element_name(tags)
        osm_type = e.get("type", "")
        osm_id = e.get("id", "")
        url = (
            f"https://www.openstreetmap.org/{osm_type}/{osm_id}"
            if osm_type and osm_id else ""
        )
        out.append(
            SourceResult(
                source="osm",
                title=display or f"{label or 'feature'} {osm_type}/{osm_id}",
                url=url,
                snippet=", ".join(f"{k}={v}" for k, v in list(tags.items())[:6]),
                lat=float(lat),
                lon=float(lon),
                domain="openstreetmap.org",
                raw={
                    "feature": label,
                    "osm_type": osm_type,
                    "osm_id": osm_id,
                    "name": display,
                    "name_en": name_en,
                    "name_bn": name_bn,
                    "tags": tags,
                },
            )
        )
    return out
