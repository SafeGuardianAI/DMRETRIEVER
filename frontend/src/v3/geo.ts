// Tiny equirectangular projection + GeoJSON→SVG-path helpers. Bangladesh spans
// ~5° of longitude, so a cos(midLat)-corrected linear projection is visually
// indistinguishable from Mercator at this scale and needs no map library.

import type { FeatureCollection, GeoFeature } from "./api";

export interface Projection {
  x: (lon: number) => number;
  y: (lat: number) => number;
  width: number;
  height: number;
}

type Ring = [number, number][];

function eachRing(geometry: GeoFeature["geometry"], fn: (ring: Ring) => void) {
  if (geometry.type === "Polygon") {
    (geometry.coordinates as Ring[]).forEach(fn);
  } else if (geometry.type === "MultiPolygon") {
    (geometry.coordinates as Ring[][]).forEach((poly) => poly.forEach(fn));
  }
}

export function geoBounds(fc: FeatureCollection): [number, number, number, number] {
  let minLon = Infinity, minLat = Infinity, maxLon = -Infinity, maxLat = -Infinity;
  for (const f of fc.features) {
    eachRing(f.geometry, (ring) => {
      for (const [lon, lat] of ring) {
        if (lon < minLon) minLon = lon;
        if (lon > maxLon) maxLon = lon;
        if (lat < minLat) minLat = lat;
        if (lat > maxLat) maxLat = lat;
      }
    });
  }
  return [minLon, minLat, maxLon, maxLat];
}

export function makeProjection(
  bounds: [number, number, number, number],
  width: number,
): Projection {
  const [minLon, minLat, maxLon, maxLat] = bounds;
  const kx = Math.cos(((minLat + maxLat) / 2) * (Math.PI / 180));
  const scale = width / ((maxLon - minLon) * kx);
  const height = (maxLat - minLat) * scale;
  return {
    x: (lon) => (lon - minLon) * kx * scale,
    y: (lat) => (maxLat - lat) * scale,
    width,
    height,
  };
}

/** One SVG path string per feature (rings joined with M…Z subpaths). */
export function featurePath(f: GeoFeature, proj: Projection): string {
  const parts: string[] = [];
  eachRing(f.geometry, (ring) => {
    if (ring.length < 3) return;
    const pts = ring.map(
      ([lon, lat]) => `${proj.x(lon).toFixed(1)},${proj.y(lat).toFixed(1)}`,
    );
    parts.push(`M${pts.join("L")}Z`);
  });
  return parts.join("");
}

export interface ProjectedFeature {
  path: string;
  name: string;
  bnName: string;
  /** District-level name for selection: the feature's own name for districts,
   * district_name for upazilas, null for divisions (no division filter). */
  district: string | null;
}

export function projectLayer(
  fc: FeatureCollection,
  proj: Projection,
  layer: "districts" | "divisions" | "upazilas",
): ProjectedFeature[] {
  return fc.features.map((f) => {
    const p = f.properties as Record<string, string | undefined>;
    const name = p.name ?? "?";
    return {
      path: featurePath(f, proj),
      name,
      bnName: p.bn_name ?? "",
      district:
        layer === "districts" ? name
        : layer === "upazilas" ? p.district_name ?? null
        : null,
    };
  });
}

/** SAR extent as one merged path string (rendered as a single <path>). */
export function extentPath(fc: FeatureCollection, proj: Projection): string {
  return fc.features.map((f) => featurePath(f, proj)).join("");
}
