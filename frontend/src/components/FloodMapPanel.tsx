import { useEffect, useMemo, useState } from "react";
import { Layers, Plus, Minus, TriangleAlert, Radio } from "lucide-react";
import type { Gauge, GaugesResp } from "../lib/api";
import type { FeatureCollection } from "../v3/api";
import { featurePath, geoBounds, makeProjection, type Projection } from "../v3/geo";
import { useSize } from "../lib/useSize";

// Real-geometry map: district polygons (data/bd-districts.geojson via
// /api/v3/geo/districts) + the selected event's SAR flood extent
// (/api/flood-extent) under Flood Hub gauge pins at their true coordinates.
// Replaces the design bundle's decorative delta (seeded blobs + fake rivers)
// — the "honest about missing data" principle applies to basemaps too.

const PROJ_W = 1000;

// One fetch per session — district polygons never change while running.
let _districtsPromise: Promise<FeatureCollection> | null = null;
function fetchDistricts(): Promise<FeatureCollection> {
  _districtsPromise ??= fetch("/api/v3/geo/districts").then((r) => {
    if (!r.ok) throw new Error(`districts ${r.status}`);
    return r.json();
  });
  return _districtsPromise;
}

const SEV_ABBR: Record<string, string> = {
  EXTREME: "EXT", SEVERE: "SEV", ABOVE_NORMAL: "ELV", NO_FLOODING: "OK", UNKNOWN: "?",
};

interface PlacedGauge extends Gauge { px: number; py: number; cls: string; }

/** Projection extent = event bbox ∪ gauge coords + 12% margin (the old
 * behavior), so the view frames the event; districts give the context. */
function viewBounds(g: GaugesResp): [number, number, number, number] | null {
  let [w, s, e, n] = g.bbox ?? [Infinity, Infinity, -Infinity, -Infinity];
  for (const x of g.gauges) {
    if (x.lat == null || x.lon == null) continue;
    w = Math.min(w, x.lon); e = Math.max(e, x.lon);
    s = Math.min(s, x.lat); n = Math.max(n, x.lat);
  }
  if (!isFinite(w)) return null;
  const mx = (e - w) * 0.12 || 0.05, my = (n - s) * 0.12 || 0.05;
  return [w - mx, s - my, e + mx, n + my];
}

