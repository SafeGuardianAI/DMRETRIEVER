"""streetview.py — Google Street View helpers (coverage probe + embeds).

Uses two Google APIs (enable BOTH on the same Cloud project as the key):
  * Street View Static API → ``/streetview/metadata`` (free coverage probe) and
    ``/streetview`` (static JPEG fallback).
  * Maps Embed API → ``/maps/embed/v1/streetview`` (interactive iframe panorama).

Coverage is uneven: very sparse in Bangladesh, rich in the US / Brazil / much of
Europe. Always probe :func:`metadata` before embedding so a no-coverage point
shows a message instead of a gray panel.

Key-restriction gotcha: the metadata probe runs server-side (an HTTP-referrer
key restriction will reject it — use IP/none, or unrestricted, for that key),
while the embedded iframe runs in the browser (so an *IP* restriction will
reject the embed). For a smooth local run an unrestricted key is simplest.
"""

from __future__ import annotations

from urllib.parse import urlencode

import requests

_META_URL = "https://maps.googleapis.com/maps/api/streetview/metadata"
_STATIC_URL = "https://maps.googleapis.com/maps/api/streetview"
_EMBED_URL = "https://www.google.com/maps/embed/v1/streetview"


def metadata(
    api_key: str, lat: float, lon: float, *, radius: int = 50, timeout: int = 15
) -> dict:
    """Probe Street View coverage near ``(lat, lon)``.

    Returns the raw metadata dict. ``status`` is ``"OK"`` when a panorama exists
    within ``radius`` metres (then ``date``/``pano_id``/``location`` are present),
    ``"ZERO_RESULTS"`` when none is. This call is **free** — it does not count
    against Static API quota.
    """
    resp = requests.get(
        _META_URL,
        params={"location": f"{lat},{lon}", "radius": radius, "key": api_key},
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json()


def embed_url(
    api_key: str,
    lat: float,
    lon: float,
    *,
    heading: float = 0,
    pitch: float = 0,
    fov: int = 90,
) -> str:
    """Interactive Street View panorama URL (Maps Embed API) for an ``<iframe>``."""
    query = urlencode(
        {
            "key": api_key,
            "location": f"{lat},{lon}",
            "heading": heading,
            "pitch": pitch,
            "fov": fov,
        }
    )
    return f"{_EMBED_URL}?{query}"


def static_url(
    api_key: str,
    lat: float,
    lon: float,
    *,
    size: str = "600x400",
    heading: float = 0,
    pitch: float = 0,
    fov: int = 90,
) -> str:
    """Static Street View image URL (Street View Static API) — non-interactive
    fallback (e.g. for environments where the iframe embed is blocked)."""
    query = urlencode(
        {
            "key": api_key,
            "location": f"{lat},{lon}",
            "size": size,
            "heading": heading,
            "pitch": pitch,
            "fov": fov,
        }
    )
    return f"{_STATIC_URL}?{query}"
