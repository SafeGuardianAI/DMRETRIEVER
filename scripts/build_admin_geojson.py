#!/usr/bin/env python3
"""Derive bd-upazilas / bd-districts / bd-divisions GeoJSON from bangladesh.geojson.

``data/bangladesh.geojson`` carries all 544 upazila polygons with district and
division names embedded in each feature's properties. The ``bd-*.json`` files
are centroid lookup tables (no geometry). This script materializes the three
polygon files the dashboards expect:

  data/bd-upazilas.geojson   one feature per upazila (normalized properties)
  data/bd-districts.geojson  upazilas dissolved by district_id (64 features)
  data/bd-divisions.geojson  upazilas dissolved by division_id (8 features)

Dissolve uses shapely's unary_union when available (clean outlines, no
internal borders); otherwise it falls back to naively concatenating polygon
rings into a MultiPolygon, which still fills correctly as a choropleth.

Run:  python scripts/build_admin_geojson.py
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
SRC = DATA / "bangladesh.geojson"


def _load_lookup(path: Path, key: str) -> dict[str, dict]:
    """bd-districts.json / bd-divisions.json → {id: row}."""
    if not path.exists():
        return {}
    rows = json.loads(path.read_text(encoding="utf-8")).get(key, [])
    return {str(r["id"]): r for r in rows}


def _collect_polygons(geom: dict) -> list:
    """GeoJSON geometry → list of polygon coordinate arrays."""
    if geom["type"] == "Polygon":
        return [geom["coordinates"]]
    if geom["type"] == "MultiPolygon":
        return list(geom["coordinates"])
    return []


def _dissolve(geoms: list[dict]) -> dict:
    """Union a list of GeoJSON geometries into one (Multi)Polygon geometry."""
    try:
        from shapely.geometry import mapping, shape
        from shapely.ops import unary_union

        union = unary_union([shape(g) for g in geoms])
        return mapping(union)
    except Exception:
        # Fallback: concatenate rings — fills fine, keeps internal borders.
        polys: list = []
        for g in geoms:
            polys.extend(_collect_polygons(g))
        return {"type": "MultiPolygon", "coordinates": polys}


def main() -> int:
    gj = json.loads(SRC.read_text(encoding="utf-8"))
    feats = gj.get("features", [])
    if not feats:
        raise SystemExit(f"No features in {SRC}")

    districts_meta = _load_lookup(DATA / "bd-districts.json", "districts")
    divisions_meta = _load_lookup(DATA / "bd-divisions.json", "divisions")

    # ── upazilas: pass-through with normalized properties ──
    upazila_feats = []
    for ft in feats:
        p = ft.get("properties", {})
        upazila_feats.append({
            "type": "Feature",
            "geometry": ft["geometry"],
            "properties": {
                "upazila_id": p.get("upazila_id"),
                "name": p.get("name"),
                "bn_name": p.get("bn_name"),
                "district_id": p.get("district_id"),
                "district_name": p.get("district_name"),
                "district_bn_name": p.get("district_bn_name"),
                "division_id": p.get("division_id"),
                "division_name": p.get("division_name"),
                "division_bn_name": p.get("division_bn_name"),
            },
        })

    # ── group upazila geometries by district / division ──
    def _grouped(id_key: str) -> dict[str, list[dict]]:
        groups: dict[str, list[dict]] = {}
        for ft in feats:
            gid = str(ft.get("properties", {}).get(id_key) or "")
            if gid:
                groups.setdefault(gid, []).append(ft["geometry"])
        return groups

    district_feats = []
    for gid, geoms in sorted(_grouped("district_id").items(), key=lambda x: int(x[0])):
        sample = next(
            ft["properties"] for ft in feats
            if str(ft["properties"].get("district_id")) == gid
        )
        meta = districts_meta.get(gid, {})
        district_feats.append({
            "type": "Feature",
            "geometry": _dissolve(geoms),
            "properties": {
                "district_id": gid,
                "name": meta.get("name") or sample.get("district_name"),
                "bn_name": meta.get("bn_name") or sample.get("district_bn_name"),
                "division_id": sample.get("division_id"),
                "division_name": sample.get("division_name"),
                "lat": float(meta["lat"]) if meta.get("lat") else None,
                "lon": float(meta["long"]) if meta.get("long") else None,
                "n_upazilas": len(geoms),
            },
        })

    division_feats = []
    for gid, geoms in sorted(_grouped("division_id").items(), key=lambda x: int(x[0])):
        sample = next(
            ft["properties"] for ft in feats
            if str(ft["properties"].get("division_id")) == gid
        )
        meta = divisions_meta.get(gid, {})
        division_feats.append({
            "type": "Feature",
            "geometry": _dissolve(geoms),
            "properties": {
                "division_id": gid,
                "name": meta.get("name") or sample.get("division_name"),
                "bn_name": meta.get("bn_name") or sample.get("division_bn_name"),
                "lat": float(meta["lat"]) if meta.get("lat") else None,
                "lon": float(meta["long"]) if meta.get("long") else None,
                "n_upazilas": len(geoms),
            },
        })

    for name, out_feats in (
        ("bd-upazilas.geojson", upazila_feats),
        ("bd-districts.geojson", district_feats),
        ("bd-divisions.geojson", division_feats),
    ):
        out = DATA / name
        out.write_text(
            json.dumps(
                {"type": "FeatureCollection", "features": out_feats},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        print(f"[ok] {out.name}: {len(out_feats)} features "
              f"({out.stat().st_size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