export function FloodMapPanel({ gauges }: { gauges: GaugesResp }) {
  const [extentOn, setExtentOn] = useState(true);
  const [zoom, setZoom] = useState(1);
  const [tip, setTip] = useState<{ x: number; y: number; g: PlacedGauge } | null>(null);
  const [districts, setDistricts] = useState<FeatureCollection | null>(null);
  const [extent, setExtent] = useState<FeatureCollection | null>(null);
  const { ref: wrapRef, w: cw, h: ch } = useSize<HTMLDivElement>();

  useEffect(() => {
    fetchDistricts().then(setDistricts).catch(() => setDistricts(null));
  }, []);

  useEffect(() => {
    setExtent(null);
    if (!gauges.event_id) return;
    fetch(`/api/flood-extent?event_id=${gauges.event_id}`)
      .then((r) => (r.ok ? r.json() : null))
      .then(setExtent)
      .catch(() => setExtent(null));
  }, [gauges.event_id]);

  const proj: Projection | null = useMemo(() => {
    const b = viewBounds(gauges) ?? (districts ? geoBounds(districts) : null);
    return b ? makeProjection(b, PROJ_W) : null;
  }, [gauges, districts]);

  const districtPaths = useMemo(
    () =>
      proj && districts
        ? districts.features.map((f) => ({
            path: featurePath(f, proj),
            name: String(f.properties.name ?? ""),
            bn: String(f.properties.bn_name ?? ""),
          }))
        : [],
    [proj, districts],
  );

  const extentPathD = useMemo(
    () =>
      proj && extent?.features?.length
        ? extent.features.map((f) => featurePath(f, proj)).join("")
        : null,
    [proj, extent],
  );

  // preserveAspectRatio="xMidYMid slice" in pin coordinates: the HTML pins
  // must land exactly where the SVG draws, so replicate the slice transform.
  const placed: PlacedGauge[] = useMemo(() => {
    if (!proj || !cw || !ch) return [];
    const s = Math.max(cw / proj.width, ch / proj.height);
    const ox = (cw - proj.width * s) / 2;
    const oy = (ch - proj.height * s) / 2;
    return gauges.gauges
      .filter((x) => x.lat != null && x.lon != null)
      .map((x) => ({
        ...x,
        px: proj.x(x.lon) * s + ox,
        py: proj.y(x.lat) * s + oy,
        cls: x.severity_rank >= 3 ? "high" : x.severity_rank === 2 ? "norm" : "calm",
      }));
  }, [proj, gauges, cw, ch]);

  const hasExtent = !!extentPathD;

  return (
    <section className="panel map-cell" id="mapPanel">
      <div id="mapWrap" ref={wrapRef}>
        <div id="mapZoom" style={{ transform: `scale(${zoom})` }}>
          {proj && (
            <svg id="mapSvg" viewBox={`0 0 ${proj.width} ${proj.height}`}
              preserveAspectRatio="xMidYMid slice">
              {/* water background — anything not landmass reads as river/sea */}
              <rect x={0} y={0} width={proj.width} height={proj.height} fill="#0a0f18" />
              <g>
                {districtPaths.map((d, i) => (
                  <path key={i} d={d.path} fill="#121823" stroke="#2b3548"
                    strokeWidth={0.8} vectorEffect="non-scaling-stroke">
                    <title>{d.name}{d.bn ? ` · ${d.bn}` : ""}</title>
                  </path>
                ))}
              </g>
              {hasExtent && (
                <path d={extentPathD!} fillRule="evenodd"
                  fill="rgba(88,166,255,.42)" stroke="rgba(88,166,255,.75)"
                  strokeWidth={1} vectorEffect="non-scaling-stroke"
                  opacity={extentOn ? 1 : 0}
                  style={{ transition: "opacity .3s" }} />
              )}
            </svg>
          )}
          <div id="markers">
            {placed.map((g) => (
              <div
                key={g.gaugeId}
                className={`mk ${g.cls}`}
                style={{ left: g.px, top: g.py }}
                onMouseEnter={() => setTip({ x: g.px, y: g.py, g })}
                onMouseLeave={() => setTip(null)}
              >
                <div className="pin">
                  <div className="head">
                    {g.cls === "high" ? <TriangleAlert className="ic" width={13} height={13} /> : <Radio className="ic" width={13} height={13} />}
                  </div>
                  <div className="tag">
                    <span className="id">{shortId(g.gaugeId)}</span>
                    <span className="dep">{SEV_ABBR[g.severity] ?? g.severity}</span>
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* floating controls */}
      <div id="mapCtl">
        <div
          className={"mc" + (extentOn && hasExtent ? " on" : "")}
          onClick={() => hasExtent && setExtentOn((v) => !v)}
          style={hasExtent ? undefined : { opacity: 0.55, cursor: "default" }}
          title={hasExtent ? "Toggle the SAR-derived flood extent"
            : "No SAR extent file for this event (data/sar/<event>/flood_extent.geojson)"}
        >
          <span className="ic"><Layers width={16} height={16} /></span>
          SAR extent
          <span className="chev" style={{ fontSize: 10 }}>
            {hasExtent ? (extentOn ? "on" : "off") : "n/a"}
          </span>
        </div>
        <div className="mc-zoom">
          <button title="Zoom in" onClick={() => setZoom((z) => Math.min(1.7, +(z + 0.18).toFixed(2)))}><Plus width={16} height={16} /></button>
          <button title="Zoom out" onClick={() => setZoom((z) => Math.max(1, +(z - 0.18).toFixed(2)))}><Minus width={16} height={16} /></button>
        </div>
      </div>

      {/* legend — every row corresponds to something actually drawn */}
      <div id="legend">
        <div className="lh">Legend</div>
        <div className="lr"><span className="sw"><span className="sw-pin" style={{ background: "var(--success)" }} /></span>Gauge · Normal</div>
        <div className="lr"><span className="sw"><span className="sw-pin" style={{ background: "var(--orange)" }} /></span>Gauge · Elevated</div>
        <div className="lr"><span className="sw"><span className="sw-pin" style={{ background: "var(--danger)" }} /></span>Gauge · <b style={{ color: "var(--danger)" }}>Flooding</b></div>
        <div className="lr"><span className="sw"><span className="sw-poly" /></span>SAR flood extent{hasExtent ? "" : " — none"}</div>
        <div className="lr">
          <span className="sw"><span style={{ width: 14, height: 10, border: "1px solid #2b3548", borderRadius: 2 }} /></span>
          District boundary
        </div>
      </div>

      {/* tooltip */}
      {tip && (
        <div id="tip" className="show" style={{ left: tip.x, top: tip.y }}>
          <div className="tt">{shortId(tip.g.gaugeId)}</div>
          <div className="tr"><span className="k">Severity</span><span className="v" style={{ color: tip.g.cls === "high" ? "var(--danger)" : tip.g.cls === "norm" ? "var(--orange)" : "var(--success)" }}>{tip.g.severity}</span></div>
          <div className="tr"><span className="k">Trend</span><span className="v">{tip.g.forecastTrend ?? "—"}</span></div>
          <div className="tr"><span className="k">Verified</span><span className="v">{tip.g.qualityVerified ? "yes" : "no"}</span></div>
        </div>
      )}
    </section>
  );
}

function shortId(id: string): string {
  const tail = id.replace(/[^a-z0-9]/gi, "").slice(-4).toUpperCase();
  return `G-${tail}`;
}
