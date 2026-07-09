"""VLM-assisted image geolocation — the Bellingcat OSM workflow, automated.

A citizen flood photo/video frame rarely carries coordinates, but it shows
physical landmarks: a mosque, a bridge, an embankment, signage. This module

  1. has Claude (vision) extract those features as OSM-preset tags plus any
     legible signage text (``extract_image_features``), and
  2. scores them against the Overpass landmark candidates the pipeline
     already fetches per event — feature-class overlap, name/signage fuzzy
     match (EN + BN), and proximity to the report's coarse location
     (``match_landmarks``).

The output is a ranked candidate list an analyst can check in seconds,
not an autonomous decision — top candidates link to openstreetmap.org.

Anthropic credentials resolve the standard way (ANTHROPIC_API_KEY /
ANTHROPIC_AUTH_TOKEN / `ant auth` profile). All anthropic imports are lazy so
importing this module never requires the SDK.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any, Optional

from .sources.osm import BANGLADESH_FEATURE_PRESETS

VLM_MODEL = "claude-opus-4-8"

# The extraction schema's feature vocabulary = the OSM presets the pipeline
# fetches, plus "other" so the model never has to force a bad fit.
_PRESET_KEYS = sorted(BANGLADESH_FEATURE_PRESETS)

_EXTRACTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "scene": {
            "type": "string",
            "description": "One-sentence description of the scene.",
        },
        "flood_visible": {
            "type": "boolean",
            "description": "Standing/flowing water beyond normal channels.",
        },
        "features": {
            "type": "array",
            "description": "Physical landmarks visible in the image that "
                           "could exist as OpenStreetMap features.",
            "items": {
                "type": "object",
                "properties": {
                    "preset": {"type": "string",
                               "enum": [*_PRESET_KEYS, "other"]},
                    "detail": {
                        "type": "string",
                        "description": "What is visible, e.g. 'single-dome "
                                       "mosque with green minaret'.",
                    },
                    "name_text": {
                        "type": ["string", "null"],
                        "description": "Name legible on/near the feature "
                                       "(any script), else null.",
                    },
                },
                "required": ["preset", "detail", "name_text"],
                "additionalProperties": False,
            },
        },
        "signage": {
            "type": "array",
            "items": {"type": "string"},
            "description": "All legible text in the image: shop signs, "
                           "banners, boats, billboards — verbatim, any script.",
        },
    },
    "required": ["scene", "flood_visible", "features", "signage"],
    "additionalProperties": False,
}

_EXTRACTION_PROMPT = (
    "You are assisting flood-report geolocation in Bangladesh using the "
    "Bellingcat OpenStreetMap workflow. Examine the image and extract every "
    "physical landmark that could be findable on OpenStreetMap, plus all "
    "legible signage text in any script (Bangla or English). Be precise and "
    "conservative: only report what is actually visible."
)


class GeolocateError(RuntimeError):
    """SDK missing / no credentials / API failure."""


def extract_image_features(image_url: str) -> dict[str, Any]:
    """Run the VLM extraction over one image URL. Returns the schema dict."""
    try:
        import anthropic
    except ImportError as exc:  # pragma: no cover - env dependent
        raise GeolocateError(
            "anthropic SDK not installed — `uv add anthropic`") from exc

    try:
        client = anthropic.Anthropic()
        response = client.messages.create(
            model=VLM_MODEL,
            max_tokens=16000,
            output_config={"format": {"type": "json_schema",
                                      "schema": _EXTRACTION_SCHEMA}},
            messages=[{
                "role": "user",
                "content": [
                    {"type": "image",
                     "source": {"type": "url", "url": image_url}},
                    {"type": "text", "text": _EXTRACTION_PROMPT},
                ],
            }],
        )
    except anthropic.AuthenticationError as exc:
        raise GeolocateError(
            "Anthropic auth failed — set ANTHROPIC_API_KEY") from exc
    except anthropic.APIError as exc:
        raise GeolocateError(f"Claude API error: {exc}") from exc
    except TypeError as exc:
        # SDK raises TypeError at request build when no credential resolves.
        if "authentication" in str(exc).lower():
            raise GeolocateError(
                "No Anthropic credentials — set ANTHROPIC_API_KEY to enable "
                "image geolocation") from exc
        raise

    text = next((b.text for b in response.content if b.type == "text"), "")
    try:
        return json.loads(text)
    except ValueError as exc:  # pragma: no cover - schema-enforced
        raise GeolocateError(f"non-JSON VLM output: {text[:200]!r}") from exc


# ─── matching ───────────────────────────────────────────────────────────────


@dataclass
class Candidate:
    name: str
    feature: str
    lat: float
    lon: float
    dist_km: Optional[float]
    url: str
    score: float
    reasons: list[str] = field(default_factory=list)


def _sim(a: str, b: str) -> float:
    return SequenceMatcher(None, a.lower(), b.lower()).ratio()


def match_landmarks(
    extraction: dict[str, Any],
    landmarks: list[dict[str, Any]],
    top_k: int = 8,
) -> list[Candidate]:
    """Score OSM landmark rows against a VLM extraction.

    `landmarks` rows need: name / name_en / name_bn (any may be empty),
    feature, lat, lon, url, and optionally dist_km (from the report's
    coarse location).

    Score = 2·(feature-class seen in image) + 4·(best name↔signage
    similarity above 0.55) + proximity bonus. Name evidence dominates —
    a matching name on signage is the workflow's strongest signal.
    """
    seen_presets = {f.get("preset") for f in extraction.get("features", [])}
    name_evidence = [t for t in extraction.get("signage", []) if t] + [
        f["name_text"] for f in extraction.get("features", [])
        if f.get("name_text")
    ]

    out: list[Candidate] = []
    for lm in landmarks:
        score = 0.0
        reasons: list[str] = []
        if lm.get("feature") in seen_presets:
            score += 2.0
            reasons.append(f"a {lm['feature']} is visible in the image")
        lm_names = [n for n in (lm.get("name"), lm.get("name_en"),
                                lm.get("name_bn")) if n]
        best_sim, best_pair = 0.0, None
        for ev in name_evidence:
            for n in lm_names:
                s = _sim(ev, n)
                if s > best_sim:
                    best_sim, best_pair = s, (ev, n)
        if best_sim >= 0.55 and best_pair:
            score += 4.0 * best_sim
            reasons.append(
                f"signage {best_pair[0]!r} ≈ name {best_pair[1]!r} "
                f"({best_sim:.0%})")
        d = lm.get("dist_km")
        if d is not None and score > 0:
            score += 1.0 / (1.0 + float(d))
        if score > 0:
            out.append(Candidate(
                name=lm.get("name") or lm.get("name_en") or "(unnamed)",
                feature=lm.get("feature") or "?",
                lat=lm.get("lat"), lon=lm.get("lon"),
                dist_km=d, url=lm.get("url") or "",
                score=round(score, 3), reasons=reasons,
            ))
    out.sort(key=lambda c: c.score, reverse=True)
    return out[:top_k]
